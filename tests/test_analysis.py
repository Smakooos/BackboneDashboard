"""KPI, availability, traffic and alert-rule tests on SYNTHETIC data with hand-computed expectations."""

import math
import unittest
from datetime import timedelta

import pandas as pd

from tests.helpers import T0, cycle_rows, frame, history, make_settings, row
from utils.alerts import active_alerts
from utils.analyser import NetworkAnalysis, choose_bucket, traffic_level
from utils.periods import Period, resolve_period

NOW_FRESH = T0 + timedelta(seconds=95)


def analysis(df, **kw):
    kw.setdefault("now", NOW_FRESH)
    return NetworkAnalysis(df, make_settings(), **kw)


class DeviceStateTests(unittest.TestCase):
    def test_device_missing_from_latest_cycle_is_unreachable(self):
        a = analysis(history(last_devices=("CORE1", "EDGE2")))
        states = {d["device"]: d for d in a.device_states}
        self.assertEqual(states["CORE1"]["status"], "REACHABLE")
        self.assertEqual(states["EDGE1"]["status"], "UNREACHABLE")
        self.assertEqual(states["EDGE1"]["last_seen"], (T0 + timedelta(seconds=80)).isoformat())
        self.assertEqual(states["EDGE1"]["unreachable_since"], (T0 + timedelta(seconds=90)).isoformat())
        self.assertEqual(a.kpis["devices_reachable"], 2)
        self.assertEqual(a.kpis["devices_unreachable"], 2)

    def test_device_never_seen_is_no_data(self):
        df = frame(cycle_rows(T0, ("CORE1",)))
        states = {d["device"]: d["status"] for d in analysis(df).device_states}
        self.assertEqual(states["CORE2"], "NO_DATA")

    def test_poll_log_is_authoritative(self):
        df = history(cycles=2)
        polls = pd.DataFrame({"timestamp": [T0 + timedelta(seconds=10)], "device": ["CORE1"], "reachable": [False],
                              "error": ["timeout"]})
        a = analysis(df, poll_log=polls)
        self.assertEqual(a.device_state("CORE1")["status"], "UNREACHABLE")
        self.assertEqual(a.reachability_source, "poll log")

    def test_freshness(self):
        df = history(cycles=3)
        self.assertTrue(analysis(df, now=T0 + timedelta(seconds=30)).freshness["is_fresh"])
        stale = analysis(df, now=T0 + timedelta(hours=2))
        self.assertFalse(stale.freshness["is_fresh"])
        self.assertEqual(stale.freshness["age_seconds"], 7200 - 20)

    def test_empty_dataset(self):
        a = analysis(frame([]))
        self.assertFalse(a.freshness["has_data"])
        self.assertEqual(a.kpis["interfaces_total"], 0)
        self.assertIsNone(a.kpis["avg_in_mbps"])
        self.assertEqual(a.traffic_series(resolve_period("24h", None, None))["series"], [])
        self.assertEqual(active_alerts(a)[0]["rule"], "no_data")


class KpiTests(unittest.TestCase):
    def test_interface_counts_and_last_known_values(self):
        a = analysis(history(last_devices=("CORE1", "EDGE2", "CORE2")))
        k = a.kpis
        self.assertEqual(k["interfaces_total"], 16)          # 4 devices × 4 interfaces (EDGE1 last known)
        self.assertEqual(k["interfaces_stale"], 4)
        self.assertEqual(k["interfaces_up"], 9)             # 3 reachable × 3 up
        self.assertEqual(k["interfaces_down"], 3)
        self.assertEqual(k["cabled_ports_down"], 0)         # Fa1/9 is not cabled on any router

    def test_average_excludes_virtual_down_unknown_and_stale(self):
        overrides = {("CORE1", "FastEthernet0/1"): ("UP", None, None)}  # unknown rate
        a = analysis(history(cycles=2, last_devices=("CORE1", "EDGE1"), overrides_last=overrides))
        # Active physical up ports with known rates on reachable devices:
        # CORE1 Fa0/0 (1.0), EDGE1 Fa0/0 (1.0), EDGE1 Fa0/1 (3.0) → mean = 5/3
        self.assertAlmostEqual(a.kpis["avg_in_mbps"], round(5 / 3, 6))
        self.assertEqual(a.kpis["avg_sample_size"], 3)
        self.assertEqual(a.kpis["unknown_rate_interfaces"], 1)

    def test_device_throughput_sums_physical_only_and_keeps_unknown(self):
        overrides = {("CORE1", "FastEthernet0/0"): ("UP", None, None), ("CORE1", "FastEthernet0/1"): ("UP", None, None)}
        a = analysis(history(cycles=1, overrides_last=overrides))
        devices = {d["device"]: d for d in a.device_summaries()}
        self.assertEqual(devices["EDGE1"]["in_mbps"], 4.0)   # 1 + 3; Vlan1 (4.0) excluded
        self.assertIsNone(devices["CORE1"]["in_mbps"])       # all physical rates unknown → unknown, not 0

    def test_inbound_and_outbound_are_separate(self):
        a = analysis(history(cycles=1))
        d = a.device_summaries()[0]
        self.assertEqual((d["in_mbps"], d["out_mbps"]), (4.0, 2.0))


