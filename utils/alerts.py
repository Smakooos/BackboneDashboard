"""Active alerts derived from the current network state.

Each rule is explicit and documented so that every alert is defensible:

=====================  ========  ===============================================
Rule                   Severity  Condition
=====================  ========  ===============================================
collector_stale        warning   Latest cycle older than ``stale_after`` seconds
no_data                warning   No measurement at all
device_unreachable     critical  Device did not answer SNMP in the latest cycle
device_never_seen      warning   Device in the inventory but never polled OK
link_down              critical  A port cabled in the topology is not oper-up
interface_went_down    warning   A non-cabled port changed from UP to down in
                                 the last 24 h of data (unused ports that were
                                 *always* down do not alert)
traffic_threshold      warn/crit Rate above the configured thresholds (by
                                 utilization if ifHighSpeed is known, else by
                                 absolute Mbps)
traffic_spike          warning   Rate > mean + k·σ of the same interface over the
                                 previous 24 h of data, with ≥ N samples and the
                                 rate above ``spike_min_mbps`` (avoids alerting
                                 on noise at kbps level)
missing_measurements   info      Up interfaces whose latest rate is unknown
data_quality           info      Rows rejected/excluded/de-duplicated
=====================  ========  ===============================================
"""

from __future__ import annotations

from datetime import timedelta

from utils.analyser import NetworkAnalysis, format_duration
from utils.periods import Period

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}


def _alert(severity, rule, title, message, device=None, interface=None, since=None):
    return {"severity": severity, "rule": rule, "title": title, "message": message,
            "device": device, "interface": interface, "since": since}


def active_alerts(analysis: NetworkAnalysis, device: str | None = None) -> list[dict]:
    alerts: list[dict] = []
    fresh = analysis.freshness
    thresholds = analysis.settings.thresholds

    if not fresh["has_data"]:
        return [_alert("warning", "no_data", "No monitoring data",
                       "The metrics file contains no usable measurements. Start the SNMP collector.")]

    if device is None and not fresh["is_fresh"]:
        alerts.append(_alert(
            "warning", "collector_stale", "Monitoring data is stale",
            f"No SNMP data received since {fresh['last_poll'].replace('T', ' ')} "
            f"({format_duration(fresh['age_seconds'])} ago). States shown are the last known values.",
            since=fresh["last_poll"]))

    for state in analysis.device_states:
        if device and state["device"] != device:
            continue
        if state["status"] == "UNREACHABLE":
            since = state["unreachable_since"] or analysis.freshness["last_poll"]
            detail = f" Last error: {state['last_error']}." if state.get("last_error") else ""
            alerts.append(_alert(
                "critical", "device_unreachable", f"{state['device']} unreachable",
                f"{state['device']} ({state['ip']}) did not answer SNMP in the latest cycle "
                f"(last successful poll {state['last_seen'].replace('T', ' ')}; "
                f"{analysis.reachability_source}).{detail}",
                device=state["device"], since=since))
        elif state["status"] == "NO_DATA":
            alerts.append(_alert("warning", "device_never_seen", f"{state['device']} never polled",
                                 f"{state['device']} ({state['ip']}) is in the inventory but no measurement exists.",
                                 device=state["device"]))

    rows = analysis.interface_rows(device)
    live = [r for r in rows if not r["stale"]]

    for r in live:
        if r["cabled"] and r["category"] != "up":
            alerts.append(_alert(
                "critical", "link_down", f"Link down: {r['device']} {r['interface']}",
                f"{r['device']} {r['interface']} (cabled to {r['peer']}) is {r['status']}.",
                device=r["device"], interface=r["interface"], since=r["last_update"]))

    # Ports that went down recently (state transition), not cabled in the topology.
    if analysis.last_time is not None:
        window = Period("24h", analysis.last_time - timedelta(hours=24), analysis.last_time, "Last 24 hours")
        current = {(r["device"], r["interface"]): r for r in live}
        for event in analysis.events(window, device):
            if event["type"] != "interface_down":
                continue
            key = (event["device"], event["interface"])
            row = current.get(key)
            if row and not row["cabled"] and row["category"] != "up" and \
                    not any(a["rule"] == "interface_went_down" and (a["device"], a["interface"]) == key for a in alerts):
                alerts.append(_alert("warning", "interface_went_down",
                                     f"Interface down: {key[0]} {key[1]}",
                                     f"{key[1]} on {key[0]} went down ({event['message']}).",
                                     device=key[0], interface=key[1], since=event["time"]))

    for r in live:
        if r["traffic_level"] in ("warning", "critical"):
            rate = max(v for v in (r["in_mbps"], r["out_mbps"]) if v is not None)
            if r["threshold_basis"] == "utilization":
                detail = f"utilization {r['utilization_pct']:.1f}% of {r['speed_mbps']:.0f} Mbps"
            else:
                limit = (thresholds.traffic_critical_mbps if r["traffic_level"] == "critical"
                         else thresholds.traffic_warning_mbps)
                detail = f"{rate:.2f} Mbps ≥ {limit:g} Mbps (absolute threshold; speed unknown)"
            alerts.append(_alert(r["traffic_level"], "traffic_threshold",
                                 f"High traffic: {r['device']} {r['interface']}", detail,
                                 device=r["device"], interface=r["interface"], since=r["last_update"]))

    alerts.extend(_spike_alerts(analysis, live))

    missing = [r for r in live if r["category"] == "up" and not r["virtual"] and not r["rate_known"]]
    if missing:
        names = ", ".join(f"{r['device']} {r['interface']}" for r in missing[:6])
        more = f" and {len(missing) - 6} more" if len(missing) > 6 else ""
        alerts.append(_alert("info", "missing_measurements", "Traffic rate unknown",
                             f"{len(missing)} up interface(s) have no valid rate in the latest cycle "
                             f"(first poll, counter reset or missing counter): {names}{more}.", device=device))

    if device is None:
        q = analysis.quality
        parts = []
        if q.get("excluded_rows"):
            parts.append(f"{q['excluded_rows']:,} excluded (configured exclusion ranges)")
        if q.get("duplicate_rows"):
            parts.append(f"{q['duplicate_rows']:,} duplicate measurements merged")
        if q.get("rejected_rows"):
            parts.append(f"{q['rejected_rows']:,} invalid rows rejected")
        if parts:
            alerts.append(_alert("info", "data_quality", "Data quality notes", "; ".join(parts) + "."))

    alerts.sort(key=lambda a: (SEVERITY_ORDER[a["severity"]], a["device"] or "", a["interface"] or ""))
    return alerts


