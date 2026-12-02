"""Replay the detector over history for the Delta universe and score it.

    python backtest.py --days 30                  # every Delta perp that has a Binance twin
    python backtest.py --days 7 --symbols RIVERUSDT,ZECUSDT

Bars come from Binance USDT perps (Delta's own candles are thin and have no taker split).
Open interest exists only for the last 30 days. Downloads are cached in ./cache.
Prints per-tier trade stats, and how many big rises (>=30% within 12h) were caught early.
"""
import argparse
import json
import os
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import detector as d
import feeds

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # repo root
CACHE = os.path.join(ROOT, "cache")
COOLDOWN = 12          # bars: one alert per symbol per hour unless the tier upgrades
RANK = {"WATCH": 0, "EARLY": 1, "CONFIRMED": 2}


def load(symbol, start, end):
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, f"{symbol}_{start}_{end}.json")
    if os.path.exists(path):
        with open(path) as fh:
            data = json.load(fh)
        return data["bars"], {int(k): v for k, v in data["oi"].items()}
    bars = feeds.binance_history(symbol, start, end)
    oi = feeds.binance_oi_history(symbol, start, end)
    with open(path, "w") as fh:
        json.dump({"bars": bars, "oi": oi}, fh)
    return bars, oi


def oi30(bars, oi, i):
    seq = [oi.get(bars[k][0]) for k in range(i - d.OI_BARS, i + 1)] if i >= d.OI_BARS else []
    return d.oi_change(seq) if seq and None not in seq else None


def signals(bars, oi):
    """[(i, tier, features, oi30)] with a per-symbol cooldown. Sees only bars[:i+1]."""
    out, last_i, last_rank = [], -10 ** 9, -1
    for i in range(d.DAY + d.WIN, len(bars)):
        r15 = bars[i][4] / bars[i - d.WIN][4] - 1
        if r15 < d.EARLY["ret15"] and abs(r15) > d.WATCH["max_abs_ret15"]:
            continue                                   # cheap pre-filter, both tiers fail
        f = d.features(bars, i)
        o = oi30(bars, oi, i)
        t = d.tier(f, o) or ("WATCH" if d.watch(f, o) else None)
        if t is None:
            continue
        if i - last_i < COOLDOWN and RANK[t] <= last_rank:
            continue
        out.append((i, t, f, o))
        last_i, last_rank = i, RANK[t]
    return out


def mfe(bars, i, horizon):
    if i + 1 >= len(bars):
        return None
    entry = bars[i + 1][1]
    return max(b[2] for b in bars[i + 1:i + 1 + horizon]) / entry - 1


def run(symbols, days, tp, sl, horizon, cost, workers, end=None):
    end = end or int(time.time()) // 300 * 300 - 300
    start = end - days * 86400 - d.DAY * 300
    rows, events = [], []
    with ThreadPoolExecutor(workers) as pool:
        futs = {s: pool.submit(load, s, start, end) for s in symbols}
        for n, (s, fut) in enumerate(futs.items(), 1):
            try:
                bars, oi = fut.result()
            except feeds.Banned:
                raise
            except Exception as e:                      # one bad symbol must not kill the run
                print(f"  skip {s}: {e}", file=sys.stderr)
                continue
            sig = signals(bars, oi)
            for i, t, f, o in sig:
                r = d.trade(bars, i, tp, sl, horizon)
                rows.append(dict(sym=s, t=t, i=i, time=bars[i][0], ret=None if r is None else r - cost,
                                 mfe=mfe(bars, i, 144), oi30=o, **{k: f[k] for k in ("vol_ratio", "ret15", "price")}))
            for st, ee in d.find_events(bars, rise=0.30, window=144):
                if st < d.DAY + d.WIN:
                    continue
                hits = [(i, t) for i, t, _, _ in sig if st <= i <= ee]
                late = [(i, t) for i, t, _, _ in sig if ee < i <= ee + 144]
                events.append(dict(sym=s, start=bars[st][0], early_end=ee,
                                   caught=hits[0] if hits else None, late=late[0] if late else None))
            if n % 25 == 0:
                print(f"  {n}/{len(symbols)} symbols", file=sys.stderr)
    return rows, events