class PeriodStatsTests(unittest.TestCase):
    def test_availability_and_throughput_statistics(self):
        a = analysis(history(cycles=10, last_devices=("CORE1",)))
        p = resolve_period("all", a.first_time, a.last_time)
        stats = {d["device"]: d for d in a.device_period_stats(p)}
        self.assertEqual(stats["CORE1"]["availability_pct"], 100.0)
        self.assertEqual(stats["EDGE1"]["availability_pct"], 90.0)   # 9 of 10 cycles
        self.assertEqual(stats["EDGE1"]["in_avg"], 4.0)
        self.assertEqual(stats["EDGE1"]["in_max"], 4.0)

    def test_series_have_gaps_not_zeros(self):
        rows = cycle_rows(T0) + cycle_rows(T0 + timedelta(minutes=50))
        a = analysis(frame(rows), now=T0 + timedelta(minutes=50))
        s = a.traffic_series(resolve_period("1h", a.first_time, a.last_time))
        core1 = s["series"][0]["in_avg"]
        self.assertIn(None, core1)
        self.assertEqual([v for v in core1 if v is not None], [4.0, 4.0])

    def test_coverage_and_gap_detection(self):
        rows = cycle_rows(T0) + cycle_rows(T0 + timedelta(seconds=10)) + cycle_rows(T0 + timedelta(minutes=10))
        a = analysis(frame(rows))
        cov = a.coverage(resolve_period("all", a.first_time, a.last_time))
        self.assertEqual(cov["cycles"], 3)
        self.assertEqual(len(cov["gaps"]), 1)
        self.assertEqual(cov["gaps"][0]["seconds"], 590)

    def test_interface_uptime(self):
        rows = []
        for k, status in enumerate(["UP", "UP", "DOWN", "UP"]):
            rows += cycle_rows(T0 + timedelta(seconds=10 * k), ("CORE1",),
                               {("CORE1", "FastEthernet1/9"): (status, 0.0, 0.0)})
        a = analysis(frame(rows))
        stats = {r["interface"]: r for r in a.interface_period_stats(resolve_period("all", a.first_time, a.last_time))}
        self.assertEqual(stats["FastEthernet1/9"]["uptime_pct"], 75.0)

    def test_events_capture_transitions(self):
        rows = []
        for k, status in enumerate(["UP", "DOWN", "UP"]):
            rows += cycle_rows(T0 + timedelta(seconds=10 * k), ("CORE1", "EDGE1") if k != 1 else ("CORE1",),
                               {("CORE1", "FastEthernet0/0"): (status, 1.0, 1.0)})
        a = analysis(frame(rows))
        types = [e["type"] for e in a.events(resolve_period("all", a.first_time, a.last_time))]
        self.assertEqual(types.count("interface_down"), 1)
        self.assertEqual(types.count("interface_up"), 1)
        self.assertEqual(types.count("device_unreachable"), 1)
        self.assertEqual(types.count("device_recovered"), 1)

    def test_bucket_choice_limits_points(self):
        self.assertEqual(choose_bucket(3600, 10), ("30s", 30))
        self.assertEqual(choose_bucket(86400, 10)[0], "15min")


