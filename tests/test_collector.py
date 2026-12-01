"""Collector tests with a mocked SNMP client (no network access)."""

import asyncio
import csv
import json
import tempfile
import time
import unittest
from pathlib import Path

from collector import snmp_collector as c
from tests.helpers import make_settings


def snap(in_octets=0, out_octets=0, uptime=1000, monotonic=None, oper=1, admin=1):
    return c.DeviceSnapshot("router", uptime, {
        "1": c.InterfaceData("1", "FastEthernet0/0", admin, oper, in_octets, out_octets, 64, 100.0),
        "2": c.InterfaceData("2", "Loopback0", 1, 1, 0, 0, 64, None),
    }, monotonic if monotonic is not None else time.monotonic())


class FakeClient:
    """Returns scripted snapshots; raises for devices listed in ``fail``."""

    def __init__(self, fail=()):
        self.fail = set(fail)
        self.calls = 0

    async def snapshot(self, device):
        if device.name in self.fail:
            raise c.SnmpError("No SNMP response received before timeout")
        self.calls += 1
        return snap(in_octets=self.calls * 1_250_000, out_octets=0, monotonic=self.calls * 10.0)


class StatusTests(unittest.TestCase):
    def test_admin_and_oper_status_mapping(self):
        self.assertEqual(c.interface_status(1, 1), "UP")
        self.assertEqual(c.interface_status(1, 2), "DOWN")
        self.assertEqual(c.interface_status(2, 2), "ADMIN_DOWN")
        self.assertEqual(c.interface_status(1, 7), "LOWER_LAYER_DOWN")
        self.assertEqual(c.interface_status(1, None), "UNKNOWN")
        self.assertEqual(c.oper_status_label(2), "DOWN")
        self.assertEqual(c.oper_status_label("up"), "UP")

    def test_build_snapshot_prefers_64bit_and_falls_back_to_32bit(self):
        s = c.build_snapshot(
            sys_name="CORE1", uptime=5, names={"1": "Fa0/0", "2": "Fa0/1", "3": "Null0"},
            admin={"1": 1, "2": 1}, oper={"1": 1, "2": 2},
            hc_in={"1": 100}, hc_out={"1": 200}, lo_in={"2": 7}, lo_out={"2": 8},
            high_speed={"1": 100, "2": 0}, speed={"2": 10_000_000}, monotonic=1.0)
        self.assertNotIn("3", s.interfaces)  # Null0 ignored
        self.assertEqual((s.interfaces["1"].bits, s.interfaces["1"].in_octets), (64, 100))
        self.assertEqual((s.interfaces["2"].bits, s.interfaces["2"].in_octets), (32, 7))
        self.assertEqual(s.interfaces["2"].speed_mbps, 10.0)


class TrackerTests(unittest.TestCase):
    def test_first_cycle_writes_status_with_unknown_rates(self):
        settings = make_settings()
        tracker = c.RateTracker(300)
        rows, notes = tracker.rows(settings.devices[0], snap(monotonic=0), "2030-01-01T12:00:00")
        self.assertEqual(rows[0][1:5], ["CORE1", "192.168.80.10", "FastEthernet0/0", "UP"])
        self.assertEqual(rows[0][5:], ["", ""])  # unknown, not 0
        self.assertEqual(notes["FastEthernet0/0"], "baseline")

        rows, _ = tracker.rows(settings.devices[0], snap(in_octets=1_250_000, monotonic=10), "2030-01-01T12:00:10")
        self.assertEqual(rows[0][5:], ["1.000000", "0.000000"])

    def test_same_ifname_on_two_devices_keeps_separate_baselines(self):
        settings = make_settings()
        tracker = c.RateTracker(300)
        a, b = settings.devices[0], settings.devices[1]
        tracker.rows(a, snap(0, monotonic=0), "t0")
        tracker.rows(b, snap(10_000_000, monotonic=0), "t0")
        rows_a, _ = tracker.rows(a, snap(1_250_000, monotonic=10), "t1")
        rows_b, _ = tracker.rows(b, snap(10_000_000, monotonic=10), "t1")
        self.assertEqual(rows_a[0][5], "1.000000")
        self.assertEqual(rows_b[0][5], "0.000000")

    def test_admin_down_is_written_as_such(self):
        rows, _ = c.RateTracker(300).rows(make_settings().devices[0], snap(oper=2, admin=2), "t")
        self.assertEqual(rows[0][4], "ADMIN_DOWN")


class CycleTests(unittest.TestCase):
    def test_unreachable_device_is_logged_and_does_not_stop_others(self):
        settings = make_settings()
        collector = c.Collector(settings, client=FakeClient(fail={"EDGE1"}))
        metrics, polls = asyncio.run(collector.cycle())
        devices_with_rows = {r[1] for r in metrics}
        self.assertEqual(devices_with_rows, {"CORE1", "EDGE2", "CORE2"})
        by_device = {p[1]: p for p in polls}
        self.assertEqual(by_device["EDGE1"][3], 0)
        self.assertIn("timeout", by_device["EDGE1"][8])
        self.assertEqual(by_device["CORE1"][3], 1)
        self.assertFalse(collector.state["devices"]["EDGE1"]["reachable"])
        self.assertTrue(collector.state["devices"]["CORE1"]["reachable"])
        # all rows of one cycle share one timestamp (needed for availability inference)
        self.assertEqual(len({r[0] for r in metrics}), 1)

    def test_state_never_contains_the_community(self):
        settings = make_settings()
        collector = c.Collector(settings, client=FakeClient())
        asyncio.run(collector.cycle())
        self.assertNotIn("BackboneRead", json.dumps(collector.state))


class FileTests(unittest.TestCase):
    def test_initialize_never_overwrites_existing_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.csv"
            path.write_text("existing,row\n", encoding="utf-8")
            c.initialize_csv(path)
            self.assertEqual(path.read_text(encoding="utf-8"), "existing,row\n")

    def test_append_repairs_missing_trailing_newline(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.csv"
            path.write_text("a,b", encoding="utf-8")  # interrupted previous write
            c.append_csv_rows([["c", "d"]], path)
            with path.open(newline="", encoding="utf-8") as handle:
                self.assertEqual(list(csv.reader(handle)), [["a", "b"], ["c", "d"]])

    def test_header_and_schema_for_new_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.csv"
            c.initialize_csv(path)
            c.append_csv_rows([["2030-01-01T12:00:10", "CORE1", "192.168.80.10", "FastEthernet0/0", "UP", "1.0", ""]], path)
            with path.open(newline="", encoding="utf-8") as handle:
                rows = list(csv.reader(handle))
        self.assertEqual(rows[0], c.CSV_COLUMNS)
        self.assertEqual(rows[1][6], "")

    def test_state_file_written_atomically(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            c.write_state({"a": 1}, path)
            self.assertEqual(json.loads(path.read_text()), {"a": 1})
            self.assertFalse(path.with_suffix(".tmp").exists())

    def test_single_instance_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / ".lock"
            with c.SingleInstanceLock(lock):
                with self.assertRaises(SystemExit):
                    with c.SingleInstanceLock(lock):
                        pass


if __name__ == "__main__":
    unittest.main()
