"""Blast model v2: trained on 180 days of hourly data, validated walk-forward.

    python edge2.py study      # features, train, walk-forward test, compare to the v1 watchlist
    python edge2.py now        # live top-20 per blast type (needs a trained model)

Three blast types (labels):
    short : high within the next 4h  >= +15%
    day   : high within the next 24h >= +30%
    long  : high within the next 72h >= +50%

Model: binned logistic regression (a scorecard). Each feature is cut into quantile bins plus a
'missing' bin, so U-shapes and absent data are handled; trained with AdaGrad SGD in pure Python.
Every feature at hour T uses only data stamped before T. Train and test periods are separated by
a 3-day purge so no label window crosses from train into test.
"""
import bisect
import glob
import json
import math
import os
import random
import statistics as st
import sys
import time
from array import array

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # repo root
HIST = os.path.join(ROOT, "cache", "hist")
MODEL = os.path.join(ROOT, "models", "edge2_model.json")
H = 3600
NAN = float("nan")
LABELS = {"short": (4, 0.15), "day": (24, 0.30), "long": (72, 0.50)}
WIN_LABELS = {"win_short": "+15% before -7% within 4h", "win_day": "+30% before -10% within 24h"}
ALL_LABELS = list(LABELS) + list(WIN_LABELS)
SHORTISH = ("short", "win_short")
RALLY_RISE, RALLY_WIN = 0.30, 24          # what counts as a past 'blast' for history/contagion
COST = 0.0015


# ------------------------------------------------------------------ per-coin arrays

def load_coin(sym):
    with open(os.path.join(HIST, sym + ".json")) as fh:
        x = json.load(fh)
    bars = {int(k): v for k, v in x["bars"].items()}
    if len(bars) < 24 * 14:
        return None
    t0, t1 = min(bars), max(bars)
    n = (t1 - t0) // H + 1
    o, hi, lo, c, qv, buy = (array("d", [0.0]) * n for _ in range(6))
    prev = bars[t0][3]
    for k in range(n):
        b = bars.get(t0 + k * H)
        if b is None:                              # rare gap: flat bar, no volume
            o[k] = hi[k] = lo[k] = c[k] = prev
            continue
        o[k], hi[k], lo[k], c[k], qv[k], buy[k] = b
        prev = b[3]
    fut_x, spot = array("d", [0.0]) * n, array("d", [0.0]) * n
    for name in ("fut_bybit", "fut_bitget"):
        for t, v in x.get(name, {}).items():
            k = (int(t) - t0) // H
            if 0 <= k < n:
                fut_x[k] += v
    for name in ("spot_binance", "spot_bybit", "spot_bitget"):
        for t, v in x.get(name, {}).items():
            k = (int(t) - t0) // H
            if 0 <= k < n:
                spot[k] += v
    oi = {int(t): v for t, v in x.get("oi_bybit", {}).items()}
    has_spot = any(x["names"].get(k) for k in ("binance_spot", "bybit_spot", "bitget_spot"))
    return dict(sym=sym, t0=t0, n=n, o=o, hi=hi, lo=lo, c=c, qv=qv, buy=buy, fut_x=fut_x, spot=spot,
                oi=oi, funding=sorted(x.get("funding", [])), has_spot=has_spot)


def prefix(a):
    p = array("d", [0.0]) * (len(a) + 1)
    s = 0.0
    for i, v in enumerate(a):
        s += v
        p[i + 1] = s
    return p


def sliding(a, w, fn):
    """fn=max or min over a[i-w+1..i] for every i (monotonic deque)."""
    from collections import deque
    out, dq = array("d", [0.0]) * len(a), deque()
    better = (lambda x, y: x >= y) if fn is max else (lambda x, y: x <= y)
    for i, v in enumerate(a):
        while dq and better(v, a[dq[-1]]):
            dq.pop()
        dq.append(i)
        if dq[0] <= i - w:
            dq.popleft()
        out[i] = a[dq[0]]
    return out