class AlertTests(unittest.TestCase):
    def rules(self, a):
        return [x["rule"] for x in active_alerts(a)]

    def test_unreachable_device_alert(self):
        alerts = active_alerts(analysis(history(last_devices=("CORE1", "EDGE1", "EDGE2"))))
        crit = [x for x in alerts if x["rule"] == "device_unreachable"]
        self.assertEqual([x["device"] for x in crit], ["CORE2"])

    def test_cabled_port_down_is_critical_unused_port_down_is_not_an_alert(self):
        a = analysis(history(cycles=1, overrides_last={("CORE1", "FastEthernet0/0"): ("DOWN", 0.0, 0.0)}))
        alerts = active_alerts(a)
        link = [x for x in alerts if x["rule"] == "link_down"]
        self.assertEqual(len(link), 1)
        self.assertEqual(link[0]["interface"], "FastEthernet0/0")
        self.assertIn("EDGE1 FastEthernet1/0", link[0]["message"])   # peer from the GNS3 topology
        self.assertFalse(any(x["interface"] == "FastEthernet1/9" for x in alerts))

    def test_non_cabled_port_that_went_down_warns(self):
        rows = cycle_rows(T0, overrides={("CORE1", "FastEthernet1/9"): ("UP", 0.0, 0.0)}) + cycle_rows(T0 + timedelta(seconds=10))
        rules = self.rules(analysis(frame(rows)))
        self.assertIn("interface_went_down", rules)

    def test_stale_data_warning(self):
        self.assertIn("collector_stale", self.rules(analysis(history(), now=T0 + timedelta(days=3))))
        self.assertNotIn("collector_stale", self.rules(analysis(history())))

    def test_absolute_threshold_when_speed_unknown(self):
        a = analysis(history(cycles=1, overrides_last={("CORE1", "FastEthernet0/1"): ("UP", 85.0, 1.0)}))
        alerts = [x for x in active_alerts(a) if x["rule"] == "traffic_threshold"]
        self.assertEqual(alerts[0]["severity"], "critical")
        self.assertIn("absolute", alerts[0]["message"])

    def test_utilization_threshold_only_with_known_speed(self):
        level, basis = traffic_level(75.0, 100.0, make_settings().thresholds)
        self.assertEqual((level, basis), ("warning", "utilization"))
        self.assertEqual(traffic_level(75.0, None, make_settings().thresholds), ("warning", "absolute"))
        self.assertEqual(traffic_level(None, 100.0, make_settings().thresholds)[0], "unknown")

    def test_spike_rule(self):
        rows = []
        for k in range(40):
            rate = 2.0 + (0.1 if k % 2 else -0.1)
            rows.append(row(T0 + timedelta(seconds=10 * k), "CORE1", "FastEthernet0/0", "UP", rate, 0.1))
        rows.append(row(T0 + timedelta(seconds=400), "CORE1", "FastEthernet0/0", "UP", 9.0, 0.1))
        a = analysis(frame(rows), now=T0 + timedelta(seconds=405))
        spikes = [x for x in active_alerts(a) if x["rule"] == "traffic_spike"]
        self.assertEqual(len(spikes), 1)
        self.assertIn("inbound", spikes[0]["message"])

    def test_no_spike_below_minimum_rate(self):
        rows = [row(T0 + timedelta(seconds=10 * k), "CORE1", "FastEthernet0/0", "UP", 0.001, 0.0) for k in range(40)]
        rows.append(row(T0 + timedelta(seconds=400), "CORE1", "FastEthernet0/0", "UP", 0.5, 0.0))
        a = analysis(frame(rows), now=T0 + timedelta(seconds=405))
        self.assertNotIn("traffic_spike", self.rules(a))

    def test_unknown_rate_is_reported(self):
        a = analysis(history(cycles=1, overrides_last={("CORE1", "FastEthernet0/1"): ("UP", None, None)}))
        self.assertIn("missing_measurements", self.rules(a))


class TopologyTests(unittest.TestCase):
    def test_link_states_from_router_ports(self):
        a = analysis(history(cycles=1, last_devices=("CORE1", "EDGE1", "EDGE2"),
                             overrides_last={("EDGE1", "FastEthernet0/1"): ("DOWN", 0.0, 0.0)}))
        links = {(l["a"]["node"], l["a"]["port"], l["b"]["node"]): l["state"] for l in a.topology_view()["links"]}
        # EDGE1 Fa0/1 ↔ EDGE2 Fa0/0 — one end down
        self.assertEqual(links[("EDGE1", "FastEthernet0/1", "EDGE2")], "down")
        # CORE1 Fa1/0 ↔ CORE2 Fa0/0 — CORE2 never seen → unknown
        self.assertEqual(links[("CORE1", "FastEthernet1/0", "CORE2")], "unknown")


if __name__ == "__main__":
    unittest.main()
