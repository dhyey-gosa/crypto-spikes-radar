"""v3: the live exit logic must match the backtest's, and features must not look ahead."""
import importlib.util
import unittest

HAVE = importlib.util.find_spec("numpy") is not None and importlib.util.find_spec("pandas") is not None


@unittest.skipUnless(HAVE, "numpy and pandas are needed for the v3 model")
class V3(unittest.TestCase):
    def test_live_exit_matches_backtest(self):
        import numpy as np
        import lab_report
        import tracker
        rng = np.random.default_rng(1)
        T, N = 400, 30
        c = 100 * np.exp(np.cumsum(rng.normal(0, 0.03, (T, N)), axis=0))
        o = np.vstack([c[:1], c[:-1]]) * (1 + rng.normal(0, 0.004, (T, N)))
        h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.01, (T, N))))
        l = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.01, (T, N))))
        pan = dict(o=o, h=h, l=l, c=c)
        ti, ci = rng.integers(0, T - 120, 200), rng.integers(0, N, 200)
        seen = set()
        for name, pol in [(n, p, ) for n, p in lab_report.POLICIES.items()] * 2:
            side = 1 if name not in seen else -1
            seen.add(name)
            r, held = lab_report.simulate(pan, ti, ci, cost=0.0, side=side, **pol)
            for j in range(len(ti)):
                e = o[ti[j] + 1, ci[j]]
                pos, px = dict(entry=e, peak=e, stop=e * (1 - side * pol["sl"]), hours=0, side=side), None
                for k in range(1, pol["hz"] + 1):
                    i = ti[j] + k
                    px = tracker.exit_step(pos, o[i, ci[j]], h[i, ci[j]], l[i, ci[j]], c[i, ci[j]], pol)
                    if px is not None:
                        break
                self.assertAlmostEqual(side * (px / e - 1), r[j], places=9, msg=f"{name} side {side}")
                self.assertEqual(pos["hours"], held[j], msg=name)

    def test_features_do_not_look_ahead(self):
        import numpy as np
        import lab
        rng = np.random.default_rng(2)
        T, N = 1200, 6
        c = 10 * np.exp(np.cumsum(rng.normal(0, 0.02, (T, N)), axis=0))
        P = dict(c=c, o=c * 0.999, h=c * 1.01, l=c * 0.99, qv=rng.uniform(1e5, 1e6, (T, N)))
        P["buy"] = P["qv"] * rng.uniform(0.3, 0.7, (T, N))
        P["oi"] = rng.uniform(1e5, 2e5, (T, N))
        P["fund"] = np.full((T, N), 1e-4)
        P["fx"], P["sp"] = P["qv"].astype(np.float32), P["qv"].astype(np.float32)
        pan = dict(P=P, syms=["BTCUSDT"] + [f"X{k}USDT" for k in range(N - 1)], t0=1_700_000_000 // 3600 * 3600,
                   has_spot=np.ones(N, bool), onboard=np.full(N, 1_600_000_000.0))
        a = {k: np.asarray(v, float)[900] for k, v in lab.features(pan)}
        for k in P:                                    # scramble everything after row 900
            P[k] = P[k].copy()
            P[k][901:] = P[k][901:] * rng.uniform(0.5, 2.0, P[k][901:].shape)
        b = {k: np.asarray(v, float)[900] for k, v in lab.features(pan)}
        for k in a:
            np.testing.assert_allclose(a[k], b[k], rtol=1e-9, equal_nan=True, err_msg=k)


if __name__ == "__main__":
    unittest.main()
