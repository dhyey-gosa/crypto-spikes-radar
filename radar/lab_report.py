"""Out-of-sample analysis of the v3 walk-forward predictions (see lab.py)."""
import json
import os
import time

import numpy as np

import lab

H = 3600
WEEK = 168
CHECK = [("rng24", 0.1665, np.inf), ("oi_turnover", -np.inf, 0.1426), ("vpin24", -np.inf, 0.06763),
         ("absorption", -0.09674, 0.05124), ("vpin4", -np.inf, 0.05034), ("jumps24", 2, np.inf)]
# exit policies: sl = initial stop, tp = fixed target, trail = give-back from the peak once the trade
# is up by `arm`, be = move the stop to entry once up by this much, hz = max hours held
POLICIES = {
    "tp30/sl10 24h": dict(sl=.10, tp=.30, hz=24),
    "tp15/sl7 4h": dict(sl=.07, tp=.15, hz=4),
    "sl8 trail15 48h": dict(sl=.08, trail=.15, arm=.0, hz=48),
    "sl8 trail20 arm10 72h": dict(sl=.08, trail=.20, arm=.10, hz=72),
    "sl6 be8 trail20 72h": dict(sl=.06, be=.08, trail=.20, arm=.10, hz=72),
    "sl10 trail25 arm15 96h": dict(sl=.10, trail=.25, arm=.15, hz=96),
    "sl5 trail12 arm6 48h": dict(sl=.05, trail=.12, arm=.06, hz=48),
}


CHOSEN = dict(score="edge", exit="sl8 trail20 arm10 72h")     # set from the walk-forward study


def load():
    ds = lab.load_ds()
    pr = dict(np.load(os.path.join(lab.LAB, "preds.npz")))
    pan = dict(np.load(os.path.join(lab.LAB, "panel.npz")))
    ds["f"] = {n: i for i, n in enumerate(ds["feats"])}
    return ds, pr, pan


def col(ds, name):
    return ds["X"][:, ds["f"][name]]


def auc(y, s):
    o = np.argsort(s, kind="stable")
    r = np.empty(len(s))
    r[o] = np.arange(1, len(s) + 1)
    n1 = y.sum()
    n0 = len(y) - n1
    return (r[y].sum() - n1 * (n1 + 1) / 2) / (n1 * n0) if n1 and n0 else np.nan


def simulate(pan, ti, ci, sl, hz, tp=None, trail=None, arm=0.0, be=None, cost=lab.COST, side=1,
             stop_slip=0.0, fund=None):
    """Enter at the NEXT bar's open; side=1 long, -1 short. Returns (net return, hours held).
    The stop is checked before the bar can move it; a gap through the stop fills at the open.
    stop_slip: extra adverse fill on every stop-out. fund: cumulative funding panel (longs pay it)."""
    T = pan["c"].shape[0]
    n = len(ti)
    entry = pan["o"][np.minimum(ti + 1, T - 1), ci]
    ret, held = np.full(n, np.nan), np.zeros(n, np.int32)
    best, stop, done = entry.copy(), entry * (1 - side * sl), np.isnan(entry) | (ti + 1 >= T)
    last = entry.copy()
    gain = lambda px: side * (px / entry - 1)                  # return of the position at price px
    for k in range(1, hz + 1):
        i = ti + k
        ok = ~done & (i < T)
        ii = np.minimum(i, T - 1)
        o, h, l, c = (pan[x][ii, ci] for x in ("o", "h", "l", "c"))
        ok &= ~np.isnan(c)
        adverse, favour = (l, h) if side == 1 else (h, l)      # bar extreme against / for the position
        gap = ok & (side * (o - stop) <= 0)
        ret[gap] = (gain(o) - stop_slip)[gap]
        s = ok & ~gap & (side * (adverse - stop) <= 0)
        ret[s] = (gain(stop) - stop_slip)[s]
        hit = gap | s
        if tp:
            w = ok & ~hit & (side * (favour - entry * (1 + side * tp)) >= 0)
            ret[w] = tp
            hit |= w
        held[hit] = k
        done |= hit
        live = ok & ~hit
        last = np.where(live, c, last)
        held[live] = k
        best = np.where(live, np.maximum(best, favour) if side == 1 else np.minimum(best, favour), best)
        run_up = gain(best)
        if be:
            stop = np.where(live & (run_up >= be), entry + side * np.maximum(side * (stop - entry), 0), stop)
        if trail:
            lvl = best * (1 - side * trail)
            stop = np.where(live & (run_up >= arm), np.maximum(stop, lvl) if side == 1 else np.minimum(stop, lvl), stop)
    rest = np.isnan(ret) & ~np.isnan(entry) & (held > 0)
    ret[rest] = gain(last)[rest]
    if fund is not None:                                       # funding paid over the bars held
        ret -= side * (fund[np.minimum(ti + held, T - 1), ci] - fund[np.minimum(ti, T - 1), ci])
    return ret - cost, held


