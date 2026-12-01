"""Parsing, normalization, caching store, periods (synthetic data)."""

import math
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from settings import ExcludeRange
from tests.helpers import T0, cycle_rows, make_settings, write_csv
from utils.datastore import MetricsStore, PollLogStore
from utils.parser import load_csv, normalize_status, parse_text
from utils.periods import PeriodError, resolve_period


class ParserTests(unittest.TestCase):
    def test_headerless_and_headered_files(self):
        text = "2030-01-01T12:00:00,CORE1,192.168.80.10,FastEthernet0/0,UP,1.5,0.5\n"
        a = parse_text(text)
        b = parse_text("timestamp,device,ip,interface,status,in_mbps,out_mbps\n" + text, has_header=True)
        self.assertEqual(len(a), 1)
        self.assertEqual(a.iloc[0]["in_mbps"], 1.5)
        self.assertEqual(b.iloc[0]["device"], "CORE1")

    def test_empty_rate_stays_unknown_and_negative_is_invalid(self):
        df = parse_text("2030-01-01T12:00:00,CORE1,1.1.1.1,Fa0/0,UP,,-3\n")
        self.assertTrue(math.isnan(df.iloc[0]["in_mbps"]))
        self.assertTrue(math.isnan(df.iloc[0]["out_mbps"]))

    def test_invalid_timestamp_and_missing_fields_rejected(self):
        df = parse_text("not-a-date,CORE1,1.1.1.1,Fa0/0,UP,1,1\n2030-01-01T12:00:00,,1.1.1.1,Fa0/0,UP,1,1\n"
                        "2030-01-01T12:00:00,CORE1,1.1.1.1,Fa0/0,UP,1,1\n")
        self.assertEqual(len(df), 1)

    def test_status_normalization(self):
        for raw, expected in [("1", "UP"), ("2", "DOWN"), ("up", "UP"), ("DOWN", "DOWN"), ("7", "LOWER_LAYER_DOWN"),
                              ("ADMIN_DOWN", "ADMIN_DOWN"), ("critical", "UNKNOWN"), ("garbage", "UNKNOWN"),
                              (None, "UNKNOWN"), ("1.0", "UP")]:
            self.assertEqual(normalize_status(raw), expected, raw)

    def test_load_csv_missing_or_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(load_csv(Path(tmp) / "missing.csv"))
            empty = Path(tmp) / "empty.csv"
            empty.write_text("", encoding="utf-8")
            self.assertIsNone(load_csv(empty))


class StoreTests(unittest.TestCase):
    def test_incremental_reads_dedup_and_partial_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = make_settings(tmp)
            write_csv(settings.metrics_file, cycle_rows(T0, ("CORE1",)))
            store = MetricsStore(settings)
            self.assertEqual(len(store.frame()), 4)

            # Append a new cycle + a duplicate of an existing measurement + a partial line
            more = cycle_rows(T0 + timedelta(seconds=10), ("CORE1",))
            with settings.metrics_file.open("a", encoding="utf-8") as handle:
                for r in more:
                    handle.write(",".join(str(v) for v in [r[0].isoformat(), *r[1:]]) + "\n")
                handle.write(f"{T0.isoformat()},CORE1,192.168.80.10,FastEthernet0/0,UP,9.9,9.9\n")
                handle.write("2030-01-01T12:00:20,CORE1,192.1")  # collector mid-write
            df = store.frame()
            self.assertEqual(len(df), 8)
            self.assertEqual(store.quality().duplicate_rows, 1)
            kept = df[(df.timestamp == T0) & (df.interface == "FastEthernet0/0")].iloc[0]
            self.assertEqual(kept["in_mbps"], 9.9)  # last written wins

            with settings.metrics_file.open("a", encoding="utf-8") as handle:
                handle.write("68.10,FastEthernet0/0,UP,1,1\n")
            self.assertEqual(len(store.frame()), 9)

    def test_exclusion_ranges_are_applied_and_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = make_settings(tmp, exclude_ranges=(ExcludeRange(T0, T0, "synthetic"),))
            write_csv(settings.metrics_file, cycle_rows(T0) + cycle_rows(T0 + timedelta(seconds=10)))
            store = MetricsStore(settings)
            self.assertEqual(len(store.frame()), 16)
            self.assertEqual(store.quality().excluded_rows, 16)

    def test_truncated_file_is_reloaded(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = make_settings(tmp)
            write_csv(settings.metrics_file, cycle_rows(T0) + cycle_rows(T0 + timedelta(seconds=10)))
            store = MetricsStore(settings)
            self.assertEqual(len(store.frame()), 32)
            write_csv(settings.metrics_file, cycle_rows(T0, ("CORE1",)))
            self.assertEqual(len(store.frame()), 4)

    def test_missing_file_reports_error_without_crashing(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = MetricsStore(make_settings(tmp))
            self.assertTrue(store.frame().empty)
            self.assertFalse(store.quality().file_present)
            self.assertTrue(PollLogStore(make_settings(tmp)).frame().empty)

    def test_store_never_modifies_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = make_settings(tmp)
            write_csv(settings.metrics_file, cycle_rows(T0))
            before = settings.metrics_file.read_bytes()
            MetricsStore(settings).frame()
            self.assertEqual(settings.metrics_file.read_bytes(), before)


class PeriodTests(unittest.TestCase):
    first, last = datetime(2030, 1, 1), datetime(2030, 1, 10, 6, 0)

    def test_relative_ranges_anchor_on_latest_data(self):
        p = resolve_period("24h", self.first, self.last)
        self.assertEqual(p.end, self.last)
        self.assertEqual(p.start, self.last - timedelta(hours=24))
        self.assertIn("2030-01-09 06:00", p.describe())

    def test_all_and_custom(self):
        self.assertEqual(resolve_period("all", self.first, self.last).start, self.first)
        p = resolve_period("custom", self.first, self.last, "2030-01-02T00:00", "2030-01-03T00:00")
        self.assertEqual(p.seconds, 86400)

    def test_invalid_inputs(self):
        for args in [("bogus",), ("custom",), ("custom", "2030-01-03", "2030-01-02"), ("custom", "x", "y")]:
            key, *rest = args
            with self.assertRaises(PeriodError):
                resolve_period(key, self.first, self.last, *(rest + [None] * (2 - len(rest))))

    def test_no_data(self):
        p = resolve_period("24h", None, None)
        self.assertIsNone(p.start)
        self.assertIn("no data", p.describe())


if __name__ == "__main__":
    unittest.main()
