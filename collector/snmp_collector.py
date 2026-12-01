"""SNMPv2c collector for the GNS3 backbone routers.

Runs as its own process (never inside Flask) and writes three files:

``data/network_metrics.csv``   one row per interface per cycle (append-only,
                               unchanged 7-column schema; empty rate = unknown)
``data/poll_log.csv``          one row per device per cycle: reachable or not,
                               duration and error (device availability history)
``data/collector_state.json``  latest per-device details: sysName, sysUpTime,
                               ifIndex, admin/oper status, speed (atomic write)

Usage::

    set SNMP_COMMUNITY=...            (PowerShell: $env:SNMP_COMMUNITY = "...")
    python -m collector.snmp_collector          # poll forever
    python -m collector.snmp_collector --once   # one cycle (2 polls → 1 rate)

The community string is read from the environment and is never logged.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import logging
import logging.handlers
import os
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

if __package__ in (None, ""):  # allow "python collector/snmp_collector.py"
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from collector.rates import CounterSample, compute_rate  # noqa: E402
from settings import Device, Settings, get_settings, snmp_community  # noqa: E402

log = logging.getLogger("collector")

CSV_COLUMNS = ["timestamp", "device", "ip", "interface", "status", "in_mbps", "out_mbps"]
POLL_LOG_COLUMNS = ["timestamp", "device", "ip", "reachable", "sys_name", "sys_uptime_s",
                    "interfaces", "duration_ms", "error"]

# SNMPv2-MIB / IF-MIB objects
SYS_NAME = "1.3.6.1.2.1.1.5.0"
SYS_UPTIME = "1.3.6.1.2.1.1.3.0"
IF_DESCR = "1.3.6.1.2.1.2.2.1.2"
IF_SPEED = "1.3.6.1.2.1.2.2.1.5"           # bps (32-bit, saturates at 4.29 Gbps)
IF_ADMIN_STATUS = "1.3.6.1.2.1.2.2.1.7"
IF_OPER_STATUS = "1.3.6.1.2.1.2.2.1.8"
IF_IN_OCTETS = "1.3.6.1.2.1.2.2.1.10"      # 32-bit fallback
IF_OUT_OCTETS = "1.3.6.1.2.1.2.2.1.16"     # 32-bit fallback
IF_HC_IN_OCTETS = "1.3.6.1.2.1.31.1.1.1.6"   # 64-bit (preferred)
IF_HC_OUT_OCTETS = "1.3.6.1.2.1.31.1.1.1.10"  # 64-bit (preferred)
IF_HIGH_SPEED = "1.3.6.1.2.1.31.1.1.1.15"    # Mbps

OPER_STATUS = {1: "UP", 2: "DOWN", 3: "TESTING", 4: "UNKNOWN", 5: "DORMANT",
               6: "NOT_PRESENT", 7: "LOWER_LAYER_DOWN"}
SKIP_INTERFACES = {"null0"}


class SnmpError(RuntimeError):
    pass


# ------------------------------------------------------------------ data model
@dataclass
class InterfaceData:
    if_index: str
    name: str
    admin: int | None
    oper: int | None
    in_octets: int | None
    out_octets: int | None
    bits: int
    speed_mbps: float | None


@dataclass
class DeviceSnapshot:
    sys_name: str
    uptime_ticks: int | None
    interfaces: dict[str, InterfaceData]
    monotonic: float = field(default_factory=time.monotonic)


def interface_status(admin: int | None, oper: int | None) -> str:
    """Combine ifAdminStatus and ifOperStatus into one label."""
    if admin == 2:
        return "ADMIN_DOWN"   # shut down on purpose — not a fault
    if admin == 3:
        return "TESTING"
    return OPER_STATUS.get(oper, "UNKNOWN")


def oper_status_label(value) -> str:
    """Backward-compatible helper: map an ifOperStatus value to a label."""
    text = str(value).strip().lower()
    by_name = {v.lower(): v for v in OPER_STATUS.values()}
    if text in by_name:
        return by_name[text]
    try:
        return OPER_STATUS.get(int(text), "UNKNOWN")
    except ValueError:
        return "UNKNOWN"


# ------------------------------------------------------------------- SNMP I/O
class SnmpClient:
    """Thin async wrapper around pysnmp (imported lazily so tests need no network)."""

    def __init__(self, settings: Settings, community: str):
        from pysnmp.hlapi.v3arch.asyncio import CommunityData, ContextData, SnmpEngine
        self.settings = settings
        self.engine = SnmpEngine()
        self.auth = CommunityData(community, mpModel=1)  # mpModel=1 → SNMPv2c
        self.context = ContextData()

    async def _target(self, ip: str):
        from pysnmp.hlapi.v3arch.asyncio import UdpTransportTarget
        return await UdpTransportTarget.create(
            (ip, self.settings.snmp_port), timeout=self.settings.snmp_timeout,
            retries=self.settings.snmp_retries)

    async def get(self, target, *oids: str) -> dict:
        from pysnmp.hlapi.v3arch.asyncio import ObjectIdentity, ObjectType, get_cmd
        error, status, index, binds = await get_cmd(
            self.engine, self.auth, target, self.context,
            *(ObjectType(ObjectIdentity(oid)) for oid in oids))
        if error:
            raise SnmpError(str(error))
        if status:
            raise SnmpError(f"{status.prettyPrint()} at index {index}")
        return {str(name): value for name, value in binds}

    async def walk(self, target, oid: str) -> dict:
        """Walk one table column → {ifIndex: value}. Missing column → {}."""
        from pysnmp.hlapi.v3arch.asyncio import ObjectIdentity, ObjectType, bulk_walk_cmd
        values = {}
        prefix = oid + "."
        async for error, status, index, binds in bulk_walk_cmd(
                self.engine, self.auth, target, self.context, 0, 25,
                ObjectType(ObjectIdentity(oid)), lexicographicMode=False):
            if error:
                raise SnmpError(str(error))
            if status:
                raise SnmpError(f"{status.prettyPrint()} at index {index}")
            for name, value in binds:
                name = str(name)
                if not name.startswith(prefix):
                    return values
                if _is_snmp_null(value):
                    continue
                values[name[len(prefix):]] = value
        return values

    async def snapshot(self, device: Device) -> DeviceSnapshot:
        target = await self._target(device.ip)
        scalars = await self.get(target, SYS_NAME, SYS_UPTIME)
        names, admin, oper, hc_in, hc_out, high_speed = await asyncio.gather(
            self.walk(target, IF_DESCR), self.walk(target, IF_ADMIN_STATUS),
            self.walk(target, IF_OPER_STATUS), self.walk(target, IF_HC_IN_OCTETS),
            self.walk(target, IF_HC_OUT_OCTETS), self.walk(target, IF_HIGH_SPEED))
        sampled_at = time.monotonic()
        lo_in = lo_out = speed = {}
        if any(i not in hc_in or i not in hc_out for i in names):
            lo_in, lo_out = await asyncio.gather(self.walk(target, IF_IN_OCTETS), self.walk(target, IF_OUT_OCTETS))
        if any(_int(high_speed.get(i)) in (None, 0) for i in names):
            speed = await self.walk(target, IF_SPEED)
        return build_snapshot(
            sys_name=_text(scalars.get(SYS_NAME)), uptime=_int(scalars.get(SYS_UPTIME)),
            names=names, admin=admin, oper=oper, hc_in=hc_in, hc_out=hc_out,
            lo_in=lo_in, lo_out=lo_out, high_speed=high_speed, speed=speed, monotonic=sampled_at)


def _is_snmp_null(value) -> bool:
    return value.__class__.__name__ in {"NoSuchObject", "NoSuchInstance", "EndOfMibView", "Null"}


def _int(value):
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _text(value) -> str:
    if value is None:
        return ""
    return value.prettyPrint() if hasattr(value, "prettyPrint") else str(value)


def build_snapshot(*, sys_name, uptime, names, admin, oper, hc_in, hc_out, lo_in, lo_out,
                   high_speed, speed, monotonic) -> DeviceSnapshot:
    """Assemble walked columns into a snapshot (pure function, unit tested)."""
    interfaces = {}
    for index, raw_name in names.items():
        name = _text(raw_name)
        if name.lower() in SKIP_INTERFACES:
            continue
        if index in hc_in and index in hc_out:
            in_octets, out_octets, bits = _int(hc_in[index]), _int(hc_out[index]), 64
        else:
            in_octets, out_octets, bits = _int(lo_in.get(index)), _int(lo_out.get(index)), 32
        mbps = _int(high_speed.get(index))
        if not mbps:
            bps = _int(speed.get(index))
            mbps = bps / 1_000_000 if bps else None
        interfaces[index] = InterfaceData(index, name, _int(admin.get(index)), _int(oper.get(index)),
                                          in_octets, out_octets, bits, float(mbps) if mbps else None)
    return DeviceSnapshot(sys_name, uptime, interfaces, monotonic)


# --------------------------------------------------------------- rate engine
class RateTracker:
    """Keeps the previous counter sample per (device, ifIndex)."""

    def __init__(self, max_window: float):
        self.max_window = max_window
        self.baselines: dict[tuple[str, str], CounterSample] = {}

    def rows(self, device: Device, snapshot: DeviceSnapshot, timestamp: str) -> tuple[list[list], dict]:
        rows, notes = [], {}
        seen = set()
        for iface in snapshot.interfaces.values():
            key = (device.name, iface.if_index)
            seen.add(key)
            current = CounterSample(iface.name, iface.in_octets, iface.out_octets, iface.bits,
                                    snapshot.monotonic, snapshot.uptime_ticks)
            result = compute_rate(self.baselines.get(key), current, self.max_window, iface.speed_mbps)
            self.baselines[key] = current
            if result.note != "ok":
                notes[iface.name] = result.note
            rows.append([timestamp, device.name, device.ip, iface.name,
                         interface_status(iface.admin, iface.oper),
                         _fmt(result.in_mbps), _fmt(result.out_mbps)])
        # Forget interfaces that disappeared so a re-appearing ifIndex starts fresh.
        for key in [k for k in self.baselines if k[0] == device.name and k not in seen]:
            del self.baselines[key]
        return rows, notes


def _fmt(value):
    return "" if value is None else f"{value:.6f}"


# ------------------------------------------------------------------ file I/O
def initialize_csv(file_path: Path, columns=CSV_COLUMNS):
    """Write a header only when creating a new/empty file (existing data untouched)."""
    file_path = Path(file_path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    if not file_path.exists() or file_path.stat().st_size == 0:
        with file_path.open("w", newline="", encoding="utf-8") as handle:
            csv.writer(handle).writerow(columns)


def append_csv_rows(rows, file_path: Path):
    if not rows:
        return
    file_path = Path(file_path)
    # Guarantee we start on a fresh line even if a previous write was interrupted.
    needs_newline = False
    if file_path.exists() and file_path.stat().st_size > 0:
        with file_path.open("rb") as handle:
            handle.seek(-1, os.SEEK_END)
            needs_newline = handle.read(1) != b"\n"
    with file_path.open("a", newline="", encoding="utf-8") as handle:
        if needs_newline:
            handle.write("\n")
        csv.writer(handle).writerows(rows)


def write_state(state: dict, file_path: Path):
    file_path = Path(file_path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = file_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    os.replace(tmp, file_path)


class SingleInstanceLock:
    """Prevents two collectors from writing the same files (cause of duplicate rows)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.handle = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+")
        try:
            if os.name == "nt":
                import msvcrt
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.handle.close()
            raise SystemExit(f"Another collector is already running (lock: {self.path}).")
        return self

    def __exit__(self, *exc):
        if self.handle:
            self.handle.close()


