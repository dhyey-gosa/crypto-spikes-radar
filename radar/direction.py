"""Does the order book or trader positioning tell the DIRECTION of a hot coin's next move?

    python radar/book_hist.py        # historical depth + positioning for hot coin-days
    python radar/direction.py        # the test

Rows: coin-hours the v3 model marked hot (top 20% of pump + dump odds), liquid on Delta, out of
sample. Question: which comes first within 24h, +15% or -15%?
  A = a direction model on what we already had (v3 odds + price / volume / funding features)
  B = the same plus order-book depth and positioning features from Binance's archive
Both are trained walk-forward (only on earlier months, 72h gap). If B beats A, the book knows
something. Then B's calls are traded at Delta prices with costs and funding.
"""
import os

import numpy as np
import pandas as pd

import lab
import lab_report as R
from book_hist import DIR

H = 3600
BASE = ["ret1", "ret4", "ret24", "rng24", "hrs_since_rally", "funding", "oi24", "oi4", "buy4", "buy24", "vpin4",
        "upwick24", "dnwick24", "dd14", "dist7", "pos7", "xrank_ret24", "mkt_ret24", "btc_ret24", "z4", "upvol24"]
EXITS = {"tp15/sl10 24h": dict(sl=.10, tp=.15, hz=24), "tp30/sl10 24h": dict(sl=.10, tp=.30, hz=24),
         "sl8 trail15 48h": dict(sl=.08, trail=.15, arm=.0, hz=48)}


