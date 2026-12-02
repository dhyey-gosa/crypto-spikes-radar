"""Ride the wave / fade the dump, on 180 days of hourly data (cache/hist).

    python waves.py

LONG RIDE: a blast is underway (big 1h or 4h move); enter at the next hour's open, exit on a
trailing stop from the peak or after a max hold.
FADE: a blast has happened (big 24h move) and the move stalls; short at the next open, stop above
the blast high or fixed, exit on a trailing stop from the low or after a max hold.

Hourly bars: within one hour the stop is assumed to hit before any favourable move (pessimistic).
Costs: 0.15% round trip plus funding actually charged over the hold (shorts pay when funding < 0).
One position per coin at a time. Results are split into the first and second 90 days.
"""
import bisect
import glob
import json
import os
import statistics as st
import sys

import edge2

COST = 0.0015
H = 3600


def coins():
    for p in sorted(glob.glob(os.path.join(edge2.HIST, "*.json"))):
        s = os.path.basename(p)[:-5]
        if s.startswith("_"):
            continue
        cd = edge2.load_coin(s)
        if cd:
            yield cd


def funding_cost(fund_t, fund_v, a, b, side):
    """Funding paid by a position held from a to b (side +1 long, -1 short). Positive = paid."""
    i, j = bisect.bisect_right(fund_t, a), bisect.bisect_right(fund_t, b)
    return side * sum(fund_v[i:j])


def run_trade(cd, k, side, trail, hold, stop=None):
    """Enter at open of hour k. side +1 long / -1 short. Trailing stop `trail` from the best price,
    optional hard stop `stop` (fraction against entry). Returns (ret, exit_index)."""
    o, hi, lo, c = cd["o"], cd["hi"], cd["lo"], cd["c"]
    entry = o[k]
    best = entry
    for i in range(k, min(cd["n"], k + hold)):
        if side > 0:
            lvl = max(best * (1 - trail), entry * (1 - stop) if stop else 0)
            if lo[i] <= lvl:
                return min(o[i], lvl) / entry - 1, i
            best = max(best, hi[i])
        else:
            lvl = min(best * (1 + trail), entry * (1 + stop) if stop else 9e18)
            if hi[i] >= lvl:
                return 1 - max(o[i], lvl) / entry, i
            best = min(best, lo[i])
    i = min(cd["n"], k + hold) - 1
    return side * (c[i] / entry - 1), i


def scan(strategies):
    res = {name: [] for name in strategies}
    t_all = []
    for cd in coins():
        fund_t = [r[0] for r in cd["funding"]]
        fund_v = [r[1] for r in cd["funding"]]
        c, hi, lo, n, t0 = cd["c"], cd["hi"], cd["lo"], cd["n"], cd["t0"]
        qv = cd["qv"]
        for name, (cond, side, trail, hold, stop) in strategies.items():
            free = 0
            for i in range(170, n - 1):
                if i < free:
                    continue
                if not cond(c, hi, lo, qv, i):
                    continue
                k = i + 1
                r, j = run_trade(cd, k, side, trail, hold, stop)
                fee = funding_cost(fund_t, fund_v, t0 + k * H, t0 + (j + 1) * H, side)
                T = t0 + k * H
                res[name].append((T, r - COST - fee, cd["sym"], t0 + (j + 1) * H))
                t_all.append(T)
                free = j + 1
    mid = st.median(t_all) if t_all else 0
    return res, mid


def q24h(qv, i):
    return sum(qv[i - 23:i + 1])


