"""Read-only diagnostic of the monitoring data (replaces check_recent.py / diagnose.py).

    python -m tools.data_quality

Never writes to the data files.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from settings import get_settings  # noqa: E402
from utils.alerts import active_alerts  # noqa: E402
from utils.analyser import format_duration  # noqa: E402
from utils.periods import resolve_period  # noqa: E402
from utils.service import MonitoringService  # noqa: E402


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # Windows consoles (cp1252)
    settings = get_settings()
    analysis = MonitoringService(settings).analysis()
    q, f = analysis.quality, analysis.freshness
    print(f"Metrics file      : {settings.metrics_file}")
    print(f"Rows / usable     : {q.get('raw_rows', 0):,} / {q.get('usable_rows', 0):,}")
    print(f"Duplicates merged : {q.get('duplicate_rows', 0):,}   rejected: {q.get('rejected_rows', 0):,}   "
          f"excluded: {q.get('excluded_rows', 0):,}")
    for ex in q.get("exclusions", []):
        print(f"  excluded {ex['rows']:,} rows {ex['start']} -> {ex['end']}: {ex['reason']}")
    if not f["has_data"]:
        print("No usable data.")
        return
    print(f"Data span         : {f['first_poll']} -> {f['last_poll']}  ({f['cycles']:,} cycles)")
    print(f"Freshness         : {'LIVE' if f['is_fresh'] else 'STALE'} (last poll {format_duration(f['age_seconds'])} ago)")
    cov = analysis.coverage(resolve_period("all", analysis.first_time, analysis.last_time))
    print(f"Coverage          : {cov['coverage_pct']}% | {len(cov['gaps'])} gaps | median interval {cov['median_interval_s']} s")
    print(f"Reachability      : {analysis.reachability_source}")
    print()
    print(f"{'Device':7} {'IP':15} {'Status':12} {'Intf':>4} {'Up':>3} {'Down':>4} {'Last seen':20}")
    for d in analysis.device_summaries():
        print(f"{d['device']:7} {d['ip']:15} {d['status']:12} {d['interfaces']:>4} {d['interfaces_up']:>3} "
              f"{d['interfaces_down']:>4} {d['last_seen'] or '-':20}")
    print()
    for alert in active_alerts(analysis):
        print(f"[{alert['severity'].upper():8}] {alert['title']}: {alert['message']}")


if __name__ == "__main__":
    main()
