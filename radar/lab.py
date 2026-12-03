"""v3 research lab: 2 years of hourly data on every Binance perp, boosted trees, pump AND dump
odds, month-by-month walk-forward. Needs numpy, pandas, xgboost (see requirements-ml.txt).

    python radar/hist.py 730 --all      # with HIST_DIR=cache/hist2: the training history
    python radar/lab.py build           # panel + features + labels -> cache/lab/
    python radar/lab.py walk            # walk-forward predictions -> cache/lab/preds.npz
    python radar/lab.py report          # out-of-sample tables (model vs checklist, chop, exits)
    python radar/lab.py fit             # final models -> models/v3.json (pure-JSON trees)

Rows are coin-hours. A row at hour i uses only bars that closed at or before i. Labels look forward.
"""
import json
import os
import sys
import time

import numpy as np
import pandas as pd

H = 3600
IST = 19800
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HIST2 = os.environ.get("HIST_DIR") or os.path.join(ROOT, "cache", "hist2")
LAB = os.path.join(ROOT, "cache", "lab")
MODEL = os.path.join(ROOT, "models", "v3.json")
COST = 0.0015
STEP = 2                                    # training rows every 2 hours
LABELS = ["up4", "dn4", "up24", "dn24", "win24"]
# up4/dn4: +15% / -15% within 4h. up24: +30% within 24h. dn24: -20% within 24h.
# win24: +30% is reached before -10% within 24h (what a long with a stop actually needs).


# ------------------------------------------------------------------ panel

