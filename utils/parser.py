"""Parsing and normalization of the collector CSV (``network_metrics.csv``).

Schema (unchanged from the original collector, header optional)::

    timestamp, device, ip, interface, status, in_mbps, out_mbps

Normalization rules
-------------------
* ``timestamp`` → ``datetime64``; unparseable rows are rejected (counted).
* ``status`` → canonical label (see :data:`STATUS_LABELS`). Both the numeric
  ifOperStatus codes written by early versions and text labels are accepted.
* ``in_mbps`` / ``out_mbps`` → float. An **empty cell means "rate unknown"**
  (first poll, counter reset, missing counter) and stays ``NaN``: it is never
  converted to zero traffic. Negative values are invalid and become ``NaN``.
"""

from __future__ import annotations

import io
import logging
from pathlib import Path

import numpy as np
import pandas as pd

log = logging.getLogger(__name__)

SNMP_COLUMNS = ["timestamp", "device", "ip", "interface", "status", "in_mbps", "out_mbps"]

# Canonical interface status labels (derived from IF-MIB ifOperStatus / ifAdminStatus).
STATUS_LABELS = ["UP", "DOWN", "LOWER_LAYER_DOWN", "NOT_PRESENT", "ADMIN_DOWN",
                 "TESTING", "DORMANT", "UNKNOWN"]

_STATUS_ALIASES = {
    "1": "UP", "up": "UP", "online": "UP", "active": "UP",
    "2": "DOWN", "down": "DOWN", "offline": "DOWN", "inactive": "DOWN",
    "3": "TESTING", "testing": "TESTING", "warning": "TESTING", "warn": "TESTING",
    "4": "UNKNOWN", "unknown": "UNKNOWN",
    "5": "DORMANT", "dormant": "DORMANT",
    "6": "NOT_PRESENT", "notpresent": "NOT_PRESENT", "not_present": "NOT_PRESENT",
    "7": "LOWER_LAYER_DOWN", "lowerlayerdown": "LOWER_LAYER_DOWN", "lower_layer_down": "LOWER_LAYER_DOWN",
    "admin_down": "ADMIN_DOWN", "admindown": "ADMIN_DOWN", "admin-down": "ADMIN_DOWN",
    # Legacy label: the first collector mapped every unrecognised value to CRITICAL.
    "critical": "UNKNOWN",
}

# Status → coarse category used by every KPI, chart and report.
STATUS_CATEGORY = {
    "UP": "up",
    "DOWN": "down", "LOWER_LAYER_DOWN": "down", "NOT_PRESENT": "down",
    "ADMIN_DOWN": "admin_down",
    "TESTING": "other", "DORMANT": "other", "UNKNOWN": "other",
}


def normalize_status(value) -> str:
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return "UNKNOWN"
    text = str(value).strip()
    if text.endswith(".0"):  # "1.0" when pandas inferred floats
        text = text[:-2]
    return _STATUS_ALIASES.get(text.lower(), "UNKNOWN")


def _looks_like_header(first_line: str) -> bool:
    return first_line.strip().lower().startswith("timestamp")


def read_raw(text_or_buffer, has_header: bool) -> pd.DataFrame:
    """Read CSV text with every column as string (no type guessing)."""
    return pd.read_csv(
        text_or_buffer,
        header=0 if has_header else None,
        names=None if has_header else SNMP_COLUMNS,
        dtype=str,
        keep_default_na=False,
        na_values=[""],
        skip_blank_lines=True,
        on_bad_lines="skip",
        engine="c",
    )


def normalize_frame(raw: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Return ``(clean_frame, rejected_row_count)``."""
    if raw is None or raw.empty:
        return empty_frame(), 0

    frame = raw.copy()
    frame.columns = [str(c).strip().lower() for c in frame.columns]
    missing = [c for c in SNMP_COLUMNS if c not in frame.columns]
    if missing:
        raise ValueError(f"CSV is missing required columns: {', '.join(missing)}")
    frame = frame[SNMP_COLUMNS]

    frame["timestamp"] = pd.to_datetime(frame["timestamp"], errors="coerce", format="ISO8601")
    for column in ("device", "ip", "interface"):
        frame[column] = frame[column].astype("string").str.strip()
    for column in ("in_mbps", "out_mbps"):
        values = pd.to_numeric(frame[column], errors="coerce")
        frame[column] = values.where(values >= 0)  # negative rate = invalid → unknown

    valid = frame["timestamp"].notna() & frame["device"].notna() & frame["interface"].notna() \
        & (frame["device"] != "") & (frame["interface"] != "")
    rejected = int((~valid).sum())
    frame = frame[valid].copy()
    frame["status"] = frame["status"].map(normalize_status)
    for column in ("device", "ip", "interface"):
        frame[column] = frame[column].astype(str)
    return frame.reset_index(drop=True), rejected


def empty_frame() -> pd.DataFrame:
    return pd.DataFrame({
        "timestamp": pd.Series(dtype="datetime64[ns]"),
        "device": pd.Series(dtype=str), "ip": pd.Series(dtype=str),
        "interface": pd.Series(dtype=str), "status": pd.Series(dtype=str),
        "in_mbps": pd.Series(dtype=float), "out_mbps": pd.Series(dtype=float),
    })


def load_csv(file_path):
    """Load and normalize a metrics CSV. Returns ``None`` if missing/empty/unreadable.

    Kept for backward compatibility; the web application uses
    :class:`utils.datastore.MetricsStore`, which adds caching, de-duplication
    and exclusion handling on top of this function's normalization.
    """
    path = Path(file_path)
    if not path.exists():
        log.warning("Metrics file %s not found", path)
        return None
    try:
        with path.open(encoding="utf-8") as handle:
            first = handle.readline()
        if not first.strip():
            return None
        frame, _ = normalize_frame(read_raw(path, _looks_like_header(first)))
        return None if frame.empty else frame
    except (pd.errors.EmptyDataError, ValueError, OSError) as exc:
        log.error("Could not read metrics file %s: %s", path, exc)
        return None


def parse_text(text: str, has_header: bool = False) -> pd.DataFrame:
    """Helper for tests: parse CSV text into a normalized frame."""
    frame, _ = normalize_frame(read_raw(io.StringIO(text), has_header))
    return frame
