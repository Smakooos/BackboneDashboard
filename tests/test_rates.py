import unittest

from collector.rates import COUNTER32_MAX, CounterSample, compute_rate, counter_delta


def sample(t, inbound, outbound, bits=64, name="Fa0/0", uptime=1000):
    return CounterSample(name, inbound, outbound, bits, t, uptime)


class RateTests(unittest.TestCase):
    def test_first_poll_is_a_baseline_not_zero(self):
        r = compute_rate(None, sample(0, 1000, 1000), 300)
        self.assertIsNone(r.in_mbps)
        self.assertIsNone(r.out_mbps)
        self.assertEqual(r.note, "baseline")

    def test_formula_bytes_times_8_over_elapsed(self):
        # 1,250,000 bytes in 10 s = 10,000,000 bit / 10 s = 1 Mbps
        r = compute_rate(sample(0, 0, 0), sample(10, 1_250_000, 625_000), 300)
        self.assertAlmostEqual(r.in_mbps, 1.0)
        self.assertAlmostEqual(r.out_mbps, 0.5)
        self.assertEqual(r.note, "ok")

    def test_uses_actual_elapsed_time_not_nominal_interval(self):
        r = compute_rate(sample(0, 0, 0), sample(12.5, 1_250_000, 0), 300)
        self.assertAlmostEqual(r.in_mbps, 0.8)

    def test_zero_traffic_is_zero_not_unknown(self):
        r = compute_rate(sample(0, 500, 500), sample(10, 500, 500), 300)
        self.assertEqual((r.in_mbps, r.out_mbps), (0.0, 0.0))

    def test_64bit_counter_reset_is_unknown(self):
        r = compute_rate(sample(0, 10_000, 10_000), sample(10, 50, 20_000), 300)
        self.assertIsNone(r.in_mbps)
        self.assertIsNotNone(r.out_mbps)
        self.assertEqual(r.note, "counter reset")

    def test_32bit_wrap_is_corrected(self):
        prev = COUNTER32_MAX - 1_000
        r = compute_rate(sample(0, prev, 0, bits=32), sample(10, 249_000, 0, bits=32), 300)
        self.assertAlmostEqual(r.in_mbps, 250_000 * 8 / 10 / 1e6)

    def test_32bit_wrap_over_long_window_is_ambiguous(self):
        delta, reason = counter_delta(1000, 10, 32, elapsed=600)
        self.assertIsNone(delta)
        self.assertEqual(reason, "counter reset")

    def test_reboot_detected_from_sysuptime(self):
        r = compute_rate(sample(0, 0, 0, uptime=50_000), sample(10, 100, 100, uptime=200), 300)
        self.assertIsNone(r.in_mbps)
        self.assertEqual(r.note, "device rebooted")

    def test_reindexed_interface_is_unknown(self):
        r = compute_rate(sample(0, 0, 0, name="Fa0/0"), sample(10, 10, 10, name="Fa0/1"), 300)
        self.assertEqual(r.note, "interface re-indexed")

    def test_gap_longer_than_window_is_unknown(self):
        r = compute_rate(sample(0, 0, 0), sample(301, 10, 10), 300)
        self.assertEqual(r.note, "polling gap too long")

    def test_non_positive_elapsed_is_unknown(self):
        r = compute_rate(sample(10, 0, 0), sample(10, 10, 10), 300)
        self.assertEqual(r.note, "invalid elapsed time")

    def test_missing_counter_is_unknown(self):
        r = compute_rate(sample(0, None, 0), sample(10, 100, 100), 300)
        self.assertIsNone(r.in_mbps)
        self.assertEqual(r.note, "missing counter")

    def test_rate_above_interface_speed_is_rejected(self):
        # 200 Mbps measured on a 100 Mbps port → impossible
        r = compute_rate(sample(0, 0, 0), sample(1, 25_000_000, 0), 300, speed_mbps=100)
        self.assertIsNone(r.in_mbps)
        self.assertEqual(r.out_mbps, 0.0)


if __name__ == "__main__":
    unittest.main()
