"""Live scanner for every Delta Exchange India perpetual.

    python scanner.py              # runs until Ctrl+C, scans 8s after every 5m candle closes
    python scanner.py --once       # one scan, then exit
    python scanner.py --min-tier EARLY --quiet

Coins listed on Binance futures are read from Binance (deeper volume, taker split, open
interest). The rest use Delta's own candles. Public endpoints only, no keys, no orders.
"""
import argparse
import json
import os
import statistics as st
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import alerts
import detector as d
import edge
import feeds
import venues

FLOW = {"rank": {}, "T": 0, "model": "v2"}   # hourly loaded-gun watchlist: Binance symbol -> rank


def build_flow(universe, T):
    """{binance_symbol: rank} for the top 20. v2 = edge2 short-blast model (default), v1 = edge.py."""
    if FLOW["model"] == "v3":                          # written every hour by tracker.py --loop
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cache", "priority.json")
        j = json.load(open(path))
        if time.time() - j["T"] > 3 * 3600:
            raise RuntimeError("cache/priority.json is stale: is tracker.py --loop running?")
        return j["rank"]
    if FLOW["model"] == "v1":
        top, _ = edge.live_watchlist(sorted({b for _, b, _ in universe if b}), T)
        return {s: k for k, s, _ in top}
    import edge2
    out, _, _ = edge2.live_rank()
    return {s: k for k, s, _, _ in out["short"]}


def refresh_flow(universe):
    """Rebuild the watchlist once per hour, a minute after the hour closes. Runs in a thread."""
    while True:
        T = int(time.time()) // 3600 * 3600
        if FLOW["T"] != T and time.time() - T > 60:
            try:
                FLOW["rank"], FLOW["T"] = build_flow(universe, T), T
                print(f"{time.strftime('%H:%M:%S')} watchlist ({FLOW['model']}): " +
                      " ".join(f"{k}.{s.replace('USDT', '')}" for s, k in sorted(FLOW["rank"].items(), key=lambda x: x[1])),
                      file=sys.stderr)
            except Exception as e:
                print(f"watchlist refresh failed: {e}", file=sys.stderr)
                time.sleep(120)
        time.sleep(20)

BARS = d.DAY + d.WIN + 8
COOLDOWN_S = 3600
RANK = {"WATCH": 0, "EARLY": 1, "CONFIRMED": 2}


def maybe_watch(f):
    """Cheap pre-check so open interest is fetched only for plausible WATCH candidates."""
    w = d.WATCH
    return (f["vol_ratio"] >= w["vol_ratio"] and abs(f["ret15"]) <= w["max_abs_ret15"]
            and f["dist_high"] >= w["near_high"])


def scan_one(dsym, bsym, cv, bar_open):
    """Feature + tier for the bar that opened at bar_open. Returns a dict or None."""
    bars = (feeds.binance_bars(bsym, limit=BARS) if bsym
            else feeds.delta_bars(dsym, limit=BARS, contract_value=cv))
    if not bars or bars[-1][0] != bar_open:
        return None                      # stale or missing candle: never alert on old data
    f = d.features(bars, len(bars) - 1)
    if f is None:
        return None
    t = d.tier(f)
    if t is None and not maybe_watch(f):
        return None
    oi = feeds.binance_open_interest(bsym) if bsym else feeds.delta_open_interest(dsym)
    o = d.oi_change(oi)
    t = d.tier(f, o) or ("WATCH" if d.watch(f, o) else None)
    if t is None:
        return None
    r = dict(f, tier=t, oi30=o, delta=dsym, binance=bsym or "")
    if bsym:
        try:
            r.update(venues.snapshot(bsym, bar_open))
        except Exception:
            pass                         # context is a bonus; never drop the alert over it
        r["depth_vol"] = depth_vol(bsym, bars)
    return r


THIN = 0.083    # depth within 1% / last hour's volume, 20th percentile in orderflow.py (60 days)


def depth_vol(bsym, bars):
    """Order-book depth within +-1% relative to the last hour's quote volume. Low = thin book:
    in the 60-day study, short-blast odds were 4.7-4.9% per hour vs 0.75-1.0% for thick books."""
    try:
        d = feeds.binance_depth_1pct(bsym)
        v = sum(b[5] for b in bars[-12:])
        return d / v if d and v else None
    except Exception:
        return None


DEPTH = {}      # binance symbol -> [(t, ask1, bid1)] over the last 7 hours, sampled every scan


def primed(universe, last_alert, beep):
    """PRIMED: a watchlist coin whose book is thin AND being drained on both sides versus its own
    previous 6 hours (ask and bid depth each down >= ~10%). In the 60-day study this hit 6.4% / 6.2%
    short-blast odds per hour in the two halves (about 3x base). Needs ~6h of samples after start."""
    ranks = dict(FLOW["rank"])
    now = time.time()
    for ds, bs, _ in universe:
        if bs not in ranks:
            continue
        try:
            sides = feeds.binance_depth_sides(bs)
            bars = feeds.binance_bars(bs, limit=13)
        except Exception:
            continue
        if not sides or not bars:
            continue
        hist = [x for x in DEPTH.get(bs, []) if now - x[0] <= 7 * 3600] + [(now, sides[0], sides[1])]
        DEPTH[bs] = hist
        last = [x for x in hist if now - x[0] <= 3600]
        prev = [x for x in hist if 3600 < now - x[0] <= 7 * 3600]
        if len(prev) < 48 or not last:
            continue                                   # still warming up
        a_chg = st.mean(x[1] for x in last) / max(st.mean(x[1] for x in prev), 1e-9)
        b_chg = st.mean(x[2] for x in last) / max(st.mean(x[2] for x in prev), 1e-9)
        v = sum(b[5] for b in bars[-12:])
        dv = (sides[0] + sides[1]) / v if v else None
        key = "PRIMED:" + ds
        if dv is None or dv > THIN or a_chg > 0.91 or b_chg > 0.90:
            continue
        if now - last_alert.get(key, (0, 0))[0] < 2 * 3600:
            continue
        last_alert[key] = (time.time(), 0)
        c = bars[-1][4]
        alerts.send(dict(time=bars[-1][0], tier="PRIMED", delta=ds, binance=bs, price=c, vol_ratio=0.0,
                         ret15=c / bars[-4][4] - 1, oi30=None, buy=None, ret24=None,
                         day_qv=sum(b[5] for b in bars) * 24 / len(bars), flow_rank=ranks[bs],
                         depth_vol=dv), beep=beep)


