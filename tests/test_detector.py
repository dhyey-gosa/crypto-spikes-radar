import unittest

import detector as d

STEP = 300


def flat(n, price=1.0, qv=1000.0):
    return [[i * STEP, price, price * 1.001, price * 0.999, price, qv] for i in range(n)]


def push(bars, close, high=None, low=None, qv=1000.0):
    prev = bars[-1][4]
    high = max(prev, close) if high is None else high
    low = min(prev, close) if low is None else low
    bars.append([bars[-1][0] + STEP, prev, high, low, close, qv])
    return bars


class Features(unittest.TestCase):
    def test_needs_full_day_of_history(self):
        bars = flat(d.DAY + 2)
        self.assertIsNone(d.features(bars, len(bars) - 1))

    def test_flat_market_is_quiet(self):
        bars = flat(400)
        f = d.features(bars, 399)
        self.assertAlmostEqual(f["vol_ratio"], 1.0)
        self.assertAlmostEqual(f["ret15"], 0.0)
        self.assertFalse(f["breakout"])
        self.assertAlmostEqual(f["day_qv"], 1000.0 * d.DAY)

    def test_spike_bar_is_measured(self):
        bars = flat(400)
        push(bars, 1.01, qv=5000)
        push(bars, 1.03, qv=8000)
        push(bars, 1.06, qv=11000)
        f = d.features(bars, len(bars) - 1)
        self.assertAlmostEqual(f["vol_ratio"], 8.0)
        self.assertAlmostEqual(f["ret15"], 0.06)
        self.assertTrue(f["breakout"])

    def test_market_hours_only_coin_has_no_baseline(self):
        bars = flat(400, qv=0.0)
        push(bars, 1.05, qv=50000)
        self.assertIsNone(d.features(bars, len(bars) - 1))

    def test_taker_buy_share(self):
        bars = [b + [600.0] for b in flat(400)]
        self.assertAlmostEqual(d.features(bars, 399)["buy"], 0.6)
        self.assertIsNone(d.tier(dict(Signal.base, buy=0.4)))

    def test_no_lookahead(self):
        bars = flat(400)
        push(bars, 1.05, qv=9000)
        i = len(bars) - 1
        before = d.features(bars, i)
        push(bars, 3.0, qv=10 ** 9)
        self.assertEqual(before, d.features(bars, i))


class Signal(unittest.TestCase):
    base = dict(vol_ratio=8.0, ret15=0.05, breakout=True, ret24=0.06, range24=0.08, day_qv=2e6)

    def test_tiers(self):
        self.assertEqual(d.tier(self.base), "CONFIRMED")
        self.assertEqual(d.tier(dict(self.base, vol_ratio=3.5, ret15=0.025)), "EARLY")
        self.assertIsNone(d.tier(dict(self.base, vol_ratio=1.5)))

    def test_rejects_falling_open_interest_and_dead_coins(self):
        self.assertIsNone(d.tier(self.base, oi30=-0.01))
        self.assertEqual(d.tier(self.base, oi30=0.03), "CONFIRMED")
        self.assertIsNone(d.tier(dict(self.base, range24=0.03)))

    def test_requires_breakout_and_liquidity(self):
        self.assertIsNone(d.tier(dict(self.base, breakout=False)))
        self.assertIsNone(d.tier(dict(self.base, day_qv=1000)))


class Watch(unittest.TestCase):
    base = dict(vol_ratio=6.0, ret15=0.005, dist_high=-0.01, ret24=0.1, range24=0.15, day_qv=1e7)

    def test_accumulation_under_the_high(self):
        self.assertTrue(d.watch(self.base, 0.03))

    def test_needs_open_interest_build(self):
        self.assertFalse(d.watch(self.base, 0.005))
        self.assertFalse(d.watch(self.base, None))

    def test_not_when_price_already_moving_or_far_below_high(self):
        self.assertFalse(d.watch(dict(self.base, ret15=0.05), 0.03))
        self.assertFalse(d.watch(dict(self.base, dist_high=-0.10), 0.03))


class OpenInterest(unittest.TestCase):
    def test_change_over_30_minutes(self):
        self.assertAlmostEqual(d.oi_change([100, 100, 101, 102, 104, 108, 112]), 0.12)
        self.assertIsNone(d.oi_change([100, 101]))


class Outcome(unittest.TestCase):
    def test_target_hit(self):
        bars = flat(3)
        push(bars, 1.2, high=1.2, low=1.0)
        self.assertAlmostEqual(d.trade(bars, 1, tp=0.15, sl=0.07, horizon=10), 0.15)

    def test_stop_wins_when_both_in_same_bar(self):
        bars = flat(3)
        push(bars, 1.0, high=1.3, low=0.8)
        self.assertAlmostEqual(d.trade(bars, 1, tp=0.15, sl=0.07, horizon=10), -0.07)

    def test_gap_through_stop_fills_at_open(self):
        bars = flat(3)
        bars.append([3 * STEP, 0.85, 0.86, 0.84, 0.85, 1000])
        self.assertAlmostEqual(d.trade(bars, 1, tp=0.15, sl=0.07, horizon=10), -0.15)

    def test_time_exit(self):
        bars = flat(3)
        push(bars, 1.05, high=1.05, low=1.0)
        self.assertAlmostEqual(d.trade(bars, 1, tp=0.15, sl=0.07, horizon=3), 0.05)


class Events(unittest.TestCase):
    def test_finds_one_big_rise_once(self):
        bars = flat(300)
        for p in (1.05, 1.12, 1.2, 1.35, 1.5):
            push(bars, p)
        for _ in range(20):
            push(bars, 1.5)
        events = d.find_events(bars, rise=0.30, window=144)
        self.assertEqual(len(events), 1)
        start, early_end = events[0]
        self.assertLess(start, early_end)
        self.assertGreaterEqual(bars[early_end][2], bars[start][3] * 1.15)


if __name__ == "__main__":
    unittest.main()