def rally_completions(hi, lo, t0, rise=RALLY_RISE, win=RALLY_WIN):
    """Times (hour end) at which a +rise move from a low to a later high within win hours completed.
    One completion per rally: after a hit, wait for a new low before counting another."""
    out, n, i = [], len(hi), 0
    while i < n:
        target = lo[i] * (1 + rise)
        hit = next((j for j in range(i, min(n, i + win)) if hi[j] >= target), None)
        if hit is None:
            i += 1
            continue
        out.append(t0 + (hit + 1) * H)
        i = hit + 1
    return out


# ------------------------------------------------------------------ features

COIN_FEATURES = ["ret1", "ret4", "ret12", "ret24", "ret72", "ret168", "dist7", "dist30", "rng24",
                 "rv_ratio", "log_qv24", "vol_trend", "vol_acc", "buy24", "buy4", "oi4", "oi24", "oi72",
                 "oi_turnover", "fs24", "funding", "funding_min3", "funding_mean7d", "age_days",
                 "n_rally30", "n_rally90", "hrs_since_rally",
                 "vpin24", "vpin4", "absorption", "compression_activity", "jumps24"]
MARKET_FEATURES = ["heat24", "sector24", "sector7d", "btc_ret24", "breadth24", "xrank_ret24"]
FEATURES = COIN_FEATURES + MARKET_FEATURES


