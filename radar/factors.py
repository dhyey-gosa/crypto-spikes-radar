"""Direction signals from the research literature, tested on Delta Exchange prices.

    python radar/factors.py

1. Daily cross-sectional reversal: yesterday's losers vs winners (Up or down? 2021; CERGE-EI WP 730).
2. Fade the day's big movers: short coins up 20%+, long coins down 20%+.
3. Funding extremes: long when shorts pay heavily (negative funding), short when longs do.
Every trade enters at the next Delta bar's open on a coin with $150k+ of Delta volume in the last
24h, costs 0.32%, and pays or receives funding. Results by 30-day block over up to 2 years.
"""
import os

import numpy as np
import pandas as pd

import lab
import lab_report as R

H = 3600


def load():
    pan = dict(np.load(os.path.join(lab.LAB, "panel.npz")))
    fund = np.load(os.path.join(lab.LAB, "fund.npy"))
    dpan = dict(o=pan["do"], h=pan["dh"], l=pan["dl"], c=pan["dc"])
    dv24 = pd.DataFrame(pan["dv"]).rolling(24, min_periods=24).sum().to_numpy()
    return pan, dpan, fund, dv24 >= R.MIN_DV24


def report(name, dpan, fund, ti, ci, side, pol, T):
    if len(ti) == 0:
        print(f"   {name:46} none")
        return
    r, held = R.simulate(dpan, ti, ci, cost=R.DELTA_COST, side=side, fund=fund, **pol)
    keep = R.take(ti, ci, held, max_open=60) & ~np.isnan(r)
    o = np.argsort(ti[keep], kind="stable")
    rr, blk = r[keep][o], (T - 1 - ti[keep][o]) // 720
    blocks = sorted(set(blk))
    pos = sum(1 for b in blocks if rr[blk == b].sum() > 0)
    weeks = len(blocks) * 30 / 7
    print(f"   {name:46} {R.stats(rr, weeks)}  months+ {pos}/{len(blocks)}")


def main():
    pan, dpan, fund, liquid = load()
    c = pan["c"]
    T, N = c.shape
    ret24 = pd.DataFrame(c).pct_change(24, fill_method=None).to_numpy()
    hold = dict(sl=0.50, hz=24)                               # plain 24h hold (the stop is out of reach)
    stop = dict(sl=0.10, hz=24)
    hold72 = dict(sl=0.50, hz=72)

    print("1. DAILY REVERSAL: each day at 05:30 IST, rank liquid Delta coins by their last 24h")
    rows = np.arange(48, T - 1, 24)
    L, W = [], []
    for i in rows:
        ok = np.flatnonzero(liquid[i] & ~np.isnan(ret24[i]) & (ci_ok := ~np.isnan(dpan["c"][i])))
        if len(ok) < 15:
            continue
        order = ok[np.argsort(ret24[i, ok])]
        k = max(2, len(ok) // 10)
        L += [(i, j) for j in order[:k]]
        W += [(i, j) for j in order[-k:]]
    L, W = np.array(L), np.array(W)
    for nm, pol in (("24h hold", hold), ("24h hold, 10% stop", stop), ("72h hold", hold72)):
        report(f"long bottom 10% (losers), {nm}", dpan, fund, L[:, 0], L[:, 1], 1, pol, T)
        report(f"short top 10% (winners), {nm}", dpan, fund, W[:, 0], W[:, 1], -1, pol, T)
        report(f"long top 10% (momentum), {nm}", dpan, fund, W[:, 0], W[:, 1], 1, pol, T)

    print("\n2. FADE BIG MOVERS: any hour a liquid Delta coin is up or down 20%+ over 24h (checked every 4h)")
    grid = np.zeros((T, 1), bool)
    grid[::4] = True
    for th in (0.20, 0.40):
        up = np.argwhere(liquid & grid & (ret24 >= th))
        dn = np.argwhere(liquid & grid & (ret24 <= -th))
        for nm, pol in (("24h hold, 10% stop", stop), ("72h hold", hold72)):
            report(f"short coins up {th:.0%}+, {nm}", dpan, fund, up[:, 0], up[:, 1], -1, pol, T)
            report(f"long coins down {th:.0%}+, {nm}", dpan, fund, dn[:, 0], dn[:, 1], 1, pol, T)

    print("\n3. FUNDING EXTREMES (last funding payment, per interval; checked every 4h)")
    d = np.diff(fund.astype(float), axis=0, prepend=0.0)
    last = pd.DataFrame(np.where(d != 0, d, np.nan)).ffill(limit=8).to_numpy()
    for th in (0.001, 0.003):
        neg = np.argwhere(liquid & grid & (last <= -th))
        pos = np.argwhere(liquid & grid & (last >= th))
        for nm, pol in (("24h hold, 10% stop", stop), ("72h hold", hold72)):
            report(f"long when funding <= -{th:.1%}, {nm}", dpan, fund, neg[:, 0], neg[:, 1], 1, pol, T)
            report(f"short when funding >= +{th:.1%}, {nm}", dpan, fund, pos[:, 0], pos[:, 1], -1, pol, T)


if __name__ == "__main__":
    main()