S = {
    # --- ride: a blast is underway
    "ride 1h>=+10%, trail 10%, 24h": (lambda c, h, l, q, i: c[i] / c[i - 1] - 1 >= 0.10 and q24h(q, i) > 1e6, +1, 0.10, 24, None),
    "ride 1h>=+10%, trail 20%, 72h": (lambda c, h, l, q, i: c[i] / c[i - 1] - 1 >= 0.10 and q24h(q, i) > 1e6, +1, 0.20, 72, None),
    "ride 4h>=+20%, trail 15%, 48h": (lambda c, h, l, q, i: c[i] / c[i - 4] - 1 >= 0.20 and q24h(q, i) > 1e6, +1, 0.15, 48, None),
    "ride 4h>=+20%, trail 25%, 72h": (lambda c, h, l, q, i: c[i] / c[i - 4] - 1 >= 0.20 and q24h(q, i) > 1e6, +1, 0.25, 72, None),
    "ride new 7d high +15%/4h, trail 15%": (lambda c, h, l, q, i: c[i] > max(h[i - 168:i])
                                            and c[i] / c[i - 4] - 1 >= 0.15 and q24h(q, i) > 1e6, +1, 0.15, 48, None),
    # --- fade: a blast happened, now stalling
    "fade 24h>=+40% & red hour, stop 15%, trail 15%, 72h":
        (lambda c, h, l, q, i: c[i - 1] / min(l[i - 24:i]) - 1 >= 0.40 and c[i] < c[i - 1], -1, 0.15, 72, 0.15),
    "fade 24h>=+40% & 10% off high, trail 20%, 72h":
        (lambda c, h, l, q, i: max(h[i - 24:i + 1]) / min(l[i - 24:i + 1]) - 1 >= 0.40 and c[i] <= 0.90 * max(h[i - 24:i + 1]),
         -1, 0.20, 72, 0.20),
    "fade 24h>=+80% & 15% off high, trail 25%, 120h":
        (lambda c, h, l, q, i: max(h[i - 24:i + 1]) / min(l[i - 24:i + 1]) - 1 >= 0.80 and c[i] <= 0.85 * max(h[i - 24:i + 1]),
         -1, 0.25, 120, 0.25),
    "fade 72h>=+100% & 20% off high, trail 30%, 168h":
        (lambda c, h, l, q, i: max(h[i - 72:i + 1]) / min(l[i - 72:i + 1]) - 1 >= 1.0 and c[i] <= 0.80 * max(h[i - 72:i + 1]),
         -1, 0.30, 168, 0.30),
}


def regime_filter(xs, lookback=30, min_closed=10):
    """Keep a trade only if the mean of the last `lookback` trades of the SAME strategy that had
    already CLOSED before this entry is positive. No lookahead: only exits before T count."""
    by_exit = sorted(xs, key=lambda x: x[3])
    exits = [x[3] for x in by_exit]
    kept = []
    for x in sorted(xs, key=lambda x: x[0]):
        k = bisect.bisect_left(exits, x[0])
        if k < min_closed:
            continue
        recent = [y[1] for y in by_exit[max(0, k - lookback):k]]
        if st.mean(recent) > 0:
            kept.append(x)
    return kept


def report(res, mid):
    print(f"{'strategy':55} {'first 90d':>28} {'second 90d':>28} {'trades/day':>10}")
    for name, xs in res.items():
        cells = []
        for half in (0, 1):
            rs = [x[1] for x in xs if (x[0] >= mid) == half]
            cells.append(f"n={len(rs):4} avg {st.mean(rs):+6.2%} win {100 * sum(r > 0 for r in rs) / len(rs):3.0f}%"
                         if rs else "n=0")
        per_day = len(xs) / 180
        print(f"{name:55} {cells[0]:>28} {cells[1]:>28} {per_day:10.1f}")


if __name__ == "__main__":
    res, mid = scan(S)
    print("== raw")
    report(res, mid)
    for lb in (20, 50):
        print(f"\n== regime switch: only while the last {lb} closed trades of that strategy averaged > 0")
        report({k: regime_filter(v, lookback=lb) for k, v in res.items()}, mid)
    # combined book: ride + fade, each switched on by its own recent record
    for lb in (20, 50):
        book = []
        for k in ("ride 4h>=+20%, trail 25%, 72h", "fade 72h>=+100% & 20% off high, trail 30%, 168h",
                  "ride 1h>=+10%, trail 20%, 72h", "fade 24h>=+80% & 15% off high, trail 25%, 120h"):
            book += regime_filter(res[k], lookback=lb)
        report({f"BOOK ride+fade switched (lb {lb})": book}, mid)
    json.dump(res, open(os.path.join(edge2.HIST, "..", "waves_trades.json"), "w"))