def load_panel(hist_dir=HIST2, min_hours=24 * 21):
    """Every coin on one hourly grid. Returns dict of [T, N] arrays + syms, t0 (epoch of row 0's bar open)."""
    meta = json.load(open(os.path.join(hist_dir, "_meta.json")))
    syms = sorted(f[:-5] for f in os.listdir(hist_dir) if f.endswith(".json") and not f.startswith("_"))
    t0 = int(meta["start"]) // H * H                      # one coin in memory at a time: fixed grid
    T, N = (int(time.time()) // H * H - t0) // H + 1, len(syms)
    P = {k: np.full((T, N), np.nan) for k in ("o", "h", "l", "c", "qv", "buy", "oi", "fund")}
    P["fx"], P["sp"] = np.zeros((T, N), np.float32), np.zeros((T, N), np.float32)
    has_spot, onboard = np.zeros(N, bool), np.full(N, np.nan)
    for j, s in enumerate(syms):
        with open(os.path.join(hist_dir, s + ".json")) as fh:
            x = json.load(fh)
        if len(x["bars"]) < min_hours:
            continue
        ts = np.fromiter((int(k) for k in x["bars"]), np.int64)
        v = np.array(list(x["bars"].values()), float)
        i = (ts - t0) // H
        ok = (i >= 0) & (i < T)
        for col, k in enumerate(("o", "h", "l", "c", "qv", "buy")):
            P[k][i[ok], j] = v[ok, col]
        # Bitget volumes are left out on purpose: the 2-year training history does not have them
        for name, dst in (("fut_bybit", "fx"), ("spot_binance", "sp"), ("spot_bybit", "sp")):
            d = x.get(name) or {}
            if d:
                ii = (np.fromiter((int(k) for k in d), np.int64) - t0) // H
                ok = (ii >= 0) & (ii < T)
                np.add.at(P[dst][:, j], ii[ok], np.fromiter(d.values(), float)[ok])
        d = x.get("oi_bybit") or {}
        if d:                                              # stamped at the hour: known at the close of the bar before
            ii = (np.fromiter((int(k) for k in d), np.int64) - t0) // H - 1
            ok = (ii >= 0) & (ii < T)
            P["oi"][ii[ok], j] = np.fromiter(d.values(), float)[ok]
        for t, r in x.get("funding", []):
            ii = (int(t) - t0) // H - 1
            if 0 <= ii < T:
                P["fund"][ii, j] = r
        has_spot[j] = any(x["names"].get(k) for k in ("binance_spot", "bybit_spot"))
        onboard[j] = meta.get("onboard", {}).get(s) or np.nan
    dset = set(meta.get("delta") or meta.get("tags", {}))
    delta = np.array([s in dset for s in syms])
    keep = ~np.isnan(P["c"]).all(axis=0)                  # drop coins with too little history
    last = np.flatnonzero(~np.isnan(P["c"]).all(axis=1)).max() + 1
    P = {k: v[:last][:, keep] for k, v in P.items()}
    return dict(P=P, syms=[s for s, k in zip(syms, keep) if k], t0=t0, has_spot=has_spot[keep],
                onboard=onboard[keep], delta=delta[keep])


def delta_panel(pan, ddir=None):
    """Delta Exchange's own hourly candles on the same grid: do/dh/dl/dc (last traded price; an hour
    with no trade repeats the previous close) and dv (USD volume). NaN where Delta did not list it."""
    ddir = ddir or os.path.join(ROOT, "cache", "delta_hist")
    T, N = pan["P"]["c"].shape
    D = {k: np.full((T, N), np.nan) for k in ("do", "dh", "dl", "dc", "dv")}
    for j, s in enumerate(pan["syms"]):
        f = os.path.join(ddir, s + ".json")
        if not os.path.exists(f):
            continue
        bars = json.load(open(f))["bars"]
        if not bars:
            continue
        ts = np.fromiter((int(k) for k in bars), np.int64)
        v = np.array(list(bars.values()), float)
        i = (ts - pan["t0"]) // H
        ok = (i >= 0) & (i < T)
        for col, k in enumerate(("do", "dh", "dl", "dc", "dv")):
            D[k][i[ok], j] = v[ok, col]
        a, b = i[ok].min(), i[ok].max() + 1
        c = pd.Series(D["dc"][a:b, j]).ffill().to_numpy()
        gap = np.isnan(D["do"][a:b, j])
        for k in ("do", "dh", "dl", "dc"):
            D[k][a:b, j] = np.where(gap, c, D[k][a:b, j])
        D["dv"][a:b, j] = np.where(gap, 0.0, D["dv"][a:b, j])
    return D


# ------------------------------------------------------------------ features

def features(pan):
    """Yield (name, [T, N] float array). Same code for training and live."""
    P, t0 = pan["P"], pan["t0"]
    c, h, l, o, qv, buy = (pd.DataFrame(P[k]) for k in ("c", "h", "l", "o", "qv", "buy"))
    T, N = c.shape
    roll = lambda df, w, mp=None: df.rolling(w, min_periods=mp or w)
    lr = np.log(c).diff()
    R = lambda w: c / c.shift(w) - 1
    ret = {w: R(w) for w in (1, 4, 12, 24, 72, 168)}
    for w, r in ret.items():
        yield f"ret{w}", r
    mx24, mn24 = roll(h, 24).max(), roll(l, 24).min()
    mx7, mn7 = roll(h, 168).max(), roll(l, 168).min()
    mx30 = roll(h, 720, 168).max()
    yield "dist7", c / mx7 - 1
    yield "dist30", c / mx30 - 1
    yield "pos7", (c - mn7) / (mx7 - mn7)
    rng24 = mx24 / mn24 - 1
    rng168 = mx7 / mn7 - 1
    yield "rng24", rng24
    yield "rng4", roll(h, 4).max() / roll(l, 4).min() - 1
    yield "squeeze", rng24 / rng168
    v24, v168 = roll(lr, 24).std(), roll(lr, 168).std()
    yield "vol168", v168
    yield "rv_ratio", v24 / v168
    yield "z4", ret[4] / (v168 * 2)
    yield "z24", ret[24] / (v168 * 24 ** 0.5)
    q4, q24, q168 = roll(qv, 4).sum(), roll(qv, 24).sum(), roll(qv, 168).sum()
    yield "log_qv24", np.log10(q24.where(q24 > 0))
    vol_trend = q24 / ((q168 - q24) / 6).where(q168 > q24)
    yield "vol_trend", vol_trend
    yield "vol_acc", q4 / (q24 / 6).where(q24 > 0)
    yield "vol_z1", qv / (q168 / 168).where(q168 > 0)
    b24 = roll(buy, 24).sum() / q24.where(q24 > 0)
    yield "buy24", b24
    yield "buy4", roll(buy, 4).sum() / q4.where(q4 > 0)
    imb = (2 * buy - qv).abs()
    yield "vpin24", roll(imb, 24).sum() / q24.where(q24 > 0)
    yield "vpin4", roll(imb, 4).sum() / q4.where(q4 > 0)
    yield "absorption", (b24 - 0.5) / ret[24].abs().clip(lower=0.01)
    yield "compression_activity", vol_trend / rng24.clip(lower=0.01)
    up_bar = (c > o).astype(float)
    yield "upvol24", roll(qv * up_bar, 24).sum() / q24.where(q24 > 0)
    big = ret[1].abs() >= 0.03
    yield "jumps24", roll(big.astype(float), 24).sum()
    yield "upjumps24", roll((ret[1] >= 0.03).astype(float), 24).sum()
    yield "dnjumps24", roll((ret[1] <= -0.03).astype(float), 24).sum()
    span = (h - l).where(h > l)
    yield "upwick24", roll((h - np.maximum(o, c)) / span, 24, 12).mean()
    yield "dnwick24", roll((np.minimum(o, c) - l) / span, 24, 12).mean()
    for w in (24, 72, 168):
        yield f"eff{w}", roll(lr, w).sum().abs() / roll(lr.abs(), w).sum()
    yield "dd14", c / roll(h, 336, 168).max() - 1
    yield "bigup7d", roll((ret[4] >= 0.08).astype(float), 168).sum()
    yield "bigdn7d", roll((ret[4] <= -0.08).astype(float), 168).sum()
    # open interest and funding
    oi = pd.DataFrame(P["oi"]).ffill(limit=2)
    for w in (4, 24, 72):
        yield f"oi{w}", oi / oi.shift(w) - 1
    yield "oi_turnover", oi * c / q24.where(q24 > 0)
    yield "oi_px_div", (oi / oi.shift(24) - 1) - ret[24]
    fund = pd.DataFrame(P["fund"]).ffill(limit=12)
    yield "funding", fund
    yield "funding_min3", roll(fund, 24, 1).min()
    yield "funding_mean7d", roll(fund, 168, 24).mean()
    fx24 = roll(pd.DataFrame(P["fx"].astype(float)), 24).sum()
    sp24 = roll(pd.DataFrame(P["sp"].astype(float)), 24).sum()
    fs = (q24 + fx24) / sp24.where(sp24 > 0)
    fs.loc[:, ~pan["has_spot"]] = 1e4
    yield "fs24", fs
    tclose = t0 + (np.arange(T) + 1) * H
    age = (tclose[:, None] - pan["onboard"][None, :]) / 86400
    yield "age_days", pd.DataFrame(np.where(c.notna(), age, np.nan))
    # blast / dump history
    rflag = (h / mn24 >= 1.30).astype(float)
    dflag = (l / mx24 <= 0.77).astype(float)
    row = pd.DataFrame(np.broadcast_to(np.arange(T, dtype=float)[:, None], (T, N)).copy())
    for name, flag in (("rally", rflag), ("dump", dflag)):
        start = ((flag > 0) & (roll(flag.shift(1), 12, 1).max().fillna(0) == 0)).astype(float)
        yield f"n_{name}30", roll(start, 720, 168).sum()
        if name == "rally":
            yield "n_rally90", roll(start, 2160, 168).sum()
        yield f"hrs_since_{name}", row - row.where(flag > 0).ffill()
    # market: cross-section at each hour (shares and percentiles, so the coin count does not matter)
    live = c.notna()
    bro = lambda s: pd.DataFrame(np.where(live, np.asarray(s, float)[:, None], np.nan))
    yield "heat24", bro((roll(rflag, 24, 1).max().where(live)).mean(axis=1))
    yield "breadth24", bro((ret[24] > 0.05).where(ret[24].notna()).mean(axis=1))
    yield "mkt_ret24", bro(ret[24].median(axis=1))
    yield "mkt_ret4", bro(ret[4].median(axis=1))
    yield "rel_ret24", ret[24].sub(ret[24].median(axis=1), axis=0)
    yield "xrank_ret24", ret[24].rank(axis=1, pct=True)
    yield "xrank_vol_trend", vol_trend.rank(axis=1, pct=True)
    yield "xrank_rng24", rng24.rank(axis=1, pct=True)
    if "BTCUSDT" in pan["syms"]:
        b = pan["syms"].index("BTCUSDT")
        yield "btc_ret24", bro(ret[24][b])
        yield "btc_ret4", bro(ret[4][b])
        yield "btc_vol24", bro(v24[b])
    hr = ((tclose + IST) // H) % 24                      # IST hour of the bar about to trade
    yield "hour_sin", bro(np.sin(2 * np.pi * hr / 24))
    yield "hour_cos", bro(np.cos(2 * np.pi * hr / 24))
    yield "dow", bro(((tclose + IST) // 86400 + 3) % 7)


def fwd_max(a, w):
    """max of a[i+1 .. i+w] for each row i (NaN-aware; NaN when the window runs off the end)."""
    r = pd.DataFrame(a[::-1]).rolling(w, min_periods=w).max().to_numpy()[::-1]
    out = np.full(a.shape, np.nan)
    out[:-1] = r[1:]
    return out


def tb(o, h, l, c, tp, sl, hz):
    """Long at the close of row i: +tp target, -sl stop (stop first; a gap fills at the open), close after hz."""
    ret, done = np.full(c.shape, np.nan), np.isnan(c)
    for k in range(1, hz + 1):
        ok, hk, lk = (np.vstack([a[k:], np.full((k, a.shape[1]), np.nan)]) for a in (o, h, l))
        live = ~done & ~np.isnan(ok)
        gap = live & (ok <= c * (1 - sl))
        ret[gap] = (ok / c - 1)[gap]
        s = live & ~gap & (lk <= c * (1 - sl))
        ret[s] = -sl
        w = live & ~gap & ~s & (hk >= c * (1 + tp))
        ret[w] = tp
        done |= gap | s | w
    ck = np.vstack([c[hz:], np.full((hz, c.shape[1]), np.nan)])
    rest = ~done & ~np.isnan(ck)
    ret[rest] = (ck / c - 1)[rest]
    return ret - COST


def labels(pan):
    P = pan["P"]
    o, h, l, c = P["o"], P["h"], P["l"], P["c"]
    out = {}
    for hz, name in ((4, "4"), (24, "24"), (48, "48")):
        out[f"mfe{name}"] = fwd_max(h, hz) / c - 1
        out[f"mae{name}"] = -fwd_max(-l, hz) / c - 1
    out["up4"] = out["mfe4"] >= 0.15
    out["dn4"] = out["mae4"] <= -0.15
    out["up24"] = out["mfe24"] >= 0.30
    out["dn24"] = out["mae24"] <= -0.20
    out["tb24"] = tb(o, h, l, c, 0.30, 0.10, 24)
    out["win24"] = out["tb24"] >= 0.30 - COST - 1e-9
    return out


def build(hist_dir=HIST2):
    os.makedirs(LAB, exist_ok=True)
    t = time.time()
    pan = load_panel(hist_dir)
    P = pan["P"]
    T, N = P["c"].shape
    print(f"panel {T} hours x {N} coins ({pan['delta'].sum()} on Delta), loaded in {time.time() - t:.0f}s", flush=True)
    seen = np.cumsum(~np.isnan(P["c"]), axis=0)
    lab = labels(pan)
    mask = (~np.isnan(P["c"])) & (seen > 168) & ~np.isnan(lab["mfe48"]) & ((np.arange(T) % STEP == 0)[:, None])
    rows = np.flatnonzero(mask.ravel())
    names, cols = [], []
    for name, arr in features(pan):
        names.append(name)
        cols.append(np.asarray(arr, np.float32).ravel()[rows])
    X = np.stack(cols, axis=1)
    X[~np.isfinite(X)] = np.nan
    ds = dict(X=X, feats=np.array(names), ti=(rows // N).astype(np.int32), ci=(rows % N).astype(np.int16),
              syms=np.array(pan["syms"]), t0=pan["t0"], delta=pan["delta"])
    for k, v in lab.items():
        ds[k] = v.ravel()[rows].astype(np.float32 if v.dtype != bool else bool)
    D = delta_panel(pan)
    dv24 = pd.DataFrame(D["dv"]).rolling(24, min_periods=24).sum().to_numpy()
    ds["dv24"] = dv24.ravel()[rows].astype(np.float32)          # Delta's own 24h USD volume: a filter, not a feature
    np.savez(os.path.join(LAB, "ds.npz"), **ds)
    np.savez(os.path.join(LAB, "panel.npz"), o=P["o"], h=P["h"], l=P["l"], c=P["c"], t0=pan["t0"],
             syms=np.array(pan["syms"]), delta=pan["delta"], **D)
    np.save(os.path.join(LAB, "fund.npy"), np.nancumsum(P["fund"], axis=0).astype(np.float32))   # cumulative funding
    print(f"Delta candles: {int((~np.isnan(D['dc'])).any(axis=0).sum())} coins; median Delta 24h volume "
          f"${np.nanmedian(dv24[-1]):,.0f}", flush=True)
    print(f"{len(rows)} rows x {len(names)} features in {time.time() - t:.0f}s; base rates: "
          + ", ".join(f"{k} {ds[k].mean():.2%}" for k in LABELS), flush=True)


# ------------------------------------------------------------------ model

PARAMS = dict(n_estimators=200, max_depth=6, learning_rate=0.08, subsample=0.8, colsample_bytree=0.6,
              min_child_weight=30, reg_lambda=5.0, tree_method="hist", max_bin=64, n_jobs=12, verbosity=0)
NEG_KEEP = 0.1


def fit_one(X, y, seed=7, mask=None):
    import xgboost as xgb
    rng = np.random.default_rng(seed)
    keep = y | (rng.random(len(y)) < NEG_KEEP)
    if mask is not None:
        keep &= mask
    idx = np.flatnonzero(keep)                       # one copy of the kept rows only
    m = xgb.XGBClassifier(**PARAMS, random_state=seed)
    m.fit(X[idx], y[idx])
    return m


def odds_fix(p):
    """Undo the negative down-sampling so probabilities are real odds."""
    return p * NEG_KEEP / (p * NEG_KEEP + (1 - p))


def load_ds():
    z = np.load(os.path.join(LAB, "ds.npz"), allow_pickle=False)
    return {k: z[k] for k in z.files}


def folds(ds, months=12, size_days=30, embargo_h=72):
    """(train_mask, test_mask) pairs: test = each 30-day block of the last `months`; train = everything
    that ended at least `embargo_h` before the block (labels look up to 48h ahead)."""
    ti = ds["ti"]
    end = int(ti.max()) + 1
    for k in range(months, 0, -1):
        a, b = end - k * size_days * 24, end - (k - 1) * size_days * 24
        tr = ti < a - embargo_h
        if tr.sum() < 200_000:
            continue
        yield k, tr, (ti >= a) & (ti < b)


def walk():
    ds = load_ds()
    X = ds["X"]
    preds = {k: np.full(len(X), np.nan, np.float32) for k in LABELS}
    fold = np.zeros(len(X), np.int8)
    for k, tr, te in folds(ds):
        t = time.time()
        fold[te] = k
        for name in LABELS:
            m = fit_one(X, ds[name].astype(bool), mask=tr)
            preds[name][te] = odds_fix(m.predict_proba(X[te])[:, 1])
        np.savez(os.path.join(LAB, "preds.npz"), fold=fold, **preds)
        print(f"fold -{k:2}: train {tr.sum():8} test {te.sum():7}  {time.time() - t:.0f}s", flush=True)
    np.savez(os.path.join(LAB, "preds.npz"), fold=fold, **preds)


# ------------------------------------------------------------------ pure-JSON trees (no xgboost at run time)

def export(models, feats, extra):
    out = dict(feats=list(feats), neg_keep=NEG_KEEP, models={}, **extra)
    for name, m in models.items():
        bst = m.get_booster()
        cfg = json.loads(bst.save_config())
        base = float(cfg["learner"]["learner_model_param"]["base_score"].strip("[]").split(",")[0])
        out["models"][name] = dict(base=base, trees=[json.loads(t) for t in bst.get_dump(dump_format="json")])
    with open(MODEL, "w") as fh:
        json.dump(out, fh)


def _flat(tree, fidx):
    """One xgboost JSON tree -> arrays (feature, threshold, yes, no, missing, leaf value)."""
    nodes = {}

    def rec(n):
        nodes[n["nodeid"]] = n
        for ch in n.get("children", []):
            rec(ch)
    rec(tree)
    k = max(nodes) + 1
    f, th = np.full(k, -1, np.int32), np.zeros(k, np.float32)
    yes, no, miss = (np.zeros(k, np.int32) for _ in range(3))
    leaf = np.zeros(k, np.float32)
    for i, n in nodes.items():
        if "leaf" in n:
            leaf[i] = n["leaf"]
        else:
            f[i], th[i] = fidx[n["split"]], n["split_condition"]
            yes[i], no[i], miss[i] = n["yes"], n["no"], n["missing"]
    return f, th, yes, no, miss, leaf


class Trees:
    """Scores rows with trees stored as JSON. Matches xgboost to float precision."""

    def __init__(self, spec, feats):
        fidx = {f: i for i, f in enumerate(feats)}
        fidx.update({f"f{i}": i for i in range(len(feats))})
        self.base = spec["base"]
        self.trees = [_flat(t, fidx) for t in spec["trees"]]

    def predict(self, X):
        X = np.asarray(X, np.float32)
        z = np.full(len(X), np.log(self.base / (1 - self.base)), np.float64)
        ar = np.arange(len(X))
        for f, th, yes, no, miss, leaf in self.trees:
            node = np.zeros(len(X), np.int32)
            for _ in range(64):
                fi = f[node]
                act = fi >= 0
                if not act.any():
                    break
                v = X[ar, np.where(act, fi, 0)]
                nxt = np.where(np.isnan(v), miss[node], np.where(v < th[node], yes[node], no[node]))
                node = np.where(act, nxt, node)
            z += leaf[node]
        return 1 / (1 + np.exp(-z))


def load_model(path=MODEL):
    spec = json.load(open(path))
    spec["scorers"] = {k: Trees(v, spec["feats"]) for k, v in spec["models"].items()}
    return spec


def score(spec, X):
    """{label: real odds} for rows X (columns in spec['feats'] order)."""
    return {k: odds_fix(t.predict(X)) for k, t in spec["scorers"].items()}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "report"
    if cmd == "build":
        build(sys.argv[2] if len(sys.argv) > 2 else HIST2)
    elif cmd == "walk":
        walk()
    else:
        import lab_report
        getattr(lab_report, cmd)(*sys.argv[2:])