def report(rows, events, tp, sl, horizon, cost):
    print(f"\nTrades: long at next open, +{tp:.0%} target, -{sl:.0%} stop, {horizon * 5 // 60}h max hold, "
          f"{cost:.2%} round-trip cost deducted")
    print(f"{'tier':10} {'n':>5} {'win%':>6} {'avg':>7} {'total':>8} {'medMFE12h':>10} {'MFE>=30%':>9}")
    for t in ("WATCH", "EARLY", "CONFIRMED"):
        rs = [r for r in rows if r["t"] == t and r["ret"] is not None]
        if not rs:
            print(f"{t:10} {0:>5}")
            continue
        rets = [r["ret"] for r in rs]
        mf = [r["mfe"] for r in rs if r["mfe"] is not None]
        print(f"{t:10} {len(rs):>5} {100 * sum(x > 0 for x in rets) / len(rets):>5.0f}% "
              f"{statistics.mean(rets):>+7.2%} {sum(rets):>+8.1%} {statistics.median(mf):>+10.1%} "
              f"{100 * sum(x >= 0.30 for x in mf) / len(mf):>8.0f}%")
    n = len(events)
    caught = [e for e in events if e["caught"]]
    late = [e for e in events if not e["caught"] and e["late"]]
    print(f"\nBig rises (>=30% within 12h): {n}")
    if n:
        print(f"  caught before half the move: {len(caught)} ({100 * len(caught) / n:.0f}%)")
        print(f"  caught only after half:      {len(late)}")
        print(f"  missed:                      {n - len(caught) - len(late)}")
        if caught:
            leads = [e["early_end"] - e["caught"][0] for e in caught]
            print(f"  median lead before the half-way bar: {statistics.median(leads) * 5:.0f} min")
            by = {}
            for e in caught:
                by[e["caught"][1]] = by.get(e["caught"][1], 0) + 1
            print("  first catch by tier:", by)


XV_CACHE = os.path.join(CACHE, "xv.json")


def add_cross_venue(rows, workers):
    """Attach venues.snapshot() to every signal. Cached, since it is ~8 calls per signal."""
    import venues
    cache = {}
    if os.path.exists(XV_CACHE):
        with open(XV_CACHE) as fh:
            cache = json.load(fh)
    todo = [r for r in rows if f"{r['sym']}_{r['time']}" not in cache]
    print(f"cross-venue: {len(rows) - len(todo)} cached, fetching {len(todo)}", file=sys.stderr)
    venues.listings()
    with ThreadPoolExecutor(workers) as pool:
        futs = [(f"{r['sym']}_{r['time']}", pool.submit(venues.snapshot, r["sym"], r["time"])) for r in todo]
        for n, (k, fut) in enumerate(futs, 1):
            try:
                cache[k] = fut.result()
            except feeds.Banned:
                raise
            except Exception as e:
                print(f"  xv fail {k}: {e}", file=sys.stderr)
            if n % 100 == 0:
                print(f"  {n}/{len(todo)}", file=sys.stderr)
                with open(XV_CACHE, "w") as fh:
                    json.dump(cache, fh)
    with open(XV_CACHE, "w") as fh:
        json.dump(cache, fh)
    for r in rows:
        s = cache.get(f"{r['sym']}_{r['time']}")
        if s:
            r.update(s)
            if "fut_heavy" not in s:      # snapshots cached before the field existed
                r["fut_heavy"] = s["fut_qv24"] > 0 and (s["fs_ratio"] is None or s["fs_ratio"] >= venues.FUT_HEAVY)


