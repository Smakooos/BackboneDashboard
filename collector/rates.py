"""Pure traffic-rate logic (no SNMP, no I/O) so it can be unit tested exhaustively.

    delta_bytes = current_counter - previous_counter
    rate_bps    = delta_bytes * 8 / elapsed_seconds
    rate_mbps   = rate_bps / 1_000_000

A rate is reported as **unknown** (``None``) — never as 0 — when it cannot be
measured correctly:

* first observation of an interface (baseline only);
* the device rebooted (``sysUpTime`` went backwards) → counters were reset;
* a 64-bit counter went backwards (discontinuity/reset);
* a 32-bit counter went backwards and the window is too long to rule out
  more than one wrap;
* the interface was re-indexed (same ifIndex, different name);
* a counter is missing in either sample;
* elapsed time ≤ 0 or longer than ``max_window`` (rate would be an average
  over a long, unobserved period, e.g. after a device outage);
* the result exceeds the interface speed by more than 10 % (impossible value).

A 32-bit counter that went backwards within a short window is treated as a
single wrap: ``delta += 2**32``.
"""

from __future__ import annotations

from dataclasses import dataclass

COUNTER32_MAX = 2 ** 32
# A 100 Mbps link wraps a 32-bit octet counter in ~343 s; be conservative.
MAX_WRAP_WINDOW = 300.0


@dataclass
class CounterSample:
    name: str
    in_octets: int | None
    out_octets: int | None
    bits: int            # 64 for ifHC*, 32 for ifIn/OutOctets
    monotonic: float     # local monotonic clock (seconds) when sampled
    uptime_ticks: int | None  # device sysUpTime (1/100 s) for reboot detection


@dataclass
class RateResult:
    in_mbps: float | None
    out_mbps: float | None
    note: str  # "ok" or the reason why the rate is unknown


def counter_delta(previous: int | None, current: int | None, bits: int, elapsed: float):
    """Return ``(delta, reason)``; ``delta`` is ``None`` when it cannot be trusted."""
    if previous is None or current is None:
        return None, "missing counter"
    delta = current - previous
    if delta >= 0:
        return delta, "ok"
    if bits == 32 and elapsed <= MAX_WRAP_WINDOW:
        return delta + COUNTER32_MAX, "ok"
    return None, "counter reset"


def compute_rate(previous: CounterSample | None, current: CounterSample,
                 max_window: float, speed_mbps: float | None = None) -> RateResult:
    if previous is None:
        return RateResult(None, None, "baseline")
    if previous.name != current.name:
        return RateResult(None, None, "interface re-indexed")
    if previous.bits != current.bits:
        return RateResult(None, None, "counter type changed")
    if (previous.uptime_ticks is not None and current.uptime_ticks is not None
            and current.uptime_ticks < previous.uptime_ticks):
        return RateResult(None, None, "device rebooted")

    elapsed = current.monotonic - previous.monotonic
    if elapsed <= 0:
        return RateResult(None, None, "invalid elapsed time")
    if elapsed > max_window:
        return RateResult(None, None, "polling gap too long")

    results, notes = [], []
    for attr in ("in_octets", "out_octets"):
        delta, reason = counter_delta(getattr(previous, attr), getattr(current, attr), current.bits, elapsed)
        if delta is None:
            results.append(None)
            notes.append(reason)
            continue
        mbps = delta * 8 / elapsed / 1_000_000
        if speed_mbps and mbps > speed_mbps * 1.1:
            results.append(None)
            notes.append("rate above interface speed")
            continue
        results.append(mbps)
    return RateResult(results[0], results[1], notes[0] if notes else "ok")
