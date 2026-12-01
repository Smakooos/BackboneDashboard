"""Test helpers. ALL data produced here is SYNTHETIC test data — never real measurements."""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from settings import Thresholds, load_settings

T0 = datetime(2030, 1, 1, 12, 0, 0)  # deliberately far from the real capture dates
COLUMNS = ["timestamp", "device", "ip", "interface", "status", "in_mbps", "out_mbps"]
IPS = {"CORE1": "192.168.80.10", "EDGE1": "10.0.1.1", "EDGE2": "10.0.1.9", "CORE2": "10.0.1.18"}


def make_settings(tmp: Path | None = None, **overrides):
    """Real inventory/topology from config/monitoring.json, data files redirected to ``tmp``."""
    base = load_settings()
    changes = {"exclude_ranges": ()}
    if tmp is not None:
        tmp = Path(tmp)
        changes.update(metrics_file=tmp / "metrics.csv", poll_log_file=tmp / "poll_log.csv",
                       state_file=tmp / "state.json", log_dir=tmp / "logs")
    changes.update(overrides)
    return dataclasses.replace(base, **changes)


def row(ts, device, interface, status="UP", inbound=0.0, outbound=0.0):
    return [ts, device, IPS.get(device, "0.0.0.0"), interface, status, inbound, outbound]


def cycle_rows(ts, devices=("CORE1", "EDGE1", "EDGE2", "CORE2"), overrides=None):
    """One synthetic collection cycle: Fa0/0 + Fa0/1 up (cabled), Fa1/9 down (unused), Vlan1 up."""
    overrides = overrides or {}
    rows = []
    for device in devices:
        for interface, status, rate in (("FastEthernet0/0", "UP", 1.0), ("FastEthernet0/1", "UP", 3.0),
                                        ("FastEthernet1/9", "DOWN", 0.0), ("Vlan1", "UP", 4.0)):
            status, i, o = overrides.get((device, interface), (status, rate, rate / 2))
            rows.append(row(ts, device, interface, status, i, o))
    return rows


def frame(rows) -> pd.DataFrame:
    df = pd.DataFrame(rows, columns=COLUMNS)
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df["in_mbps"] = pd.to_numeric(df["in_mbps"], errors="coerce")
    df["out_mbps"] = pd.to_numeric(df["out_mbps"], errors="coerce")
    return df


def history(cycles=10, step=10, last_devices=("CORE1", "EDGE1", "EDGE2", "CORE2"), overrides_last=None):
    rows = []
    for k in range(cycles):
        ts = T0 + timedelta(seconds=k * step)
        last = k == cycles - 1
        rows += cycle_rows(ts, last_devices if last else ("CORE1", "EDGE1", "EDGE2", "CORE2"),
                           overrides_last if last else None)
    return frame(rows)


def write_csv(path: Path, rows, header=False):
    lines = [",".join(COLUMNS)] if header else []
    for r in rows:
        ts = r[0].isoformat(timespec="seconds") if isinstance(r[0], datetime) else r[0]
        lines.append(",".join("" if v is None else str(v) for v in [ts, *r[1:]]))
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


__all__ = ["T0", "make_settings", "row", "cycle_rows", "frame", "history", "write_csv", "Thresholds"]