def xv_report(rows):
    rows = [r for r in rows if r["ret"] is not None and "fs_ratio" in r]
    if not rows:
        return
    mid = statistics.median(r["time"] for r in rows)
    halves = (("first half", [r for r in rows if r["time"] < mid]),
              ("second half", [r for r in rows if r["time"] >= mid]))

    def stat(rs):
        if not rs:
            return f"{'n=0':>34}"
        rets = [r["ret"] for r in rs]
        mf = [r["mfe"] for r in rs if r["mfe"] is not None]
        return (f"n={len(rs):4} win={100 * sum(x > 0 for x in rets) / len(rets):3.0f}% "
                f"avg={statistics.mean(rets):+.2%} MFE30={100 * sum(x >= 0.3 for x in mf) / max(len(mf), 1):3.0f}%")

    groups = {
        "futures-heavy (>= 10x spot or no spot) vs spot-backed": [
            ("futures-heavy", lambda r: r.get("fut_heavy")),
            ("spot-backed", lambda r: not r.get("fut_heavy"))],
        "futures/spot volume, 24h": [
            ("no spot found", lambda r: r["fs_ratio"] is None),
            ("< 3x", lambda r: r["fs_ratio"] is not None and r["fs_ratio"] < 3),
            ("3-10x", lambda r: r["fs_ratio"] is not None and 3 <= r["fs_ratio"] < 10),
            ("10-30x", lambda r: r["fs_ratio"] is not None and 10 <= r["fs_ratio"] < 30),
            (">= 30x", lambda r: r["fs_ratio"] is not None and r["fs_ratio"] >= 30)],
        "venues with OI up >= 2% in 30m": [
            (f"{k} of {r}", (lambda k, r: lambda x: x["oi_venues"] == r and x["oi_up"] == k)(k, r))
            for r in (1, 2) for k in range(r + 1)],
        "Bybit OI 30m": [
            ("unknown", lambda r: r["oi30_bybit"] is None),
            ("< 0", lambda r: r["oi30_bybit"] is not None and r["oi30_bybit"] < 0),
            ("0-2%", lambda r: r["oi30_bybit"] is not None and 0 <= r["oi30_bybit"] < 0.02),
            (">= 2%", lambda r: r["oi30_bybit"] is not None and r["oi30_bybit"] >= 0.02)],
    }
    print("\nCross-venue split (same trades as above, by half of the period):")
    for title, buckets in groups.items():
        print(f"\n  {title}")
        for name, pred in buckets:
            print(f"    {name:14} " + "   ".join(f"{h}: {stat([r for r in rs if pred(r)])}" for h, rs in halves))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--symbols", help="comma separated Binance symbols; default is the Delta universe")
    ap.add_argument("--tp", type=float, default=0.15)
    ap.add_argument("--sl", type=float, default=0.07)
    ap.add_argument("--horizon", type=int, default=48, help="bars (5m) to hold at most")
    ap.add_argument("--cost", type=float, default=0.0015, help="round-trip fees + slippage")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--csv", help="write every signal to this CSV")
    ap.add_argument("--end", type=int, help="end epoch seconds; reuse it to replay a cached run")
    ap.add_argument("--xv", action="store_true", help="add Bybit/Gate OI and futures/spot volume per signal")
    a = ap.parse_args()
    if a.symbols:
        symbols = a.symbols.split(",")
    else:
        symbols = sorted({b for _, b, _ in feeds.universe() if b})
    print(f"Backtesting {len(symbols)} symbols over {a.days} days", file=sys.stderr)
    rows, events = run(symbols, a.days, a.tp, a.sl, a.horizon, a.cost, a.workers, a.end)
    report(rows, events, a.tp, a.sl, a.horizon, a.cost)
    if a.xv:
        add_cross_venue(rows, a.workers)
        xv_report(rows)
    if a.csv:
        import csv
        with open(a.csv, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]) if rows else ["sym"])
            w.writeheader()
            w.writerows(rows)
        with open(os.path.splitext(a.csv)[0] + "_events.json", "w") as fh:
            json.dump(events, fh, indent=1)


if __name__ == "__main__":
    main()