def take(ti, ci, held, max_open=6):
    """Walk signals in time order: one position per coin, at most max_open at once."""
    order = np.argsort(ti, kind="stable")
    busy, open_until, keep = {}, [], np.zeros(len(ti), bool)
    for j in order:
        t = ti[j]
        open_until = [u for u in open_until if u > t]
        if busy.get(ci[j], -1) > t or len(open_until) >= max_open or held[j] == 0:
            continue
        keep[j] = True
        busy[ci[j]] = t + 1 + held[j]
        open_until.append(t + 1 + held[j])
    return keep


def stats(r, weeks):
    if len(r) == 0:
        return "none"
    w, lo = r[r > 0], r[r <= 0]
    eq = np.cumsum(r)
    dd = (np.maximum.accumulate(eq) - eq).max()
    return (f"n={len(r):4} {len(r) / weeks:4.1f}/wk  win {len(w) / len(r):4.0%}  avgW {w.mean() if len(w) else 0:+6.1%}  "
            f"avgL {lo.mean() if len(lo) else 0:+6.1%}  per trade {r.mean():+5.2%}  sum {r.sum():+6.0%}  maxDD {dd:5.0%}")


def signals(ds, pr, score, name, rate, sel):
    """Rows where `score` is above the threshold that would have fired `rate` of coin-hours in the
    PREVIOUS fold (no peeking at the fold being traded). `sel` restricts to tradable rows."""
    fold = pr["fold"]
    ks = sorted(set(fold[fold > 0]), reverse=True)
    pick = np.zeros(len(score), bool)
    for prev, cur in zip(ks, ks[1:]):
        th = np.nanquantile(score[(fold == prev) & sel], 1 - rate)
        pick |= (fold == cur) & sel & (score >= th)
    return pick


DELTA_COST = 2 * 0.0005 * 1.18 + 0.002      # Delta taker fee both ways + 18% GST, plus 0.2% slippage
MIN_DV24 = 150_000                          # Delta's own 24h USD volume needed to take a signal


def setup():
    ds, pr, pan = load()
    fold, ti, ci = pr["fold"], ds["ti"].astype(np.int64), ds["ci"].astype(np.int64)
    dpan = dict(o=pan["do"], h=pan["dh"], l=pan["dl"], c=pan["dc"])
    sel = ds["delta"][ci] & (ds["dv24"] >= MIN_DV24)            # listed on Delta and liquid there, at that hour
    ks = sorted(set(fold[fold > 0]), reverse=True)
    sc = {"edge": pr["up24"] * 0.30 - pr["dn24"] * 0.20, "win24": pr["win24"], "up24": pr["up24"],
          "up4": pr["up4"], "up4-dn4": pr["up4"] - pr["dn4"],
          "up24 if dn24 low": np.where(pr["dn24"] < pr["up24"] * 0.5, pr["up24"], 0.0)}
    return ds, pr, pan, dpan, fold, ti, ci, sel, ks, sc


