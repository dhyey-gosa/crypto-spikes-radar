import unittest

import venues as v


class Names(unittest.TestCase):
    def test_coin_of_strips_multiplier_prefix(self):
        self.assertEqual(v.coin_of("RIVERUSDT"), "RIVER")
        self.assertEqual(v.coin_of("1000PEPEUSDT"), "PEPE")
        self.assertEqual(v.coin_of("1000000MOGUSDT"), "MOG")
        self.assertEqual(v.coin_of("1INCHUSDT"), "1INCH")

    def test_names_uses_listings(self):
        v._lists = {"binance_spot": {"PEPEUSDT"}, "bybit_linear": {"1000PEPEUSDT"}, "bybit_spot": set(),
                    "bitget_spot": {"PEPEUSDT"}, "bitget_fut": set(), "gate_fut": {"PEPE_USDT"}}
        v._lists_at = 9e18
        try:
            n = v.names("1000PEPEUSDT")
        finally:
            v._lists, v._lists_at = {}, 0.0
        self.assertEqual(n, {"binance_spot": "PEPEUSDT", "bybit_linear": "1000PEPEUSDT", "bybit_spot": None,
                             "bitget_spot": "PEPEUSDT", "bitget_fut": None, "gate_fut": "PEPE_USDT"})


class Windows(unittest.TestCase):
    def test_sum_uses_only_completed_hours_before_end(self):
        end = 100 * 3600
        rows = [((end - k * 3600), 1.0) for k in range(0, 26)]     # includes the hour AT end
        self.assertEqual(v._sum_window(rows, end), 24.0)

    def test_sum_rejects_gappy_history(self):
        end = 100 * 3600
        self.assertIsNone(v._sum_window([(end - k * 3600, 1.0) for k in range(1, 10)], end))

    def test_oi_pct_needs_both_ends(self):
        self.assertAlmostEqual(v._pct({1000: 100.0, 2800: 110.0}, 2800), 0.10)
        self.assertIsNone(v._pct({2800: 110.0}, 2800))


class Failures(unittest.TestCase):
    def setUp(self):
        import urllib.error
        self.real = v.feeds.get
        def boom(base, path, tries=4, **p):
            if "notfound" in path:
                raise urllib.error.HTTPError(base, 400, "bad symbol", {}, None)
            raise urllib.error.URLError("timed out")
        v.feeds.get = boom
        v._dead.clear()

    def tearDown(self):
        v.feeds.get = self.real
        v._dead.clear()

    def test_core_venue_failure_is_not_silently_empty(self):
        with self.assertRaises(v.Unavailable):
            v._get(v.BYBIT, "/x")
        self.assertNotIn(v.BYBIT, v._dead)

    def test_optional_venue_failure_is_skipped(self):
        self.assertIsNone(v._get(v.GATE, "/x", optional=True))
        self.assertIn(v.GATE, v._dead)

    def test_unknown_symbol_is_empty_not_failure(self):
        self.assertIsNone(v._get(v.BYBIT, "/notfound"))


if __name__ == "__main__":
    unittest.main()
