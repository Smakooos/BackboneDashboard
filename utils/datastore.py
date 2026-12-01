"""Cached, incremental, read-only access to the collector output files.

The collector only ever *appends* to ``network_metrics.csv``. The store keeps
the parsed frame in memory and, when the file grows, parses only the newly
appended bytes, so page loads do not re-read the whole history. If the file
shrinks or is replaced, it is reloaded from scratch.

The store never writes to the data files.

Data-quality handling (reported, never silent):
* rows with an unparseable timestamp / missing device or interface → rejected;
* rows inside a configured exclusion range (e.g. synthetic data) → excluded;
* repeated ``(timestamp, device, interface)`` measurements → de-duplicated,
  keeping the last row written.
"""

from __future__ import annotations

import io
import json
import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from settings import Settings
from utils.parser import _looks_like_header, empty_frame, normalize_frame, read_raw

log = logging.getLogger(__name__)

POLL_LOG_COLUMNS = ["timestamp", "device", "ip", "reachable", "sys_name",
                    "sys_uptime_s", "interfaces", "duration_ms", "error"]


@dataclass
class DataQuality:
    file_present: bool = False
    raw_rows: int = 0
    rejected_rows: int = 0
    excluded_rows: int = 0
    duplicate_rows: int = 0
    unknown_device_rows: int = 0
    usable_rows: int = 0
    exclusions: list = field(default_factory=list)
    error: str | None = None

    def as_dict(self) -> dict:
        return dict(self.__dict__)


class MetricsStore:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.path = Path(settings.metrics_file)
        self._lock = threading.Lock()
        self._reset()

    def _reset(self):
        self._raw = empty_frame()
        self._offset = 0
        self._has_header = None
        self._signature = None
        self._clean = empty_frame()
        self._quality = DataQuality()
        self._rejected = 0

    # ------------------------------------------------------------------ public
    def frame(self) -> pd.DataFrame:
        """Normalized, de-duplicated, exclusion-filtered measurements (read-only)."""
        self._refresh()
        return self._clean

    def quality(self) -> DataQuality:
        self._refresh()
        return self._quality

    # ----------------------------------------------------------------- loading
    def _refresh(self):
        with self._lock:
            try:
                stat = self.path.stat()
            except FileNotFoundError:
                if self._signature is not None or not self._quality.error:
                    self._reset()
                    self._quality = DataQuality(file_present=False, error="Metrics file not found")
                return
            signature = (stat.st_size, stat.st_mtime_ns)
            if signature == self._signature:
                return
            try:
                if stat.st_size < self._offset or self._signature is None:
                    self._reset()
                self._read_from_offset()
                self._signature = signature
                self._rebuild()
            except Exception as exc:  # keep the last good data, surface the error
                log.exception("Failed to load metrics file %s", self.path)
                self._quality.error = f"Could not read metrics file: {exc.__class__.__name__}"

    def _read_from_offset(self):
        with self.path.open("rb") as handle:
            handle.seek(self._offset)
            chunk = handle.read()
        # Only consume complete lines: the collector may be mid-write.
        end = chunk.rfind(b"\n")
        if end < 0:
            return
        complete = chunk[: end + 1]
        text = complete.decode("utf-8", errors="replace")
        if self._has_header is None:
            self._has_header = _looks_like_header(text.split("\n", 1)[0])
        has_header_now = self._has_header and self._offset == 0
        if text.strip():
            raw = read_raw(io.StringIO(text), has_header_now)
            new_rows, rejected = normalize_frame(raw)
            self._rejected += rejected
            if not new_rows.empty:
                self._raw = new_rows if self._raw.empty else pd.concat([self._raw, new_rows], ignore_index=True)
        self._offset += len(complete)

    def _rebuild(self):
        frame = self._raw
        quality = DataQuality(file_present=True, raw_rows=len(frame) + self._rejected,
                              rejected_rows=self._rejected)

        for rng in self.settings.exclude_ranges:
            mask = (frame["timestamp"] >= rng.start) & (frame["timestamp"] <= rng.end)
            count = int(mask.sum())
            if count:
                frame = frame[~mask]
            quality.exclusions.append({"start": rng.start.isoformat(), "end": rng.end.isoformat(),
                                       "reason": rng.reason, "rows": count})
            quality.excluded_rows += count

        known = frame["device"].isin(self.settings.device_names) if self.settings.devices else None
        if known is not None:
            quality.unknown_device_rows = int((~known).sum())

        before = len(frame)
        frame = frame.drop_duplicates(subset=["timestamp", "device", "interface"], keep="last")
        quality.duplicate_rows = before - len(frame)

        frame = frame.sort_values(["timestamp", "device", "interface"], kind="stable").reset_index(drop=True)
        quality.usable_rows = len(frame)
        self._clean = frame
        self._quality = quality


class PollLogStore:
    """Per-device poll outcomes written by the collector (may not exist yet)."""

    def __init__(self, settings: Settings):
        self.path = Path(settings.poll_log_file)
        self._lock = threading.Lock()
        self._signature = None
        self._frame = self._empty()

    @staticmethod
    def _empty() -> pd.DataFrame:
        return pd.DataFrame({
            "timestamp": pd.Series(dtype="datetime64[ns]"),
            "device": pd.Series(dtype=str), "reachable": pd.Series(dtype=bool),
            "error": pd.Series(dtype=str),
        })

    def frame(self) -> pd.DataFrame:
        with self._lock:
            try:
                stat = self.path.stat()
            except FileNotFoundError:
                if self._signature is not None:  # file was removed
                    self._signature, self._frame = None, self._empty()
                return self._frame
            signature = (stat.st_size, stat.st_mtime_ns)
            if signature != self._signature:
                try:
                    raw = pd.read_csv(self.path, dtype=str, keep_default_na=False, on_bad_lines="skip")
                    raw.columns = [c.strip().lower() for c in raw.columns]
                    raw["timestamp"] = pd.to_datetime(raw["timestamp"], errors="coerce", format="ISO8601")
                    raw["reachable"] = raw["reachable"].str.strip().isin(["1", "true", "True"])
                    raw = raw[raw["timestamp"].notna()]
                    self._frame = raw.drop_duplicates(["timestamp", "device"], keep="last") \
                        .sort_values("timestamp").reset_index(drop=True)
                    self._signature = signature
                except Exception:
                    log.exception("Failed to read poll log %s", self.path)
            return self._frame


def read_collector_state(settings: Settings) -> dict:
    """Latest per-device details written by the collector (sysName, uptime, speeds)."""
    path = Path(settings.state_file)
    if not path.exists():
        return {}
    try:
        with path.open(encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        log.warning("Collector state file %s is unreadable", path)
        return {}