def run(dpan, ti, ci, idx, fold, ks, pol, cost=DELTA_COST, **kw):
    r, held = simulate(dpan, ti[idx], ci[idx], cost=cost, **pol, **kw)
    keep = take(ti[idx], ci[idx], held) & ~np.isnan(r)
    order = np.argsort(ti[idx][keep], kind="stable")
    rr, fk = r[keep][order], fold[idx][keep][order]
    pos = sum(1 for k in ks[1:] if rr[fk == k].sum() > 0)
    return rr, fk, pos, idx[keep][order]


def equity(rr, sl, risk=0.01):
    """Account growth when every trade risks `risk` of the account at its stop (compounded)."""
    eq = np.cumprod(1 + risk * rr / sl)
    return eq[-1] - 1, (1 - eq / np.maximum.accumulate(eq)).max()


def report():
    ds, pr, pan, dpan, fold, ti, ci, sel, ks, sc = setup()
    oos = fold > 0
    print(f"out of sample: {oos.sum()} coin-hours in {len(ks)} thirty-day folds; {(oos & sel).sum()} on Delta coins "
          f"with Delta 24h volume >= ${MIN_DV24:,}\n")
    print("1. RANKING (liquid Delta coins, out of sample)   label: base rate | AUC | top-20 per hour precision (lift)")
    m = oos & sel
    for name in lab.LABELS:
        y, s, t = ds[name][m].astype(bool), pr[name][m], ti[m]
        order = np.lexsort((-s, t))
        _, start = np.unique(t[order], return_index=True)
        rank = np.empty(len(s), np.int32)
        rank[order] = np.arange(len(s)) - np.repeat(start, np.diff(np.append(start, len(s))))
        top = rank < 20
        per = [y[top & (fold[m] == k)].mean() / max(y[fold[m] == k].mean(), 1e-9) for k in ks]
        print(f"   {name:6} {y.mean():6.2%} | {auc(y, s):.3f} | {y[top].mean():6.2%} (x{y[top].mean() / y.mean():4.1f}; "
              f"worst fold x{min(per):.1f}, best x{max(per):.1f})")
    quiet = ~(col(ds, "hrs_since_rally") < 168)
    nflag = sum(((col(ds, f) >= a) & (col(ds, f) < b)).astype(int) for f, a, b in CHECK)
    weeks = (len(ks) - 1) * 30 / 7
    print(f"\n2. TRADES at Delta prices: entry next Delta bar open, cost {DELTA_COST:.2%} (fees + GST + slippage), "
          f"max 6 open, one per coin ({weeks:.0f} weeks; thresholds from the previous fold)")
    for pname in ("tp30/sl10 24h", "sl8 trail20 arm10 72h"):
        pol = POLICIES[pname]
        print(f"   exit: {pname}")
        rows = {"checklist 5+/6 quiet (old)": quiet & (nflag >= 5) & oos & (fold != ks[0]) & sel}
        for cname, s in sc.items():
            for rate in (0.002, 0.0005):
                rows[f"{cname} top {rate:.2%}"] = signals(ds, pr, s, cname, rate, sel)
        for rname, pick in rows.items():
            rr, fk, pos, _ = run(dpan, ti, ci, np.flatnonzero(pick), fold, ks, pol)
            print(f"     {rname:28} {stats(rr, weeks)}  folds+ {pos}/{len(ks) - 1}")


