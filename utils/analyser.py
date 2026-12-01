"""Network analysis engine shared by the dashboard, the JSON API and the PDF report.

Definitions (applied consistently everywhere)
---------------------------------------------
Collection cycle
    One timestamp at which the collector polled the routers.
Device reachability
    A device is *reachable* in a cycle when it answered SNMP. If the collector's
    poll log exists it is used directly; otherwise reachability is **inferred**
    from the metrics file (a device with no rows in a cycle in which other
    devices have rows did not answer). The source is reported with each value.
Current state
    The state at the latest cycle. If that cycle is older than
    ``stale_after`` seconds, the data is flagged *stale* and every view says
    that it is showing the last known state.
Interface snapshot
    For each device, the interfaces reported at the last cycle in which the
    device answered. Interfaces of a device that is currently unreachable are
    shown with their last known values and flagged ``stale``.
Throughput
    Physical interfaces only (Vlan/Loopback/… excluded: an SVI's traffic is
    already counted on its switchports). Unknown rates (``NaN``) are excluded
    from averages and reported as unknown — never treated as 0.
Device throughput
    Sum of the rates of the device's physical interfaces in a cycle.
Average traffic (KPI)
    Mean rate over *operationally up physical interfaces with a known rate*
    on reachable devices at the latest cycle.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from functools import cached_property

import numpy as np
import pandas as pd

from settings import Settings, get_settings
from utils.parser import STATUS_CATEGORY, STATUS_LABELS
from utils.periods import Period

BUCKETS = [  # (pandas frequency, seconds)
    ("10s", 10), ("30s", 30), ("1min", 60), ("5min", 300), ("15min", 900),
    ("30min", 1800), ("1h", 3600), ("3h", 10800), ("6h", 21600), ("12h", 43200), ("1D", 86400),
]
MAX_POINTS = 240


# ---------------------------------------------------------------------- helpers
def num(value, digits: int = 6):
    """JSON-safe float (``None`` for NaN/None)."""
    if value is None:
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(value) or math.isinf(value):
        return None
    return round(value, digits)


def iso(value) -> str | None:
    if value is None or (isinstance(value, float) and math.isnan(value)) or pd.isna(value):
        return None
    return pd.Timestamp(value).to_pydatetime().isoformat(timespec="seconds")


def pct(part, whole, digits: int = 1):
    return None if not whole else round(100.0 * part / whole, digits)


def choose_bucket(seconds: float, poll_interval: int) -> tuple[str, int]:
    for freq, size in BUCKETS:
        if size >= poll_interval and seconds / size <= MAX_POINTS:
            return freq, size
    return BUCKETS[-1]


def traffic_level(rate_mbps, speed_mbps, thresholds) -> tuple[str, str]:
    """Classify a rate → (level, basis). Utilization is used only when speed is known."""
    if rate_mbps is None or (isinstance(rate_mbps, float) and math.isnan(rate_mbps)):
        return "unknown", "no measurement"
    if speed_mbps:
        utilization = 100.0 * rate_mbps / speed_mbps
        if utilization >= thresholds.utilization_critical_pct:
            return "critical", "utilization"
        if utilization >= thresholds.utilization_warning_pct:
            return "warning", "utilization"
        return "normal", "utilization"
    if rate_mbps >= thresholds.traffic_critical_mbps:
        return "critical", "absolute"
    if rate_mbps >= thresholds.traffic_warning_mbps:
        return "warning", "absolute"
    return "normal", "absolute"


# --------------------------------------------------------------------- analysis
class NetworkAnalysis:
    """Immutable view over one snapshot of the data files."""

    def __init__(self, df: pd.DataFrame, settings: Settings | None = None,
                 poll_log: pd.DataFrame | None = None, state: dict | None = None,
                 quality: dict | None = None, now: datetime | None = None):
        self.settings = settings or get_settings()
        names = self.settings.device_names
        df = df if df is not None else pd.DataFrame(columns=["timestamp", "device", "interface"])
        self.df = df[df["device"].isin(names)] if len(df) and names else df
        self.poll_log = poll_log if poll_log is not None else pd.DataFrame()
        self.state = state or {}
        self.quality = quality or {}
        self.now = now or datetime.now()
        self._cabled = self._topology_ports()

    # ----------------------------------------------------------- topology
    def _topology_ports(self) -> dict:
        """{(device, interface): 'peer label'} for every cabled router port."""
        routers = set(self.settings.device_names)
        ports = {}
        for link in self.settings.topology.get("links", []):
            a, b = link.get("a", {}), link.get("b", {})
            for this, other in ((a, b), (b, a)):
                if this.get("node") in routers:
                    ports[(this["node"], this["port"])] = f"{other.get('node')} {other.get('port')}".strip()
        return ports

    # ------------------------------------------------------ cycles/presence
    @cached_property
    def presence(self) -> pd.DataFrame:
        """Bool matrix: index = cycle timestamps, columns = devices (reachable?)."""
        names = self.settings.device_names
        if self.df.empty and self.poll_log.empty:
            return pd.DataFrame(columns=names, dtype=bool)
        present = pd.DataFrame(columns=names, dtype=bool)
        if not self.df.empty:
            present = (self.df.groupby(["timestamp", "device"]).size().unstack("device")
                       .reindex(columns=names).notna())
        if not self.poll_log.empty and {"timestamp", "device", "reachable"} <= set(self.poll_log.columns):
            logged = (self.poll_log[self.poll_log["device"].isin(names)]
                      .pivot_table(index="timestamp", columns="device", values="reachable", aggfunc="last")
                      .reindex(columns=names))
            index = present.index.union(logged.index)
            present = present.reindex(index).astype("boolean").fillna(False)
            logged = logged.reindex(index)
            # The poll log is authoritative where it has an entry.
            present = present.where(logged.isna(), logged.astype("boolean")).fillna(False).astype(bool)
        return present.sort_index().astype(bool)

    @property
    def reachability_source(self) -> str:
        return "poll log" if not self.poll_log.empty else "inferred from metrics"

    @cached_property
    def cycles(self) -> pd.DatetimeIndex:
        return pd.DatetimeIndex(self.presence.index)

    @property
    def first_time(self) -> datetime | None:
        return self.cycles[0].to_pydatetime() if len(self.cycles) else None

    @property
    def last_time(self) -> datetime | None:
        return self.cycles[-1].to_pydatetime() if len(self.cycles) else None

    # ---------------------------------------------------------- freshness
    @cached_property
    def freshness(self) -> dict:
        last = self.last_time
        if last is None:
            return {"has_data": False, "is_fresh": False, "last_poll": None, "age_seconds": None,
                    "stale_after": self.settings.stale_after}
        age = (self.now - last).total_seconds()
        return {
            "has_data": True,
            "is_fresh": age <= self.settings.stale_after,
            "last_poll": iso(last),
            "first_poll": iso(self.first_time),
            "age_seconds": int(max(age, 0)),
            "stale_after": self.settings.stale_after,
            "cycles": int(len(self.cycles)),
        }

    # ----------------------------------------------------- device states
    @cached_property
    def device_states(self) -> list[dict]:
        presence = self.presence
        last_cycle = self.cycles[-1] if len(self.cycles) else None
        details = self.state.get("devices", {})
        rows = []
        for device in self.settings.devices:
            col = presence[device.name] if device.name in presence else pd.Series(dtype=bool)
            seen = col[col] if len(col) else col
            last_seen = seen.index[-1] if len(seen) else None
            if last_seen is None:
                status, since = "NO_DATA", None
            elif bool(col.loc[last_cycle]):
                status = "REACHABLE"
                down = col[~col]
                since = None if down.empty else down.index[-1]
            else:
                status = "UNREACHABLE"
                after = col[col.index > last_seen]
                since = after.index[0] if len(after) else None
            info = details.get(device.name, {})
            rows.append({
                "device": device.name, "ip": device.ip, "role": device.role, "model": device.model,
                "status": status,
                "last_seen": iso(last_seen),
                "unreachable_since": iso(since) if status == "UNREACHABLE" else None,
                "sys_name": info.get("sys_name"),
                "sys_uptime_s": info.get("sys_uptime_s"),
                "last_error": info.get("last_error") if status != "REACHABLE" else None,
            })
        return rows

    def device_state(self, name: str) -> dict | None:
        return next((d for d in self.device_states if d["device"] == name), None)

    # ------------------------------------------------- interface snapshot
    def _speed(self, device: str, interface: str):
        iface = self.state.get("devices", {}).get(device, {}).get("interfaces", {}).get(interface, {})
        speed = iface.get("speed_mbps")
        return float(speed) if speed else None

    @cached_property
    def snapshot(self) -> pd.DataFrame:
        if self.df.empty:
            return self.df.assign(category=[], virtual=[], cabled=[], peer=[], stale=[], speed_mbps=[])
        last_seen = self.df.groupby("device")["timestamp"].max()
        snap = self.df[self.df["timestamp"] == self.df["device"].map(last_seen)].copy()
        status_by_device = {d["device"]: d["status"] for d in self.device_states}
        snap["category"] = snap["status"].map(STATUS_CATEGORY).fillna("other")
        snap["virtual"] = snap["interface"].map(self.settings.is_virtual)
        snap["cabled"] = [(d, i) in self._cabled for d, i in zip(snap["device"], snap["interface"])]
        snap["peer"] = [self._cabled.get((d, i)) for d, i in zip(snap["device"], snap["interface"])]
        snap["stale"] = snap["device"].map(lambda d: status_by_device.get(d) != "REACHABLE")
        snap["speed_mbps"] = [self._speed(d, i) for d, i in zip(snap["device"], snap["interface"])]
        order = {name: idx for idx, name in enumerate(self.settings.device_names)}
        snap["_order"] = snap["device"].map(order)
        snap["_ifsort"] = snap["interface"].map(_interface_sort_key)
        return snap.sort_values(["_order", "_ifsort"]).drop(columns=["_order", "_ifsort"]).reset_index(drop=True)

    def interface_rows(self, device: str | None = None) -> list[dict]:
        snap = self.snapshot if device is None else self.snapshot[self.snapshot["device"] == device]
        t = self.settings.thresholds
        rows = []
        for r in snap.itertuples(index=False):
            rate = max(_nan0(r.in_mbps, None), _nan0(r.out_mbps, None), key=lambda v: -1 if v is None else v)
            level, basis = traffic_level(rate, r.speed_mbps, t) if r.category == "up" and not r.virtual else ("n/a", "")
            rows.append({
                "device": r.device, "interface": r.interface, "status": r.status, "category": r.category,
                "in_mbps": num(r.in_mbps), "out_mbps": num(r.out_mbps),
                "rate_known": not (pd.isna(r.in_mbps) or pd.isna(r.out_mbps)),
                "virtual": bool(r.virtual), "cabled": bool(r.cabled),
                "peer": r.peer if isinstance(r.peer, str) else None,
                "stale": bool(r.stale), "last_update": iso(r.timestamp),
                "speed_mbps": num(r.speed_mbps, 1),
                "utilization_pct": num(100 * rate / r.speed_mbps, 2) if (rate is not None and r.speed_mbps) else None,
                "traffic_level": level, "threshold_basis": basis,
            })
        return rows

    # --------------------------------------------------------------- KPIs
    @cached_property
    def kpis(self) -> dict:
        states = self.device_states
        snap = self.snapshot
        live = snap[~snap["stale"]] if len(snap) else snap
        active = live[(live["category"] == "up") & (~live["virtual"])] if len(live) else live
        counts = live["category"].value_counts() if len(live) else pd.Series(dtype=int)
        return {
            "devices_total": len(states),
            "devices_reachable": sum(d["status"] == "REACHABLE" for d in states),
            "devices_unreachable": sum(d["status"] == "UNREACHABLE" for d in states),
            "devices_no_data": sum(d["status"] == "NO_DATA" for d in states),
            "interfaces_total": int(len(snap)),
            "interfaces_monitored_live": int(len(live)),
            "interfaces_up": int(counts.get("up", 0)),
            "interfaces_down": int(counts.get("down", 0)),
            "interfaces_admin_down": int(counts.get("admin_down", 0)),
            "interfaces_other": int(counts.get("other", 0)),
            "interfaces_stale": int(snap["stale"].sum()) if len(snap) else 0,
            "cabled_ports_down": int(((live["category"] != "up") & live["cabled"]).sum()) if len(live) else 0,
            "avg_in_mbps": num(active["in_mbps"].mean()) if len(active) else None,
            "avg_out_mbps": num(active["out_mbps"].mean()) if len(active) else None,
            "avg_sample_size": int(active["in_mbps"].notna().sum()) if len(active) else 0,
            "unknown_rate_interfaces": int(active["in_mbps"].isna().sum()) if len(active) else 0,
        }

    # ------------------------------------------------- device summaries
    def device_summaries(self) -> list[dict]:
        snap = self.snapshot
        out = []
        for state in self.device_states:
            dsnap = snap[snap["device"] == state["device"]]
            phys = dsnap[(~dsnap["virtual"]) & (dsnap["category"] == "up")]
            cats = dsnap["category"].value_counts()
            out.append({
                **state,
                "interfaces": int(len(dsnap)),
                "interfaces_up": int(cats.get("up", 0)),
                "interfaces_down": int(cats.get("down", 0)),
                "interfaces_admin_down": int(cats.get("admin_down", 0)),
                "interfaces_other": int(cats.get("other", 0)),
                "cabled_ports_down": int(((dsnap["category"] != "up") & dsnap["cabled"]).sum()),
                "in_mbps": num(phys["in_mbps"].sum(min_count=1)) if len(phys) else None,
                "out_mbps": num(phys["out_mbps"].sum(min_count=1)) if len(phys) else None,
                "values_are_last_known": state["status"] != "REACHABLE",
            })
        return out

    # --------------------------------------------------------- topology
    def topology_view(self) -> dict:
        """Nodes/links from the configured GNS3 topology with live status overlay."""
        topo = self.settings.topology
        states = {d["device"]: d["status"] for d in self.device_states}
        snap = {(r["device"], r["interface"]): r for r in self.interface_rows()}
        nodes = []
        for node in topo.get("nodes", []):
            monitored = node["id"] in states
            nodes.append({**node, "monitored": monitored,
                          "status": states.get(node["id"]) if monitored else "UNMONITORED"})
        links = []
        for link in topo.get("links", []):
            ends, statuses = [], []
            for end in (link["a"], link["b"]):
                row = snap.get((end["node"], end["port"]))
                if end["node"] in states:
                    if row is None or row["stale"]:
                        statuses.append("unknown")
                    else:
                        statuses.append(row["category"])
                ends.append({**end, "status": row["status"] if row else None,
                             "stale": bool(row["stale"]) if row else None,
                             "in_mbps": row["in_mbps"] if row else None,
                             "out_mbps": row["out_mbps"] if row else None})
            if not statuses or "unknown" in statuses:
                state = "unknown"
            elif all(s == "up" for s in statuses):
                state = "up"
            else:
                state = "down"
            links.append({"a": ends[0], "b": ends[1], "state": state,
                          "monitored_ends": len(statuses)})
        return {"source": topo.get("source", ""), "nodes": nodes, "links": links}

    # ----------------------------------------------------- period helpers
    def frame_in(self, period: Period, device: str | None = None, interface: str | None = None) -> pd.DataFrame:
        df = self.df
        if period.start is not None:
            df = df[(df["timestamp"] >= period.start) & (df["timestamp"] <= period.end)]
        if device:
            df = df[df["device"] == device]
        if interface:
            df = df[df["interface"] == interface]
        return df

    def _physical(self, df: pd.DataFrame) -> pd.DataFrame:
        return df[~df["interface"].map(self.settings.is_virtual)] if len(df) else df

    def _device_cycle_totals(self, df: pd.DataFrame) -> pd.DataFrame:
        """Per (timestamp, device): summed physical in/out rates (NaN if all unknown)."""
        phys = self._physical(df)
        if phys.empty:
            return pd.DataFrame(columns=["timestamp", "device", "in_mbps", "out_mbps"])
        return (phys.groupby(["timestamp", "device"])[["in_mbps", "out_mbps"]]
                .sum(min_count=1).reset_index())

    def presence_in(self, period: Period) -> pd.DataFrame:
        p = self.presence
        if period.start is None or p.empty:
            return p
        return p[(p.index >= period.start) & (p.index <= period.end)]

    # -------------------------------------------------------- time series
    def traffic_series(self, period: Period, device: str | None = None,
                       interface: str | None = None) -> dict:
        """Bucketed series. Empty buckets are ``None`` so charts show gaps, not zeros."""
        empty = {"buckets": [], "bucket": None, "series": [], "period": period.as_dict()}
        if period.start is None:
            return empty
        freq, size = choose_bucket(period.seconds, self.settings.poll_interval)
        df = self.frame_in(period, device, interface)
        if interface:
            source = df[["timestamp", "device", "in_mbps", "out_mbps"]]
            keys = [interface]
            source = source.assign(key=interface)
        else:
            source = self._device_cycle_totals(df).rename(columns={"device": "key"})
            keys = [device] if device else self.settings.device_names
        index = pd.date_range(pd.Timestamp(period.start).floor(freq), period.end, freq=freq)
        series = []
        if not source.empty:
            grouped = (source.groupby([pd.Grouper(key="timestamp", freq=freq), "key"])[["in_mbps", "out_mbps"]]
                       .agg(["mean", "max"]))
        for key in keys:
            if source.empty or key not in grouped.index.get_level_values("key"):
                data = pd.DataFrame(index=index, columns=grouped.columns if not source.empty else [])
            else:
                data = grouped.xs(key, level="key").reindex(index)
            def col(direction, stat):
                if (direction, stat) not in data.columns:
                    return [None] * len(index)
                return [num(v) for v in data[(direction, stat)].tolist()]
            series.append({"key": key, "in_avg": col("in_mbps", "mean"), "in_max": col("in_mbps", "max"),
                           "out_avg": col("out_mbps", "mean"), "out_max": col("out_mbps", "max")})
        return {"buckets": [iso(t) for t in index], "bucket": freq, "bucket_seconds": size,
                "series": series, "period": period.as_dict(),
                "measure": "interface rate" if interface else "sum of physical interface rates per device"}

    # --------------------------------------------------- period statistics
    def coverage(self, period: Period) -> dict:
        cycles = self.presence_in(period).index
        if period.start is None or len(cycles) == 0:
            return {"cycles": 0, "expected_cycles": None, "coverage_pct": None, "gaps": [],
                    "gap_threshold_s": self.settings.gap_seconds,
                    "gap_seconds_total": 0, "first": None, "last": None, "median_interval_s": None}
        diffs = pd.Series(cycles[1:] - cycles[:-1], dtype="timedelta64[ns]").dt.total_seconds()
        threshold = self.settings.gap_seconds
        gaps = [{"start": iso(cycles[i]), "end": iso(cycles[i + 1]), "seconds": int(diffs.iloc[i])}
                for i in np.flatnonzero(diffs.to_numpy() > threshold)]
        median = float(diffs.median()) if len(diffs) else None
        interval = median or self.settings.poll_interval
        expected = max(1, int(period.seconds // interval) + 1)
        return {
            "cycles": int(len(cycles)),
            "expected_cycles": expected,
            "coverage_pct": min(100.0, round(100.0 * len(cycles) / expected, 1)),
            "median_interval_s": num(median, 1),
            "gaps": sorted(gaps, key=lambda g: -g["seconds"]),
            "gap_seconds_total": int(sum(g["seconds"] for g in gaps)),
            "gap_threshold_s": threshold,
            "first": iso(cycles[0]), "last": iso(cycles[-1]),
        }

    def device_period_stats(self, period: Period) -> list[dict]:
        presence = self.presence_in(period)
        totals = self._device_cycle_totals(self.frame_in(period))
        out = []
        for device in self.settings.devices:
            col = presence[device.name] if device.name in presence else pd.Series(dtype=bool)
            cycles = int(len(col))
            reachable = int(col.sum()) if cycles else 0
            t = totals[totals["device"] == device.name] if len(totals) else totals
            row = {"device": device.name, "ip": device.ip, "cycles": cycles, "reachable_cycles": reachable,
                   "availability_pct": pct(reachable, cycles, 2),
                   "availability_source": self.reachability_source}
            for direction in ("in", "out"):
                values = t[f"{direction}_mbps"].dropna() if len(t) else pd.Series(dtype=float)
                row[f"{direction}_samples"] = int(len(values))
                row[f"{direction}_avg"] = num(values.mean()) if len(values) else None
                row[f"{direction}_min"] = num(values.min()) if len(values) else None
                row[f"{direction}_max"] = num(values.max()) if len(values) else None
                row[f"{direction}_p95"] = num(values.quantile(0.95)) if len(values) else None
                row[f"{direction}_peak_at"] = iso(t.loc[values.idxmax(), "timestamp"]) if len(values) else None
            out.append(row)
        return out

    def interface_period_stats(self, period: Period, device: str | None = None) -> list[dict]:
        df = self.frame_in(period, device)
        if df.empty:
            return []
        df = df.assign(is_up=df["status"].eq("UP"))
        g = df.groupby(["device", "interface"])
        stats = g.agg(samples=("timestamp", "size"), up_samples=("is_up", "sum"),
                      in_known=("in_mbps", "count"), out_known=("out_mbps", "count"),
                      in_avg=("in_mbps", "mean"), in_max=("in_mbps", "max"),
                      out_avg=("out_mbps", "mean"), out_max=("out_mbps", "max"),
                      last_status=("status", "last"), first=("timestamp", "min"), last=("timestamp", "max"))
        order = {name: idx for idx, name in enumerate(self.settings.device_names)}
        rows = []
        for (dev, ifname), r in stats.iterrows():
            rows.append({
                "device": dev, "interface": ifname, "virtual": self.settings.is_virtual(ifname),
                "cabled": (dev, ifname) in self._cabled, "peer": self._cabled.get((dev, ifname)),
                "samples": int(r.samples), "uptime_pct": pct(r.up_samples, r.samples, 2),
                "known_rate_pct": pct(min(r.in_known, r.out_known), r.samples, 1),
                "in_avg": num(r.in_avg), "in_max": num(r.in_max),
                "out_avg": num(r.out_avg), "out_max": num(r.out_max),
                "last_status": r.last_status, "first": iso(r.first), "last": iso(r.last),
                "_sort": (order.get(dev, 99), _interface_sort_key(ifname)),
            })
        rows.sort(key=lambda r: r.pop("_sort"))
        return rows

    # ------------------------------------------------------------- events
    def events(self, period: Period, device: str | None = None, interface: str | None = None,
               limit: int = 500) -> list[dict]:
        """State transitions and collection gaps derived from the history."""
        events = []
        df = self.frame_in(period, device, interface)
        if len(df):
            ordered = df.sort_values(["device", "interface", "timestamp"])
            previous = ordered.groupby(["device", "interface"])["status"].shift()
            changed = ordered[previous.notna() & (previous != ordered["status"])]
            for r, prev in zip(changed.itertuples(index=False), previous[changed.index]):
                to_cat = STATUS_CATEGORY.get(r.status, "other")
                cabled = (r.device, r.interface) in self._cabled
                if to_cat == "up":
                    severity, kind = "info", "interface_up"
                else:
                    severity, kind = ("critical" if cabled else "warning"), "interface_down"
                events.append({"time": iso(r.timestamp), "severity": severity, "type": kind,
                               "device": r.device, "interface": r.interface,
                               "message": f"{r.interface} changed {prev} → {r.status}"})
        if interface is None:
            presence = self.presence_in(period)
            for name in ([device] if device else self.settings.device_names):
                if name not in presence or presence.empty:
                    continue
                col = presence[name]
                prev = col.shift()
                for ts in col.index[(prev == True) & (col == False)]:  # noqa: E712
                    events.append({"time": iso(ts), "severity": "critical", "type": "device_unreachable",
                                   "device": name, "interface": None,
                                   "message": f"{name} stopped answering SNMP ({self.reachability_source})"})
                for ts in col.index[(prev == False) & (col == True)]:  # noqa: E712
                    events.append({"time": iso(ts), "severity": "info", "type": "device_recovered",
                                   "device": name, "interface": None, "message": f"{name} answering SNMP again"})
            if device is None:
                for gap in self.coverage(period)["gaps"]:
                    events.append({"time": gap["start"], "severity": "info", "type": "collection_gap",
                                   "device": None, "interface": None,
                                   "message": f"No data collected for {format_duration(gap['seconds'])} "
                                              f"(until {gap['end'].replace('T', ' ')})"})
        events.sort(key=lambda e: e["time"], reverse=True)
        return events[:limit]

    # ---------------------------------------------------------- summary
    def overall_status(self, alerts: list[dict]) -> dict:
        severities = {a["severity"] for a in alerts}
        if not self.freshness["has_data"]:
            level, label = "unknown", "No data"
        elif "critical" in severities:
            level, label = "critical", "Critical"
        elif "warning" in severities:
            level, label = "warning", "Degraded"
        else:
            level, label = "ok", "Operational"
        return {"level": level, "label": label, "is_fresh": self.freshness["is_fresh"]}


# ------------------------------------------------------------------ utilities
def _nan0(value, default):
    return default if value is None or pd.isna(value) else float(value)


def _interface_sort_key(name: str):
    import re
    prefix = re.match(r"[A-Za-z\-]+", name)
    numbers = tuple(int(n) for n in re.findall(r"\d+", name))
    order = {"FastEthernet": 0, "GigabitEthernet": 0, "Ethernet": 0, "Serial": 1, "Vlan": 2, "Loopback": 3}
    return (order.get(prefix.group(0) if prefix else "", 4), prefix.group(0) if prefix else name, numbers)


def format_duration(seconds) -> str:
    seconds = int(seconds or 0)
    if seconds < 60:
        return f"{seconds}s"
    minutes, sec = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {sec:02d}s"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours}h {minutes:02d}m"
    days, hours = divmod(hours, 24)
    return f"{days}d {hours}h"


def compute_statistics(df, settings: Settings | None = None) -> dict:
    """Backward-compatible summary of a metrics frame (used by older scripts)."""
    analysis = NetworkAnalysis(df if df is not None else None, settings)
    return {"kpis": analysis.kpis, "devices": analysis.device_summaries(),
            "interfaces": analysis.interface_rows(), "freshness": analysis.freshness}
