"""Does the 5-minute tape give the direction the hourly model cannot?

    python radar/m5.py           # a year of 5m bars for the coins that are liquid on Delta
    python radar/trigger.py      # triggers x hourly-model gates x exits, out of sample, by month

The hourly v3 model says WHERE a big move is likely (lab.py). Here a 5-minute trigger says WHEN and
WHICH WAY: a breakout (long) or breakdown (short) on a volume surge. Every trigger is traded with and
without the model's gate, so the table shows what each part adds. Gates use the walk-forward
predictions (never the final model) and thresholds from the previous month.
"""
import os
import sys

import numpy as np
import pandas as pd

import lab
import lab_report as R

H = 3600
B = 300
M5 = os.path.join(lab.ROOT, "cache", "m5")
# exits in 5-minute bars (hz): sl stop, tp target, trail from the best price once ahead by arm
EXITS = {
    "sl4 tp12 4h": dict(sl=.04, tp=.12, hz=48),
    "sl7 tp15 4h": dict(sl=.07, tp=.15, hz=48),
    "sl4 trail8 arm4 12h": dict(sl=.04, trail=.08, arm=.04, hz=144),
    "sl5 trail12 arm6 24h": dict(sl=.05, trail=.12, arm=.06, hz=288),
    "sl6 trail15 arm8 48h": dict(sl=.06, trail=.15, arm=.08, hz=576),
}


def hourly_panels():
    """Dense [T, N] panels of the walk-forward odds (rows exist every 2h: carried one hour forward)."""
    ds, pr, pan = R.load()
    T, N = pan["c"].shape
    ti, ci = ds["ti"].astype(np.int64), ds["ci"].astype(np.int64)
    out = {}
    for k in ("up24", "dn24", "up4", "dn4"):
        a = np.full((T, N), np.nan, np.float32)
        a[ti, ci] = pr[k]
        out[k] = pd.DataFrame(a).ffill(limit=1).to_numpy()
    for k, v in (("fold", pr["fold"].astype(np.float32)), ("dv24", ds["dv24"]),
                 ("hs", R.col(ds, "hrs_since_rally")), ("ret24", R.col(ds, "ret24"))):
        a = np.full((T, N), np.nan, np.float32)
        a[ti, ci] = v
        out[k] = pd.DataFrame(a).ffill(limit=1).to_numpy()
    out["hot"] = out["up24"] + out["dn24"]
    return out, [str(s) for s in ds["syms"]], int(ds["t0"])


def triggers(z, look=288, r15=0.02, vr=3.0):
    """Boolean arrays (long, short) per 5m bar. Long: close above the prior `look` bars' high, +r15
    in 15 minutes, 15m volume vr x the 24h average, takers net buying. Short: the mirror."""
    c, h, l, qv, buy = (pd.Series(z[k].astype(float)) for k in ("c", "h", "l", "qv", "buy"))
    hi, lo = h.rolling(look).max().shift(1), l.rolling(look).min().shift(1)
    m15 = c / c.shift(3) - 1
    v15 = qv.rolling(3).sum()
    surge = v15 / (qv.rolling(288).sum().shift(3) / 96)
    b15 = buy.rolling(3).sum() / v15
    long = (c > hi) & (m15 >= r15) & (surge >= vr) & (b15 >= 0.52)
    short = (c < lo) & (m15 <= -r15) & (surge >= vr) & (b15 <= 0.48)
    return long.to_numpy(), short.to_numpy()