# ----------------------------------------------------------------- collection
class Collector:
    def __init__(self, settings: Settings, client=None):
        self.settings = settings
        self.client = client
        self.tracker = RateTracker(settings.max_rate_window)
        self.state = {"devices": {}}

    def _client(self):
        if self.client is None:
            self.client = SnmpClient(self.settings, snmp_community())
        return self.client

    async def _poll(self, device: Device):
        started = time.monotonic()
        budget = self.settings.snmp_timeout * (self.settings.snmp_retries + 1) * 4 + 5
        try:
            snapshot = await asyncio.wait_for(self._client().snapshot(device), timeout=budget)
            return snapshot, None, time.monotonic() - started
        except asyncio.TimeoutError:
            return None, f"timeout after {budget:.0f}s", time.monotonic() - started
        except Exception as exc:  # one device must never stop the others
            return None, f"{exc.__class__.__name__}: {exc}" or exc.__class__.__name__, time.monotonic() - started

    async def cycle(self, timestamp: datetime | None = None) -> tuple[list, list]:
        stamp = (timestamp or datetime.now()).isoformat(timespec="seconds")
        results = await asyncio.gather(*(self._poll(d) for d in self.settings.devices))
        metric_rows, poll_rows = [], []
        for device, (snapshot, error, duration) in zip(self.settings.devices, results):
            info = self.state["devices"].setdefault(device.name, {"ip": device.ip})
            if snapshot is None:
                log.warning("event=poll_failed device=%s ip=%s duration_ms=%d error=%r",
                            device.name, device.ip, duration * 1000, error)
                poll_rows.append([stamp, device.name, device.ip, 0, "", "", "", int(duration * 1000), error])
                info.update({"reachable": False, "last_error": error, "last_attempt": stamp})
                continue
            rows, notes = self.tracker.rows(device, snapshot, stamp)
            metric_rows.extend(rows)
            uptime_s = snapshot.uptime_ticks / 100 if snapshot.uptime_ticks is not None else ""
            poll_rows.append([stamp, device.name, device.ip, 1, snapshot.sys_name, uptime_s,
                              len(rows), int(duration * 1000), ""])
            info.update({
                "reachable": True, "last_error": None, "last_attempt": stamp, "last_success": stamp,
                "sys_name": snapshot.sys_name, "sys_uptime_s": uptime_s or None,
                "interfaces": {
                    i.name: {"if_index": i.if_index, "admin": i.admin, "oper": i.oper,
                             "status": interface_status(i.admin, i.oper), "speed_mbps": i.speed_mbps,
                             "counter_bits": i.bits, "rate_note": notes.get(i.name, "ok")}
                    for i in snapshot.interfaces.values()},
            })
            unknown = sum(1 for n in notes.values() if n != "baseline")
            log.info("event=poll_ok device=%s sys_name=%s interfaces=%d unknown_rates=%d baseline=%d duration_ms=%d",
                     device.name, snapshot.sys_name, len(rows), unknown,
                     sum(1 for n in notes.values() if n == "baseline"), duration * 1000)
        self.state["last_cycle"] = stamp
        return metric_rows, poll_rows

    async def run(self, once: bool = False):
        s = self.settings
        initialize_csv(s.metrics_file)
        initialize_csv(s.poll_log_file, POLL_LOG_COLUMNS)
        log.info("event=start devices=%d interval_s=%d timeout_s=%s retries=%d metrics=%s",
                 len(s.devices), s.poll_interval, s.snmp_timeout, s.snmp_retries, s.metrics_file)
        cycles = 2 if once else None  # one rate needs two samples
        while True:
            started = time.monotonic()
            metrics, polls = await self.cycle()
            append_csv_rows(metrics, s.metrics_file)
            append_csv_rows(polls, s.poll_log_file)
            write_state(self.state, s.state_file)
            if cycles is not None:
                cycles -= 1
                if cycles == 0:
                    return
            await asyncio.sleep(max(0.0, s.poll_interval - (time.monotonic() - started)))


def configure_logging(settings: Settings):
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s level=%(levelname)s component=%(name)s %(message)s")
    file_handler = logging.handlers.RotatingFileHandler(
        settings.log_dir / "collector.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    console = logging.StreamHandler()
    for handler in (file_handler, console):
        handler.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
    root.handlers[:] = [file_handler, console]
    logging.getLogger("pysnmp").setLevel(logging.WARNING)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Poll the backbone routers over SNMPv2c.")
    parser.add_argument("--once", action="store_true", help="run two cycles (baseline + one rate) and exit")
    args = parser.parse_args(argv)
    settings = get_settings()
    configure_logging(settings)
    with SingleInstanceLock(settings.metrics_file.parent / ".collector.lock"):
        try:
            asyncio.run(Collector(settings).run(once=args.once))
        except KeyboardInterrupt:
            log.info("event=stop reason=keyboard_interrupt")


if __name__ == "__main__":
    main()