def coin_frames():
    """{sym: DataFrame indexed by hour-open epoch with book / positioning features}."""
    files = {}
    for f in os.listdir(DIR):
        if f.endswith(".npz") and not f.endswith(".tmp.npz"):
            files.setdefault(f[:-15], []).append(f[-14:-4])
    out = {}
    for sym, days in files.items():
        idx, B, L, M = [], [], [], []
        for d in sorted(days):
            z = np.load(os.path.join(DIR, f"{sym}-{d}.npz"))
            e = int(pd.Timestamp(d, tz="UTC").timestamp())
            idx += [e + h * H for h in range(24)]
            B.append(z["book"]); L.append(z["last"]); M.append(z["met"])
        B, L, M = (np.concatenate(x).astype(float) for x in (B, L, M))
        full = np.arange(idx[0], idx[-1] + H, H)
        df = pd.DataFrame(index=idx)
        bid = {k: B[:, c] for k, c in ((1, 4), (2, 3), (5, 0))}
        ask = {k: B[:, c] for k, c in ((1, 5), (2, 6), (5, 9))}
        for k in (1, 2, 5):
            df[f"imb{k}"] = (bid[k] - ask[k]) / (bid[k] + ask[k])
        df["imb1_last"] = (L[:, 4] - L[:, 5]) / (L[:, 4] + L[:, 5])
        df["bid1"], df["ask1"], df["bid5"], df["ask5"] = bid[1], ask[1], bid[5], ask[5]
        df["near_bid"], df["near_ask"] = bid[1] / bid[5], ask[1] / ask[5]
        df["oi"], df["taker"] = M[:, 0], M[:, 4]
        for name, c in (("top_acc", 1), ("top_pos", 2), ("glob", 3)):
            df[name] = np.log(np.where(M[:, c] > 0, M[:, c], np.nan))
        df = df.reindex(full)
        prev = lambda s, w: s.shift(1).rolling(w, min_periods=max(2, w // 2)).mean()
        f = pd.DataFrame(index=full)
        for k in ("imb1", "imb2", "imb5", "imb1_last", "near_bid", "near_ask", "top_acc", "top_pos", "glob", "taker"):
            f[k] = df[k]
        f["imb1_vs6h"] = df["imb1"] - prev(df["imb1"], 6)
        f["bid1_vs6h"], f["ask1_vs6h"] = df["bid1"] / prev(df["bid1"], 6), df["ask1"] / prev(df["ask1"], 6)
        f["bid5_vs24h"], f["ask5_vs24h"] = df["bid5"] / prev(df["bid5"], 24), df["ask5"] / prev(df["ask5"], 24)
        f["depth_oi"] = (df["bid1"] + df["ask1"]) / df["oi"]
        for k in ("top_acc", "top_pos", "glob"):
            f[k + "_d4"], f[k + "_d24"] = df[k] - df[k].shift(4), df[k] - df[k].shift(24)
        f["smart_vs_crowd"] = df["top_pos"] - df["glob"]
        f["taker4"] = df["taker"].rolling(4, min_periods=2).mean()
        f["oi_d1"], f["oi_d4"] = df["oi"] / df["oi"].shift(1) - 1, df["oi"] / df["oi"].shift(4) - 1
        out[sym] = f
    return out


def first_touch(pan, ti, ci, th=0.15, hz=24):
    """+1 if +th is touched first, -1 if -th first, 0 if neither (or both in one bar)."""
    T = pan["c"].shape[0]
    c = pan["c"][ti, ci]
    res = np.zeros(len(ti), np.int8)
    done = np.zeros(len(ti), bool)
    for k in range(1, hz + 1):
        i = np.minimum(ti + k, T - 1)
        ok = ~done & (ti + k < T)
        up, dn = ok & (pan["h"][i, ci] >= c * (1 + th)), ok & (pan["l"][i, ci] <= c * (1 - th))
        res[up & ~dn], res[dn & ~up] = 1, -1
        done |= up | dn
    return res


def study(share=0.20):
    import xgboost as xgb
    ds, pr, pan, dpan, fold, ti, ci, sel, ks, sc = R.setup()
    fund = np.load(os.path.join(lab.LAB, "fund.npy"))
    pick = np.flatnonzero(R.signals(ds, pr, pr["up24"] + pr["dn24"], "hot", share, sel))
    frames = coin_frames()
    syms, t0 = [str(s) for s in ds["syms"]], int(ds["t0"])
    cols = list(next(iter(frames.values())).columns)
    Xb = np.full((len(pick), len(cols)), np.nan, np.float32)
    for j in np.unique(ci[pick]):
        f = frames.get(syms[j])
        if f is None:
            continue
        m = ci[pick] == j
        Xb[m] = f.reindex(t0 + ti[pick][m] * H).to_numpy(np.float32)       # the hour that just closed
    Xb[~np.isfinite(Xb)] = np.nan
    have = ~np.isnan(Xb[:, cols.index("imb1")])
    pick, Xb = pick[have], Xb[have]
    Xa = np.column_stack([pr[k][pick] for k in ("up24", "dn24", "up4", "dn4", "win24")] + [R.col(ds, k)[pick] for k in BASE])
    names_a = ["p_up24", "p_dn24", "p_up4", "p_dn4", "p_win24"] + BASE
    ft = first_touch(pan, ti[pick], ci[pick])
    fo, t = fold[pick], ti[pick]
    print(f"hot rows with book data: {len(pick)} ({have.mean():.0%} of hot rows), {len(set(ci[pick]))} coins; "
          f"+15% first {np.mean(ft == 1):.1%}, -15% first {np.mean(ft == -1):.1%}, neither {np.mean(ft == 0):.1%}")

    print("\n1. One feature at a time: share of resolved rows where +15% came first, by third (low / mid / high)")
    res = ft != 0
    base_up = np.mean(ft[res] == 1)
    spread = []
    for k, name in enumerate(cols):
        v = Xb[res, k]
        ok = ~np.isnan(v)
        q = np.nanquantile(v, [1 / 3, 2 / 3])
        g = [np.mean(ft[res][ok & (v <= q[0])] == 1), np.mean(ft[res][ok & (v > q[0]) & (v <= q[1])] == 1),
             np.mean(ft[res][ok & (v > q[1])] == 1)]
        spread.append((abs(g[2] - g[0]), name, g))
    print(f"   all resolved rows: {base_up:.1%} up first")
    for s, name, g in sorted(spread, reverse=True)[:10]:
        print(f"   {name:16} {g[0]:6.1%} {g[1]:6.1%} {g[2]:6.1%}")

    print("\n2. Direction model, walk-forward. AUC 0.50 = coin flip")
    par = dict(n_estimators=250, max_depth=4, learning_rate=0.04, subsample=0.8, colsample_bytree=0.7,
               min_child_weight=20, reg_lambda=5.0, tree_method="hist", n_jobs=12, verbosity=0, random_state=3)
    p = {"A": np.full(len(pick), np.nan), "B": np.full(len(pick), np.nan)}
    X = {"A": Xa, "B": np.column_stack([Xa, Xb])}
    tested = []
    for k in ks[1:]:
        te = fo == k
        tr = res & (fo > k) & (t < t[te].min() - 72)
        if tr.sum() < 2500 or te.sum() < 100:
            continue
        tested.append(k)
        line = f"   month -{k:2}: train {tr.sum():5} test {te.sum():5} "
        for name in ("A", "B"):
            model = xgb.XGBClassifier(**par).fit(X[name][tr], ft[tr] == 1)
            p[name][te] = model.predict_proba(X[name][te])[:, 1]
            line += f" {name} AUC {R.auc(ft[te & res] == 1, p[name][te & res]):.3f}"
        print(line, flush=True)
    done = ~np.isnan(p["B"]) & res
    for name, lab_ in (("A", "what we had"), ("B", "+ order book and positioning")):
        print(f"   all tested months, {lab_:30} AUC {R.auc(ft[done] == 1, p[name][done]):.3f}")
    if len(tested) < 2:
        print("   not enough months with data yet")
        return p, ft, pick
    imp = model.feature_importances_
    top = np.argsort(-imp)[:8]
    print("   B's most-used features (last month's model): " + ", ".join((names_a + cols)[i] for i in top))

    print("\n3. Trade B's calls at Delta prices (cost {:.2%}, funding on, thresholds from the previous month)".format(R.DELTA_COST))
    weeks = (len(tested) - 1) * 30 / 7
    for name in ("A", "B"):
        longs, shorts = np.zeros(len(pick), bool), np.zeros(len(pick), bool)
        for prev, cur in zip(tested, tested[1:]):
            hi, lo = np.nanquantile(p[name][fo == prev], [0.85, 0.15])
            longs |= (fo == cur) & (p[name] >= hi)
            shorts |= (fo == cur) & (p[name] <= lo)
        print(f"  model {name}:")
        for xname, pol in EXITS.items():
            for side, mk, nm in ((1, longs, "long  top 15% up-odds"), (-1, shorts, "short bottom 15%")):
                rr, fk, pos, _ = R.run(dpan, ti, ci, pick[mk], fold, [tested[0]] + tested[1:], pol, side=side, fund=fund)
                print(f"     {xname:16} {nm:22} {R.stats(rr, weeks)}  months+ {pos}/{len(tested) - 1}")
    return p, ft, pick


if __name__ == "__main__":
    study()
