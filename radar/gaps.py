"""How often does Delta's 5m close differ from Binance's? Last 7 days, every Delta perp listed on Binance.

    python radar/gaps.py        # prints a summary, writes data/delta_binance_gaps_7d.csv

Only bars where Delta actually traded count: on the rest Delta's chart repeats a stale last price.
"""
import csv
import os
import statistics as st
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import feeds

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

DAYS = 7


def delta_hist(sym, start, end):
    out = {}
    s = start
    while s < end:
        e = min(end, s + 1999 * 300)
        rows = feeds.get(feeds.DELTA, "/history/candles", resolution="5m", symbol=sym, start=s, end=e)["result"]
        for r in rows:
            out[r["time"]] = (float(r["close"]), float(r["volume"] or 0))
        s = e
    return out


def one(ds, bs):
    end = int(time.time()) // 300 * 300 - 300
    start = end - DAYS * 86400
    D = delta_hist(ds, start, end)
    B = {b[0]: b[4] for b in feeds.binance_history(bs, start, end)}
    rows = []
    for t in sorted(set(D) & set(B)):
        c, v = D[t]
        if c > 0 and B[t] > 0:
            rows.append((t, abs(c / B[t] - 1), v > 0))
    return ds, rows


def main():
    uni = [(d, b) for d, b, _ in feeds.universe() if b]
    res = {}
    with ThreadPoolExecutor(6) as pool:
        for fut in [pool.submit(one, d, b) for d, b in uni]:
            try:
                ds, rows = fut.result()
                res[ds] = rows
            except Exception as e:
                print("skip", e, file=sys.stderr)
    allr = [r for rows in res.values() for r in rows]
    traded = [r for r in allr if r[2]]
    print(f"{len(res)} coins, {len(allr)} coin-bars over {DAYS} days ({len(traded)} with a Delta trade in the bar)")
    for th in (0.01, 0.03, 0.05, 0.10):
        n_all = sum(r[1] > th for r in allr)
        n_tr = sum(r[1] > th for r in traded)
        coins = sorted({ds for ds, rows in res.items() for r in rows if r[1] > th and r[2]})
        print(f"gap > {th:.0%}: {n_all} bars ({n_all / len(allr):.3%}), traded bars only {n_tr} "
              f"({n_tr / max(len(traded), 1):.3%}), on {len(coins)} coins, ~{n_tr / DAYS:.1f}/day")
    worst = sorted(((max(r[1] for r in rows if r[2]) if any(r[2] for r in rows) else 0, ds,
                     sum(r[1] > 0.03 and r[2] for r in rows)) for ds, rows in res.items()), reverse=True)[:12]
    print("\nworst coins (max traded gap, bars > 3%):")
    for g, ds, n in worst:
        print(f"  {ds:14} max {g:.1%}  >3% bars: {n}")
    os.makedirs(DATA, exist_ok=True)
    with open(os.path.join(DATA, "delta_binance_gaps_7d.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["coin", "bars", "bars_with_delta_trade", "median_gap_traded", "max_gap_traded",
                    "bars_gap_over_1pct", "bars_gap_over_3pct", "bars_gap_over_5pct"])
        for ds, rows in sorted(res.items()):
            tr = [r[1] for r in rows if r[2]]
            w.writerow([ds[:-3], len(rows), len(tr), f"{st.median(tr):.5f}" if tr else "",
                        f"{max(tr):.5f}" if tr else "", sum(g > 0.01 for g in tr), sum(g > 0.03 for g in tr),
                        sum(g > 0.05 for g in tr)])
    med = [st.median(r[1] for r in rows) for rows in res.values() if rows]
    print(f"\nmedian coin's typical gap: {st.median(med):.2%}")


if __name__ == "__main__":
    main()
