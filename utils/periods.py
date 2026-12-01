"""Analysis periods.

Relative ranges (``1h``, ``24h``, ``7d``, ``30d``) are anchored on the **most
recent measurement**, not on the wall clock: when the lab collector is stopped
the dashboard still analyses the last hour/day of data that actually exists,
and every view states the exact period it used.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

RANGES = {
    "1h": (timedelta(hours=1), "Last hour"),
    "24h": (timedelta(hours=24), "Last 24 hours"),
    "7d": (timedelta(days=7), "Last 7 days"),
    "30d": (timedelta(days=30), "Last 30 days"),
}
DEFAULT_RANGE = "24h"


class PeriodError(ValueError):
    """Invalid user-supplied period (reported to the client as HTTP 400)."""


@dataclass(frozen=True)
class Period:
    key: str
    start: datetime | None
    end: datetime | None
    label: str

    @property
    def seconds(self) -> float:
        if self.start is None or self.end is None:
            return 0.0
        return (self.end - self.start).total_seconds()

    def describe(self) -> str:
        if self.start is None or self.end is None:
            return f"{self.label} (no data)"
        return f"{self.label}: {self.start:%Y-%m-%d %H:%M} → {self.end:%Y-%m-%d %H:%M}"

    def as_dict(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "start": self.start.isoformat(timespec="seconds") if self.start else None,
            "end": self.end.isoformat(timespec="seconds") if self.end else None,
            "description": self.describe(),
        }


def _parse_datetime(value: str, name: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.strip())
    except (AttributeError, ValueError):
        raise PeriodError(f"'{name}' must be an ISO date/time such as 2026-09-21T08:00") from None
    return parsed.replace(tzinfo=None)


def resolve_period(key: str | None, first: datetime | None, last: datetime | None,
                   start: str | None = None, end: str | None = None) -> Period:
    """Build a :class:`Period` from request parameters and the data's time span."""
    key = (key or DEFAULT_RANGE).strip().lower()

    if key == "custom":
        if not start or not end:
            raise PeriodError("A custom range needs both 'start' and 'end'.")
        start_dt, end_dt = _parse_datetime(start, "start"), _parse_datetime(end, "end")
        if start_dt >= end_dt:
            raise PeriodError("'start' must be earlier than 'end'.")
        return Period("custom", start_dt, end_dt, "Custom range")

    if key == "all":
        return Period("all", first, last, "All collected data")

    if key not in RANGES:
        allowed = ", ".join([*RANGES, "all", "custom"])
        raise PeriodError(f"Unknown range '{key}'. Allowed values: {allowed}.")

    delta, label = RANGES[key]
    if last is None:
        return Period(key, None, None, label)
    return Period(key, last - delta, last, f"{label} of collected data")
