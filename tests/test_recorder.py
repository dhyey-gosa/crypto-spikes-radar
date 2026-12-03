"""Recorder: depth bands, liquidation parsing, daily files."""
import csv
import json
import os
import tempfile
import unittest

import recorder


class Recorder(unittest.TestCase):
    def test_bands(self):
        bids = [(99.95, 1000.0), (99.8, 2000.0), (99.0, 4000.0), (97.0, 8000.0)]
        asks = [(100.05, 500.0), (100.4, 1500.0), (101.5, 3000.0)]
        mid, spread, bid, ask, br, ar, b0, a0 = recorder.bands(bids, asks)
        self.assertAlmostEqual(mid, 100.0)
        self.assertAlmostEqual(spread, 100.05 / 99.95 - 1)
        self.assertEqual(bid, [1000.0, 3000.0, 3000.0, 7000.0, 7000.0])      # 0.1%, 0.25%, 0.5%, 1%, 2%
        self.assertEqual(ask, [500.0, 500.0, 2000.0, 2000.0, 5000.0])
        self.assertAlmostEqual(br, 0.03)
        self.assertAlmostEqual(ar, 0.015)
        self.assertEqual((b0, a0), (1000.0, 500.0))
        self.assertIsNone(recorder.bands([], asks))
        self.assertIsNone(recorder.bands([(101.0, 1.0)], [(100.0, 1.0)]))      # crossed book

    def test_liquidation_rows(self):
        msg = json.dumps({"e": "forceOrder", "E": 5, "o": {"s": "RIVERUSDT", "S": "SELL", "q": "80", "p": "1.0",
                                                           "ap": "1.0158", "z": "77.4", "T": 1796298911164}})
        self.assertEqual(recorder.liq_rows(msg), [[1796298911164, "RIVERUSDT", "long", "1.0158", "77.4", 78.62]])
        buy = json.dumps([{"o": {"s": "X", "S": "BUY", "ap": "2", "z": "3", "T": 1}}])
        self.assertEqual(recorder.liq_rows(buy)[0][2], "short")                # a BUY closes a liquidated short

    def test_daily_file_handles_non_ascii_symbols(self):
        with tempfile.TemporaryDirectory() as d:
            old, recorder.REC = recorder.REC, d
            try:
                f = recorder.Daily("liq", ["ts", "symbol"])
                f.write([[1, "币安人生USDT"], [2, "BTCUSDT"]])
                f.write([[3, "ETHUSDT"]])
                f.fh.close()
                path = os.path.join(d, "liq", os.listdir(os.path.join(d, "liq"))[0])
                rows = list(csv.reader(open(path, encoding="utf-8")))
            finally:
                recorder.REC = old
            self.assertEqual(rows, [["ts", "symbol"], ["1", "币安人生USDT"], ["2", "BTCUSDT"], ["3", "ETHUSDT"]])


if __name__ == "__main__":
    unittest.main()