def coin_rows(cd, need_labels=True, step=2):
    """Coin-level features every `step` hours (aligned across coins so hours can be ranked).
    Returns (rows, rally completion times)."""
    n, c, hi, lo, qv, buy = cd["n"], cd["c"], cd["hi"], cd["lo"], cd["qv"], cd["buy"]
    t0 = cd["t0"]
    pq, pb, pfx, psp = prefix(qv), prefix(buy), prefix(cd["fut_x"]), prefix(cd["spot"])
    lr = array("d", [0.0]) + array("d", (math.log(c[i] / c[i - 1]) if c[i - 1] > 0 and c[i] > 0 else 0.0
                                         for i in range(1, n)))
    plr, plr2 = prefix(lr), prefix(array("d", (v * v for v in lr)))
    mx7, mx30 = sliding(hi, 168, max), sliding(hi, 720, max)
    mx24, mn24 = sliding(hi, 24, max), sliding(lo, 24, min)
    rallies = rally_completions(hi, lo, t0)
    fund, oi = cd["funding"], cd["oi"]
    out, fi = [], 0
    last = n - (72 if need_labels else 0)
    for i in range(168, last):
        T = t0 + (i + 1) * H
        ci = c[i]
        if ci <= 0 or (T // H) % step:
            continue
        q24 = pq[i + 1] - pq[i - 23]
        q168 = pq[i + 1] - pq[i - 167]
        q4 = pq[i + 1] - pq[i - 3]
        var = lambda w: max((plr2[i + 1] - plr2[i + 1 - w]) / w - ((plr[i + 1] - plr[i + 1 - w]) / w) ** 2, 0.0)
        o_now, o4, o24, o72 = oi.get(T), oi.get(T - 4 * H), oi.get(T - 24 * H), oi.get(T - 72 * H)
        while fi < len(fund) and fund[fi][0] < T:
            fi += 1
        recent = [r[1] for r in fund[max(0, fi - 21):fi]]
        sp24 = psp[i + 1] - psp[i - 23]
        k30 = bisect.bisect_right(rallies, T)
        f = {
            "T": T,
            "ret1": ci / c[i - 1] - 1, "ret4": ci / c[i - 4] - 1, "ret12": ci / c[i - 12] - 1,
            "ret24": ci / c[i - 24] - 1, "ret72": ci / c[i - 72] - 1, "ret168": ci / c[i - 168] - 1,
            "dist7": ci / mx7[i] - 1, "dist30": ci / mx30[i] - 1,
            "rng24": mx24[i] / mn24[i] - 1 if mn24[i] > 0 else NAN,
            "rv_ratio": math.sqrt(var(24) / var(168)) if var(168) > 0 else NAN,
            "log_qv24": math.log10(q24) if q24 > 0 else NAN,
            "vol_trend": q24 / ((q168 - q24) / 6) if q168 > q24 else NAN,
            "vol_acc": q4 / (q24 / 6) if q24 > 0 else NAN,
            "buy24": (pb[i + 1] - pb[i - 23]) / q24 if q24 > 0 else NAN,
            "buy4": (pb[i + 1] - pb[i - 3]) / q4 if q4 > 0 else NAN,
            "oi4": o_now / o4 - 1 if o_now and o4 else NAN,
            "oi24": o_now / o24 - 1 if o_now and o24 else NAN,
            "oi72": o_now / o72 - 1 if o_now and o72 else NAN,
            "oi_turnover": o_now * ci / q24 if o_now and q24 > 0 else NAN,
            "fs24": (q24 + pfx[i + 1] - pfx[i - 23]) / sp24 if sp24 > 0 else (1e4 if not cd["has_spot"] else NAN),
            "funding": recent[-1] if recent else NAN,
            "funding_min3": min(recent[-3:]) if recent else NAN,
            "funding_mean7d": sum(recent) / len(recent) if recent else NAN,
            "age_days": (T - cd["onboard"]) / 86400 if cd.get("onboard") else NAN,   # since Binance listing
            "n_rally30": k30 - bisect.bisect_right(rallies, T - 30 * 86400),
            "n_rally90": k30 - bisect.bisect_right(rallies, T - 90 * 86400),
            "hrs_since_rally": (T - rallies[k30 - 1]) / H if k30 else NAN,
        }
        # order-flow microstructure (Easley/Lopez de Prado/O'Hara VPIN, absorption, compression, jump clustering)
        imb24 = sum(abs(2 * buy[k] - qv[k]) for k in range(i - 23, i + 1))
        imb4 = sum(abs(2 * buy[k] - qv[k]) for k in range(i - 3, i + 1))
        f["vpin24"] = imb24 / q24 if q24 > 0 else NAN
        f["vpin4"] = imb4 / q4 if q4 > 0 else NAN
        f["absorption"] = (f["buy24"] - 0.5) / max(abs(f["ret24"]), 0.01) if f["buy24"] == f["buy24"] else NAN
        f["compression_activity"] = (f["vol_trend"] / max(f["rng24"], 0.01)
                                     if f["vol_trend"] == f["vol_trend"] and f["rng24"] == f["rng24"] else NAN)
        f["jumps24"] = sum(1 for k in range(i - 23, i + 1) if c[k - 1] > 0 and abs(c[k] / c[k - 1] - 1) >= 0.03)
        if need_labels:
            for name, (hz, rise) in LABELS.items():
                f[name] = max(hi[i + 1:i + 1 + hz]) / ci - 1 >= rise
            f["trade"] = _trade(cd, i, 0.30, 0.10, 24)
            f["trade_s"] = _trade(cd, i, 0.15, 0.07, 4)
            # what actually pays: the target is reached BEFORE the stop
            f["win_day"] = f["trade"] >= 0.30 - COST - 1e-9
            f["win_short"] = f["trade_s"] >= 0.15 - COST - 1e-9
        out.append(f)
    return out, rallies


def _trade(cd, i, tp, sl, hz):
    """Long at close of hour i; hourly bars, stop first when both levels are touched in one hour."""
    ci = cd["c"][i]
    for k in range(i + 1, min(cd["n"], i + 1 + hz)):
        if cd["o"][k] <= ci * (1 - sl):
            return cd["o"][k] / ci - 1 - COST
        if cd["lo"][k] <= ci * (1 - sl):
            return -sl - COST
        if cd["hi"][k] >= ci * (1 + tp):
            return tp - COST
    return cd["c"][min(cd["n"] - 1, i + hz)] / ci - 1 - COST


def add_market(rows_by_sym, rallies_by_sym, tags):
    """Cross-coin features at each T: blasts elsewhere, sector blasts, BTC, breadth, rank."""
    all_r = sorted((t, s) for s, ts in rallies_by_sym.items() for t in ts)
    times = [t for t, _ in all_r]
    by_t = {}
    for s, rows in rows_by_sym.items():
        for r in rows:
            by_t.setdefault(r["T"], []).append((s, r))
    btc = {r["T"]: r["ret24"] for r in rows_by_sym.get("BTCUSDT", [])}
    for T, grp in by_t.items():
        a, b = bisect.bisect_left(times, T - 24 * H), bisect.bisect_right(times, T)
        recent24 = all_r[a:b]
        a7 = bisect.bisect_left(times, T - 7 * 86400)
        recent7 = all_r[a7:b]
        rets = sorted(r["ret24"] for _, r in grp)
        up = sum(1 for v in rets if v > 0.05) / len(rets)
        for s, r in grp:
            mine = set(tags.get(s, []))
            r["heat24"] = sum(1 for _, s2 in recent24 if s2 != s)
            r["sector24"] = sum(1 for _, s2 in recent24 if s2 != s and mine & set(tags.get(s2, []))) if mine else NAN
            r["sector7d"] = sum(1 for _, s2 in recent7 if s2 != s and mine & set(tags.get(s2, []))) if mine else NAN
            r["btc_ret24"] = btc.get(T, NAN)
            r["breadth24"] = up
            r["xrank_ret24"] = bisect.bisect_left(rets, r["ret24"]) / max(len(rets) - 1, 1)


def build(syms=None):
    meta = json.load(open(os.path.join(HIST, "_meta.json")))
    syms = syms or sorted(os.path.basename(p)[:-5] for p in glob.glob(os.path.join(HIST, "*.json"))
                          if not os.path.basename(p).startswith("_"))
    rows_by_sym, rallies_by_sym = {}, {}
    for s in syms:
        cd = load_coin(s)
        if cd is None:
            continue
        cd["onboard"] = meta.get("onboard", {}).get(s)
        rows, rallies = coin_rows(cd)
        rows_by_sym[s], rallies_by_sym[s] = rows, rallies
    add_market(rows_by_sym, rallies_by_sym, meta["tags"])
    rows = [dict(r, sym=s) for s, rs in rows_by_sym.items() for r in rs]
    rows.sort(key=lambda r: r["T"])
    return rows, meta


# ------------------------------------------------------------------ model

def fit_bins(rows, feats, q=10):
    bins = {}
    for f in feats:
        vals = sorted(r[f] for r in rows if r[f] == r[f])          # drop NaN
        if not vals:
            bins[f] = []
            continue
        edges = sorted({vals[int(len(vals) * k / q)] for k in range(1, q)})
        bins[f] = edges
    return bins


def encode(r, bins, feats, offsets):
    idx = []
    for f in feats:
        v, e = r[f], bins[f]
        b = len(e) + 1 if v != v else bisect.bisect_right(e, v)    # last slot = missing
        idx.append(offsets[f] + b)
    return idx


def train(rows, label, feats, epochs=4, neg_keep=0.25, l2=1e-5, lr=0.1, seed=7):
    bins = fit_bins(rows, feats)
    offsets, size = {}, 1                                         # slot 0 = bias
    for f in feats:
        offsets[f] = size
        size += len(bins[f]) + 2
    rnd = random.Random(seed)
    data = [(encode(r, bins, feats, offsets), 1.0 if r[label] else 0.0) for r in rows
            if r[label] or rnd.random() < neg_keep]
    w, g2 = [0.0] * size, [1e-8] * size
    for _ in range(epochs):
        rnd.shuffle(data)
        for idx, y in data:
            z = w[0] + sum(w[k] for k in idx)
            p = 1 / (1 + math.exp(-max(min(z, 30), -30)))
            g = p - y
            for k in [0] + idx:
                gk = g + l2 * w[k]
                g2[k] += gk * gk
                w[k] -= lr * gk / math.sqrt(g2[k])
    return {"bins": bins, "offsets": offsets, "w": w, "feats": feats}


def score(m, r):
    return m["w"][0] + sum(m["w"][k] for k in encode(r, m["bins"], m["feats"], m["offsets"]))


def v1_score(rows_t):
    """The v1 watchlist score (percentile sum) for comparison."""
    picks = [("n_rally7", +1), ("rng24", +1), ("ret72", +1), ("oi_turnover", -1), ("fs24", +1), ("ret24", +1)]
    sc = {id(r): 0.0 for r in rows_t}
    for f, s in picks:
        key = (lambda r: 1.0 if r["hrs_since_rally"] == r["hrs_since_rally"] and r["hrs_since_rally"] <= 168 else 0.0) \
            if f == "n_rally7" else (lambda r, f=f: r[f])
        vals = sorted(key(r) for r in rows_t if key(r) == key(r))
        for r in rows_t:
            v = key(r)
            if v != v:
                continue
            p = bisect.bisect_left(vals, v) / max(len(vals) - 1, 1)
            sc[id(r)] += p if s > 0 else 1 - p
    return sc


def auc(pairs):
    """pairs: (score, label). Rank-based AUC."""
    pairs = sorted(pairs, key=lambda p: p[0])
    pos = sum(1 for _, y in pairs if y)
    neg = len(pairs) - pos
    if not pos or not neg:
        return NAN
    rank_sum = sum(k + 1 for k, (_, y) in enumerate(pairs) if y)
    return (rank_sum - pos * (pos + 1) / 2) / (pos * neg)


def evaluate(test, label, scorer, top=20):
    by_t = {}
    for r in test:
        by_t.setdefault(r["T"], []).append(r)
    sel, seen, entries = [], set(), []
    for T in sorted(by_t):
        grp = by_t[T]
        s = scorer(grp)
        grp = sorted(grp, key=lambda r: -s[id(r)])[:top]
        sel += grp
        for r in grp:
            k = (r["sym"], T // 86400)
            if k not in seen:
                seen.add(k)
                entries.append(r)
    prec = sum(r[label] for r in sel) / len(sel)
    hit_days = {(r["sym"], r["T"] // 86400) for r in sel if r[label]}
    all_days = {(r["sym"], r["T"] // 86400) for r in test if r[label]}
    tk = "trade_s" if label in SHORTISH else "trade"
    return dict(prec=prec, cover=len(hit_days), total=len(all_days),
                trade=st.mean(r[tk] for r in entries), n_entries=len(entries))


def study():
    t = time.time()
    rows, meta = build()
    print(f"rows {len(rows)} coins {len({r['sym'] for r in rows})} built in {time.time() - t:.0f}s", flush=True)
    t_first, t_last = rows[0]["T"], rows[-1]["T"]
    days = (t_last - t_first) / 86400
    folds = []
    for test_start_day, test_end_day in ((days - 60, days - 30), (days - 30, days)):
        a = t_first + test_start_day * 86400
        b = t_first + test_end_day * 86400
        folds.append((a - 3 * 86400, a, b))
    for label in ALL_LABELS:
        desc = WIN_LABELS.get(label) or f"{LABELS[label][1]:+.0%} within {LABELS[label][0]}h"
        print(f"\n===== {label}: {desc} =====", flush=True)
        for k, (purge, a, b) in enumerate(folds):
            tr = [r for r in rows if r["T"] < purge]
            te = [r for r in rows if a <= r["T"] < b]
            base = sum(r[label] for r in te) / len(te)
            m = train(tr, label, FEATURES)
            mscore = lambda grp: {id(r): score(m, r) for r in grp}
            ev_m = evaluate(te, label, mscore)
            ev_v1 = evaluate(te, label, v1_score)
            ev_r = evaluate(te, label, lambda grp: {id(r): random.random() for r in grp})
            a_m = auc([(score(m, r), r[label]) for r in te])
            all_entries = st.mean(r["trade_s" if label in SHORTISH else "trade"] for r in te if r["T"] % 86400 == 0)
            print(f" fold {k + 1}: train {len(tr)} rows, test {len(te)} rows, base rate {base:.2%}, model AUC {a_m:.3f}")
            for name, ev in (("MODEL v2", ev_m), ("v1 list", ev_v1), ("random", ev_r)):
                print(f"   {name:9} top20/h precision {ev['prec']:6.2%} ({ev['prec'] / base:4.1f}x)  "
                      f"covers {ev['cover']:3}/{ev['total']:3} blast coin-days  trade avg {ev['trade']:+.2%} "
                      f"(n={ev['n_entries']})   [all coins: {all_entries:+.2%}]")
    # final models on everything with labels, for live use
    final = {label: train(rows, label, FEATURES) for label in ALL_LABELS}
    with open(MODEL, "w") as fh:
        json.dump(final, fh)
    for label in ("day", "win_day"):
        explain(final[label], label)
    return rows, final


def explain(m, name="day", k=12):
    """Biggest bin weights: what the model thinks a pre-blast coin looks like."""
    inv = []
    for f in m["feats"]:
        e, off = m["bins"][f], m["offsets"][f]
        for b in range(len(e) + 2):
            if b == len(e) + 1:
                label = "missing"
            else:
                lo = "-inf" if b == 0 else f"{e[b - 1]:.3g}"
                hi = "+inf" if b == len(e) else f"{e[b]:.3g}"
                label = f"[{lo}, {hi})"
            inv.append((m["w"][off + b], f, label))
    inv.sort()
    print(f"\n{name} model, strongest positive bins (more likely):")
    for w, f, lab in inv[::-1][:k]:
        print(f"   {w:+.2f}  {f:16} {lab}")
    print("strongest negative bins (less likely):")
    for w, f, lab in inv[:k // 2]:
        print(f"   {w:+.2f}  {f:16} {lab}")


def combo(top=20):
    """5m detector alerts (30-day cache) inside vs outside the v2 top-N, using models trained only
    on data before the alert window."""
    import backtest as bt
    import detector as d
    rows, _ = build()
    cache_files = glob.glob(os.path.join(bt.CACHE, "*_1793471100_1796149500.json"))
    window_start = 1793471100 + d.DAY * 300
    purge = window_start - 3 * 86400
    tr = [r for r in rows if r["T"] < purge]
    te = [r for r in rows if r["T"] >= window_start]
    by_t = {}
    for r in te:
        by_t.setdefault(r["T"], []).append(r)
    lists = {}
    for label in ("short", "win_short", "day"):
        m = train(tr, label, FEATURES)
        lists[label] = {T: {r["sym"] for r in sorted(g, key=lambda r: -score(m, r))[:top]} for T, g in by_t.items()}
    lists["v1"] = {T: {r["sym"] for r in sorted(g, key=lambda r, s=v1_score(g): -s[id(r)])[:top]} for T, g in by_t.items()}
    mid = window_start + (1796149500 - window_start) // 2
    res = {}
    for p in cache_files:
        sym = os.path.basename(p).split("_")[0]
        raw = json.load(open(p))
        bars, oi = raw["bars"], {int(k): v for k, v in raw["oi"].items()}
        for i, t, f, o in bt.signals(bars, oi):
            close = bars[i][0] + 300
            T = close // (2 * H) * (2 * H)                # last ranked (even) hour at or before the alert
            if T not in by_t:
                continue
            r = d.trade(bars, i, 0.15, 0.07, 48)
            if r is None:
                continue
            for name, L in lists.items():
                where = "IN" if sym in L.get(T, ()) else "out"
                for tier in (t, "WATCH+EARLY" if t != "CONFIRMED" else None):
                    if tier:
                        res.setdefault((name, where, tier, "H1" if close < mid else "H2"), []).append(r - COST)
    print(f"\n5m alerts (+15%/-7%/4h) inside vs outside each top-{top} list, two halves of the 30 days:")
    for name in lists:
        for where in ("IN", "out"):
            for tier in ("WATCH+EARLY", "CONFIRMED"):
                cells = []
                for h in ("H1", "H2"):
                    xs = res.get((name, where, tier, h), [])
                    cells.append(f"{h} n={len(xs):4} avg {st.mean(xs):+.2%} win {100 * sum(x > 0 for x in xs) / len(xs):3.0f}%"
                                 if xs else f"{h} n=0")
                print(f"  {name:9} {where:3} {tier:11} " + "   ".join(cells))


LAST_ROWS = {}


def live_rank(top=20, workers=12):
    """Update the hourly cache for every coin, then rank coins at the last closed hour with the
    same feature code the model was trained on. Returns {label: [(rank, sym, prob, row)]}."""
    from concurrent.futures import ThreadPoolExecutor
    import feeds
    import hist
    import venues
    models = json.load(open(MODEL))
    if feeds.SHARED_EGRESS:
        workers = min(workers, 3)          # shared cloud IPs: a 12-thread burst trips Binance bans
    uni = feeds.universe()
    syms = sorted({b for _, b, _ in uni if b})
    venues.listings()
    with ThreadPoolExecutor(workers) as pool:
        t_up = time.time()
        for k, fut in enumerate([pool.submit(hist.update_one, s) for s in syms], 1):
            try:
                fut.result()
            except feeds.Banned:
                raise
            except Exception:
                pass                                   # stale coin: it simply won't rank this hour
            if feeds.SHARED_EGRESS and k % 40 == 0:
                print(f"watchlist update {k}/{len(syms)} in {time.time() - t_up:.0f}s, http {feeds.STATS}",
                      file=sys.stderr, flush=True)
    meta = json.load(open(os.path.join(HIST, "_meta.json")))
    T = int(time.time()) // H * H
    rows_by_sym, rallies_by_sym = {}, {}
    for s in syms:
        if not os.path.exists(os.path.join(HIST, s + ".json")):
            continue
        cd = load_coin(s)
        if cd is None:
            continue
        cd["onboard"] = meta.get("onboard", {}).get(s)
        rows, rallies = coin_rows(cd, need_labels=False, step=1)
        rallies_by_sym[s] = rallies
        if rows and rows[-1]["T"] == T:
            rows_by_sym[s] = [rows[-1]]
            LAST_ROWS[s] = rows[-13:]              # last 12h of feature rows, for chop.py now
    add_market(rows_by_sym, rallies_by_sym, meta["tags"])
    now = [dict(rs[0], sym=s) for s, rs in rows_by_sym.items()]
    out = {}
    for label, m in models.items():
        sc = sorted(((score(m, r), r) for r in now), key=lambda p: -p[0])[:top]
        # training kept 25% of negatives, so true odds = model odds * 0.25
        out[label] = [(k + 1, r["sym"], 1 / (1 + math.exp(-(z + math.log(0.25)))), r)
                      for k, (z, r) in enumerate(sc)]
    return out, T, len(now)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "study"
    if cmd == "study":
        study()
    elif cmd == "combo":
        combo()
    elif cmd == "now":
        out, T, n = live_rank()
        print(f"ranked {n} coins at {time.strftime('%Y-%m-%d %H:%M', time.localtime(T))}")
        for label, lst in out.items():
            desc = WIN_LABELS.get(label) or "+{1:.0%} within {0}h".format(*LABELS[label])
            print(f"\n{label.upper()} ({desc}): rank, coin, probability, 24h, 7d, blasts in 30d, fut/spot")
            for k, s, p, r in lst:
                fs = "no spot" if r["fs24"] >= 1e4 else ("-" if r["fs24"] != r["fs24"] else f"{r['fs24']:.0f}x")
                print(f"  {k:2} {s:16} {p:5.1%} {r['ret24']:+7.1%} {r['ret168']:+7.1%} {r['n_rally30']:3} {fs:>8}")