def scan(universe, last_alert, min_rank, workers, beep, fut_heavy_only=False, flow_only=False):
    bar_open = int(time.time()) // 300 * 300 - 300
    try:
        tick = {t["symbol"]: t for t in feeds.get(feeds.DELTA, "/tickers",
                                                   contract_types="perpetual_futures")["result"]}
    except Exception:
        tick = {}
    hits, errors = [], 0
    with ThreadPoolExecutor(workers) as pool:
        futs = [(ds, pool.submit(scan_one, ds, bs, info["contract_value"], bar_open))
                for ds, bs, info in universe]
        for ds, fut in futs:
            try:
                r = fut.result()
            except feeds.Banned:
                raise
            except Exception:
                errors += 1
                continue
            if r:
                hits.append(r)
    fired = 0
    for r in sorted(hits, key=lambda r: (-RANK[r["tier"]], -r["vol_ratio"])):
        r["flow_rank"] = FLOW["rank"].get(r["binance"])
        if RANK[r["tier"]] < min_rank or (fut_heavy_only and not r.get("fut_heavy")):
            continue
        # Backtest: WATCH/EARLY on watchlist coins made money in both halves; elsewhere EARLY lost
        # in both, and CONFIRMED lost everywhere (it is chasing).
        if flow_only and (r["flow_rank"] is None or r["tier"] == "CONFIRMED"):
            continue
        prev = last_alert.get(r["delta"])
        if prev and r["time"] - prev[0] < COOLDOWN_S and RANK[r["tier"]] <= prev[1]:
            continue
        last_alert[r["delta"]] = (r["time"], RANK[r["tier"]])
        t = tick.get(r["delta"], {})
        r["delta_mark"] = float(t["mark_price"]) if t.get("mark_price") else None
        r["delta_funding"] = t.get("funding_rate")
        alerts.send(r, beep=beep)
        fired += 1
    return fired, len(hits), errors


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--min-tier", choices=list(RANK), default="WATCH")
    ap.add_argument("--workers", type=int, default=3 if feeds.SHARED_EGRESS else 6)
    ap.add_argument("--quiet", action="store_true", help="no beep")
    ap.add_argument("--fut-heavy-only", action="store_true",
                    help="only alert when futures volume >= 10x spot (or no spot market)")
    ap.add_argument("--flow-only", action="store_true",
                    help="only WATCH/EARLY alerts on coins in the hourly top-20 watchlist")
    ap.add_argument("--flow-model", choices=["v2", "v1", "v3"], default="v2",
                    help="v2: 180-day trained blast model (default); v1: the 30-day percentile list; "
                         "v3: the priority list written by tracker.py --loop")
    a = ap.parse_args()
    FLOW["model"] = a.flow_model
    universe, loaded, last_alert = [], 0, {}
    while True:
        if time.time() - loaded > 3600:
            universe, loaded = feeds.universe(), time.time()
            print(f"universe: {len(universe)} Delta perps, "
                  f"{sum(1 for u in universe if u[1])} read from Binance", file=sys.stderr)
            if a.flow_only and not FLOW["T"]:       # never scan --flow-only without a list
                T = int(time.time()) // 3600 * 3600
                FLOW["rank"], FLOW["T"] = build_flow(universe, T), T
                print(f"watchlist ({FLOW['model']}): " + " ".join(
                    f"{k}.{s.replace('USDT', '')}" for s, k in sorted(FLOW["rank"].items(), key=lambda x: x[1])),
                    file=sys.stderr)
            if not FLOW.get("thread") and not a.once:
                FLOW["thread"] = threading.Thread(target=refresh_flow, args=(universe,), daemon=True)
                FLOW["thread"].start()
        t0 = time.time()
        try:
            fired, hits, errors = scan(universe, last_alert, RANK[a.min_tier], a.workers, not a.quiet,
                                       a.fut_heavy_only, a.flow_only)
        except feeds.Banned as e:
            print(e, file=sys.stderr)
            return 1
        if FLOW["rank"]:
            try:
                primed(universe, last_alert, not a.quiet)
            except feeds.Banned as e:
                print(e, file=sys.stderr)
                return 1
        stamp = time.strftime("%H:%M:%S")
        print(f"{stamp} scanned {len(universe)} in {time.time() - t0:.0f}s: "
              f"{fired} alerts, {hits} raw hits, {errors} errors"
              + (f" | http {feeds.STATS}" if feeds.SHARED_EGRESS else ""), file=sys.stderr)
        if a.once:
            return 0
        time.sleep(300 - time.time() % 300 + 8)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        pass