def exits(rate=0.002, cand="edge"):
    """Every exit policy on the same signals, at Delta prices; by coin state; account growth at 1% risk."""
    ds, pr, pan, dpan, fold, ti, ci, sel, ks, sc = setup()
    weeks = (len(ks) - 1) * 30 / 7
    idx = np.flatnonzero(signals(ds, pr, sc[cand], cand, float(rate), sel))
    print(f"signals: {cand}, top {float(rate):.2%} of liquid Delta coin-hours, {len(idx)} rows, {weeks:.0f} weeks")
    for pname, pol in POLICIES.items():
        rr, fk, pos, _ = run(dpan, ti, ci, idx, fold, ks, pol)
        g, dd = equity(rr, pol["sl"])
        print(f"   {pname:24} {stats(rr, weeks)}  folds+ {pos}/{len(ks) - 1}  | 1% risk: {g:+.0%}, DD {dd:.0%}")
    pol = POLICIES[CHOSEN["exit"]]
    rr, fk, pos, kept = run(dpan, ti, ci, idx, fold, ks, pol)
    print(f"same signals at Binance prices, cost {lab.COST:.2%}: "
          + stats(run(pan, ti, ci, idx, fold, ks, pol, cost=lab.COST)[0], weeks))
    hs = col(ds, "hrs_since_rally")[kept]
    print(f"by state of the coin when the signal fired ({CHOSEN['exit']}):")
    for name, mk in (("quiet (no blast in 7d)", ~(hs < 168)), ("blast 2-7 days ago", (hs >= 48) & (hs < 168)),
                     ("blast in last 48h", hs < 48)):
        print(f"   {name:24} {stats(rr[mk], weeks)}")
    print("per fold (oldest first): " + "  ".join(f"{rr[fk == k].sum():+.0%}/{(fk == k).sum()}" for k in ks[1:]))
    print(f"next 24h after a signal: reached +15% {(ds['mfe24'][kept] >= .15).mean():.0%}, "
          f"-15% {(ds['mae24'][kept] <= -.15).mean():.0%}, +30% {(ds['mfe24'][kept] >= .30).mean():.0%}")
    for slip in (0.005, 0.01):
        r2 = run(dpan, ti, ci, idx, fold, ks, pol, cost=DELTA_COST + slip)[0]
        print(f"   with {slip:.1%} extra slippage per trade: per trade {r2.mean():+.2%}, sum {r2.sum():+.0%}")


def fit():
    """Final models on all data -> models/v3.json, with score tiers taken from the out-of-sample folds."""
    ds, pr, _ = load()
    oos = pr["fold"] > 0
    edge = pr["up24"] * 0.30 - pr["dn24"] * 0.20
    d = oos & ds["delta"][ds["ci"].astype(np.int64)] & (ds["dv24"] >= MIN_DV24)
    sc = edge if CHOSEN["score"] == "edge" else pr[CHOSEN["score"]]
    tiers = {f"{q:.4f}": float(np.nanquantile(sc[d], 1 - q)) for q in (0.0005, 0.002, 0.01, 0.03)}
    dump_tier = float(np.nanquantile(pr["dn24"][d], 0.99))
    q = lambda v, qs: {f"{x:.4f}": float(np.nanquantile(v[d], 1 - x)) for x in qs}
    tiers_short = q(pr["dn24"] - pr["up24"], (0.002, 0.01))        # dump odds beat pump odds
    tiers_hot = q(pr["up24"] + pr["dn24"], (0.01, 0.03, 0.10))     # a big move either way is likely
    models = {}
    t = time.time()
    for name in lab.LABELS:
        models[name] = lab.fit_one(ds["X"], ds[name].astype(bool))
        print(f"fit {name} {time.time() - t:.0f}s", flush=True)
    lab.export(models, ds["feats"], dict(tiers=tiers, tiers_short=tiers_short, tiers_hot=tiers_hot, dump_tier=dump_tier, score=CHOSEN["score"], exit=POLICIES[CHOSEN["exit"]],
                                         exit_name=CHOSEN["exit"], trained=int(time.time()), rows=int(len(ds["X"])),
                                         base={k: float(ds[k].mean()) for k in lab.LABELS}))
    spec = lab.load_model()
    sub = ds["X"][:: max(1, len(ds["X"]) // 20000)]
    for name, m in models.items():
        a, b = lab.odds_fix(m.predict_proba(sub)[:, 1]), lab.score(spec, sub)[name]
        print(f"   {name}: JSON trees vs xgboost max abs diff {np.abs(a - b).max():.2e}")
    print(f"saved {lab.MODEL} ({os.path.getsize(lab.MODEL) / 1e6:.1f} MB), tiers {tiers}")
