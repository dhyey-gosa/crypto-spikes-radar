"""Network test: the live watchlist features must equal the research features for the same hour.
Run: python -m unittest tests.test_edge_parity   (needs the cache from backtest.py and edge.py fetch)."""
import os
import unittest

import edge
import venues

SYM, T = "RIVERUSDT", 1796054400         # 30 Nov 2026 21:30 IST, minutes before the breakout


@unittest.skipUnless(os.path.exists(os.path.join(edge.CACHE, SYM + edge.SPAN)), "no cache")
class Parity(unittest.TestCase):
    def test_live_equals_research(self):
        research = next(r for r in edge.coin_samples(SYM) if r["T"] == T)
        live = edge.live_row(SYM, T)
        for k in ("px24", "px72", "rng24", "oi_turnover", "rally7d"):
            self.assertAlmostEqual(float(research[k]), float(live[k]), places=6, msg=k)
        self.assertAlmostEqual(research["fs24"] / live["fs24"], 1.0, places=3)


if __name__ == "__main__":
    unittest.main()