def _spike_alerts(analysis: NetworkAnalysis, live_rows: list[dict]) -> list[dict]:
    t = analysis.settings.thresholds
    last = analysis.last_time
    candidates = [r for r in live_rows if r["category"] == "up" and not r["virtual"] and r["rate_known"]
                  and max(r["in_mbps"], r["out_mbps"]) >= t.spike_min_mbps]
    if not candidates or last is None:
        return []
    history = analysis.df[(analysis.df["timestamp"] >= last - timedelta(hours=24))
                          & (analysis.df["timestamp"] < last)]
    alerts = []
    for r in candidates:
        h = history[(history["device"] == r["device"]) & (history["interface"] == r["interface"])]
        for direction in ("in", "out"):
            values = h[f"{direction}_mbps"].dropna()
            current = r[f"{direction}_mbps"]
            if len(values) < t.spike_min_samples or current < t.spike_min_mbps:
                continue
            mean, std = float(values.mean()), float(values.std())
            if std > 0 and current > mean + t.spike_sigma * std:
                alerts.append(_alert(
                    "warning", "traffic_spike", f"Traffic spike: {r['device']} {r['interface']}",
                    f"{direction}bound {current:.3f} Mbps vs 24 h baseline {mean:.3f} ± {std:.3f} Mbps "
                    f"(> mean + {t.spike_sigma:g}σ, n={len(values)}).",
                    device=r["device"], interface=r["interface"], since=r["last_update"]))
    return alerts


def alert_counts(alerts: list[dict]) -> dict:
    counts = {"critical": 0, "warning": 0, "info": 0}
    for alert in alerts:
        counts[alert["severity"]] += 1
    return counts