def study(look=288):
    HP, syms, t0 = hourly_panels()
    T = HP["up24"].shape[0]
    folds = sorted({int(f) for f in np.unique(HP["fold"][~np.isnan(HP["fold"])]) if f > 0}, reverse=True)
    liquid = HP["dv24"] >= R.MIN_DV24
    th = {}                                               # gate thresholds from the previous fold
    for prev, cur in zip(folds, folds[1:]):
        m = (HP["fold"] == prev) & liquid
        th[cur] = dict(hot10=np.nanquantile(HP["hot"][m], 0.90), hot3=np.nanquantile(HP["hot"][m], 0.97))
    ev = []                                               # one row per trigger
    pans = {}
    for f in sorted(os.listdir(M5)):
        s = f[:-4]
        if not f.endswith(".npz") or s not in syms:
            continue
        j = syms.index(s)
        z = dict(np.load(os.path.join(M5, f)))
        pans[j] = {k: z[k].astype(float)[:, None] for k in ("o", "h", "l", "c")}
        lg, sh = triggers(z, look)
        for side, trig in ((1, lg), (-1, sh)):
            for b in np.flatnonzero(trig):
                i = (int(z["t"][b]) + B - t0) // H - 1          # last hourly bar closed at the trigger
                if not 0 <= i < T or np.isnan(HP["up24"][i, j]) or not liquid[i, j]:
                    continue
                fo = int(HP["fold"][i, j])
                if fo not in th:
                    continue
                ev.append((j, b, side, fo, HP["up24"][i, j], HP["dn24"][i, j], HP["hot"][i, j],
                           HP["hs"][i, j], HP["ret24"][i, j]))
    ev = np.array(ev, float)
    cj, cb, side, fo = ev[:, 0].astype(int), ev[:, 1].astype(int), ev[:, 2].astype(int), ev[:, 3].astype(int)
    up, dn, hot, hs = ev[:, 4], ev[:, 5], ev[:, 6], ev[:, 7]
    weeks = len(th) * 30 / 7
    print(f"{len(pans)} coins, {len(ev)} triggers on Delta-liquid coin-hours over {weeks:.0f} weeks "
          f"(look-back {look * 5 // 60}h; cost {R.DELTA_COST:.2%} per trade)")
    lean = np.where(side == 1, up > dn, dn > up)
    lean2 = np.where(side == 1, up > 1.5 * dn, dn > 1.5 * up)
    h10 = hot >= np.array([th[f]["hot10"] for f in fo])
    h3 = hot >= np.array([th[f]["hot3"] for f in fo])
    quiet = ~(hs < 168)
    gates = {"no gate (every trigger)": np.ones(len(ev), bool), "model: hot top 10%": h10, "model: hot top 3%": h3,
             "model leans this way": lean, "hot 10% + leans this way": h10 & lean,
             "hot 10% + leans 1.5x": h10 & lean2, "model NOT hot (bottom 90%)": ~h10,
             "quiet coin (no blast 7d)": quiet, "quiet + hot 10%": quiet & h10,
             "blasted in last 7d": ~quiet, "blasted 7d + leans this way": ~quiet & lean}
    best = {}
    for sd, sname in ((1, "LONG on breakout"), (-1, "SHORT on breakdown")):
        for xname, pol in EXITS.items():
            print(f"\n{sname} | exit {xname}")
            for gname, g in gates.items():
                m = g & (side == sd)
                rr_all, f_all = [], []
                for j in np.unique(cj[m]):                # per coin: one position at a time
                    k = np.flatnonzero(m & (cj == j))
                    r, held = R.simulate(pans[j], cb[k], np.zeros(len(k), int), cost=R.DELTA_COST, side=sd, **pol)
                    keep = R.take(cb[k], np.zeros(len(k), int), held, max_open=1) & ~np.isnan(r)
                    rr_all.append(r[keep])
                    f_all.append(fo[k][keep])
                if not rr_all:
                    continue
                rr, ff = np.concatenate(rr_all), np.concatenate(f_all)
                o = np.argsort(-ff, kind="stable")           # oldest fold first
                rr, ff = rr[o], ff[o]
                pos = sum(1 for f in th if rr[ff == f].sum() > 0)
                print(f"   {gname:28} {R.stats(rr, weeks)}  months+ {pos}/{len(th)}")
                best[(sname, xname, gname)] = (rr, ff)
    return best


if __name__ == "__main__":
    study(int(sys.argv[1]) if len(sys.argv) > 1 else 288)
