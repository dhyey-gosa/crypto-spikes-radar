"""Live tracker (v3 model) for Delta Exchange India. Needs numpy and pandas.

    python radar/tracker.py                  # one pass: the state of every Delta coin
    python radar/tracker.py --loop           # every hour
    python radar/tracker.py --loop --triggers    # also paper-trade 5-minute triggers on hot coins

What a year of out-of-sample testing supports (docs/RESEARCH.md, studies 14-16):

  * The v3 model is good at WHERE the next big move will be. 58% of HOT coin-hours moved 15% or
    more within 24h (33% up, 31% down), against 8% for coins that were not hot.
  * It does not know the DIRECTION well enough to trade blind, and neither did any rule tested:
    buying the top picks, the old checklist, shorting the dump-leaning ones, or following 5-minute
    breakouts all came out near zero or negative after Delta's fees over 11 months.

So this is an attention tool, not a signal service. Every hour each Delta coin is one of:

    HOT    a big move is likely in the next 24h (top 10% of pump + dump odds), with the lean:
           PUMP, DUMP or TWO-WAY. Watch these; decide the direction yourself.
    CHOP   blasted in the last 14 days and not hot now: ignore, even on the movers list
    QUIET  nothing

Coins too thin to trade on Delta are flagged. --triggers adds a 5-minute pass that paper-trades
range breaks on hot coins at Delta's prices, to keep an honest forward record of that rule (it lost
money in the backtest; nothing here is a recommendation to trade it).
    cache/priority.json        hot coins (also read by scanner.py --flow-model v3)
    logs/tracker.csv           every hot coin, every hour
    logs/paper_trades.csv      closed paper trades from --triggers
"""
import argparse
import csv
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

import alerts
import feeds
import hist
import lab
import venues

H = 3600
ROOT = lab.ROOT
LOGS = os.path.join(ROOT, "logs")
PRIORITY = os.path.join(ROOT, "cache", "priority.json")
OPEN = os.path.join(LOGS, "paper_open.json")
TRADES = os.path.join(LOGS, "paper_trades.csv")
MIN_TURNOVER = 150_000          # Delta 24h USD volume below this: too thin to trade
MAX_SPREAD = 0.006              # Delta bid-ask spread above this: skip
FEES = 2 * 0.0005 * 1.18        # Delta taker fee both ways + 18% GST
# Paper-trade exit for --triggers (lengths in 5-minute bars). In radar/trigger.py this rule LOST about
# 0.4% per trade over a year; it is logged forward only to keep checking.
EXIT = dict(sl=0.04, tp=0.12, hz=48)
EXIT_TEXT = "target +12%, out after 4h"
SIDES = (1, -1)                 # paper trades: 1 = long on breakout, -1 = short on breakdown


def exit_step(pos, o, h, l, c, pol):
    """Advance one hourly bar. pos: entry, peak (best price so far), stop, hours, side (1 long, -1 short).
    Returns the exit price or None. Same rules as lab_report.simulate: stop first, a gap fills at the open."""
    e, side = pos["entry"], pos.get("side", 1)
    adverse, favour = (l, h) if side == 1 else (h, l)
    pos["hours"] += 1
    if side * (o - pos["stop"]) <= 0:
        return o
    if side * (adverse - pos["stop"]) <= 0:
        return pos["stop"]
    if pol.get("tp") and side * (favour - e * (1 + side * pol["tp"])) >= 0:
        return e * (1 + side * pol["tp"])
    pos["peak"] = max(pos["peak"], favour) if side == 1 else min(pos["peak"], favour)
    run_up = side * (pos["peak"] / e - 1)
    if pol.get("be") and run_up >= pol["be"]:
        pos["stop"] = max(pos["stop"], e) if side == 1 else min(pos["stop"], e)
    if pol.get("trail") and run_up >= pol.get("arm", 0.0):
        lvl = pos["peak"] * (1 - side * pol["trail"])
        pos["stop"] = max(pos["stop"], lvl) if side == 1 else min(pos["stop"], lvl)
    return c if pos["hours"] >= pol["hz"] else None


def update_history(syms, workers=12):
    venues.listings()
    if feeds.SHARED_EGRESS:
        workers = 3
    with ThreadPoolExecutor(workers) as pool:
        for f in [pool.submit(hist.update_one, s) for s in syms]:
            try:
                f.result()
            except feeds.Banned:
                raise
            except Exception:
                pass


def live_rows(spec, back=12):
    """Features at the last closed hour and `back` hours earlier -> (syms, X_now, X_before, T)."""
    pan = lab.load_panel(hist.HIST)
    T = int(time.time()) // H * H
    i = (T - pan["t0"]) // H - 1
    n = pan["P"]["c"].shape[0]
    if i >= n:                                            # nothing fetched for the latest hour yet
        i = n - 1
    want = list(spec["feats"])
    got = {}
    for name, arr in lab.features(pan):
        if name in want:
            a = np.asarray(arr, np.float32)
            got[name] = (a[i], a[i - back])
    X = np.stack([got[f][0] for f in want], axis=1)
    Xb = np.stack([got[f][1] for f in want], axis=1)
    X[~np.isfinite(X)] = np.nan
    Xb[~np.isfinite(Xb)] = np.nan
    ok = ~np.isnan(pan["P"]["c"][i])
    return [s for s, k in zip(pan["syms"], ok) if k], X[ok], Xb[ok], pan["t0"] + (i + 1) * H


def delta_book():
    """{binance symbol: dict(delta symbol, bid, ask, mark, spread, 24h turnover)} from one tickers call."""
    out = {}
    for dsym, bsym, t in feeds.universe():
        if not bsym:
            continue
        q = t.get("quotes") or {}
        try:
            bid, ask = float(q.get("best_bid") or 0), float(q.get("best_ask") or 0)
            mark = float(t.get("mark_price") or 0)
        except (TypeError, ValueError):
            continue
        out[bsym] = dict(delta=dsym, bid=bid, ask=ask, mark=mark,
                         spread=(ask / bid - 1) if bid > 0 and ask > 0 else np.nan,
                         turnover=float(t.get("turnover_usd") or 0))
    return out


def paper_open(sym, b, side, now, why):
    """Open a paper trade at Delta's ask (long) or bid (short)."""
    os.makedirs(LOGS, exist_ok=True)
    pos = json.load(open(OPEN)) if os.path.exists(OPEN) else {}
    px = b["ask"] if side == 1 else b["bid"]
    if sym in pos or not px:
        return None
    pos[sym] = dict(delta=b["delta"], side=side, t=now, last=now // 300 * 300 - 1, entry=px, peak=px,
                    stop=px * (1 - side * EXIT["sl"]), hours=0, why=why)
    with open(OPEN, "w") as fh:
        json.dump(pos, fh)
    return pos[sym]


def paper_advance(now):
    """Run open paper trades forward on Delta's own 5-minute candles; log the ones that exit."""
    if not os.path.exists(OPEN):
        return {}, []
    pos, closed = json.load(open(OPEN)), []
    for sym, p in list(pos.items()):
        rows = feeds.get(feeds.DELTA, "/history/candles", symbol=p["delta"], resolution="5m",
                         start=p["last"] + 1, end=now)["result"]
        for r in sorted(rows, key=lambda r: r["time"]):
            if r["time"] <= p["last"] or r["time"] + 300 > now:
                continue
            p["last"] = r["time"]
            px = exit_step(p, r["open"], r["high"], r["low"], r["close"], EXIT)   # p["hours"] counts 5m bars
            if px is not None:
                closed.append(dict(coin=p["delta"], side="long" if p["side"] == 1 else "short",
                                   opened=time.strftime("%Y-%m-%d %H:%M", time.localtime(p["t"])),
                                   closed=time.strftime("%Y-%m-%d %H:%M", time.localtime(r["time"] + 300)),
                                   entry=p["entry"], exit=round(px, 8), minutes=p["hours"] * 5,
                                   ret=round(p["side"] * (px / p["entry"] - 1) - FEES, 4), why=p["why"]))
                del pos[sym]
                break
    with open(OPEN, "w") as fh:
        json.dump(pos, fh)
    if closed:
        new = not os.path.exists(TRADES)
        with open(TRADES, "a", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(closed[0]))
            if new:
                w.writeheader()
            w.writerows(closed)
    return pos, closed


def hourly(spec, quiet=False):
    """Model pass: state of every Delta coin. Returns the rows (hot first)."""
    uni = feeds.universe()
    update_history(sorted({b for _, b, _ in uni if b}))
    syms, X, Xb, T = live_rows(spec)
    p, pb = lab.score(spec, X), lab.score(spec, Xb)
    f = {n: X[:, k] for k, n in enumerate(spec["feats"])}
    book = delta_book()
    t_hot = spec["tiers_hot"]["0.1000"]
    rows = []
    for k, s in enumerate(syms):
        b = book.get(s)
        if not b:
            continue
        up, dn, hs = float(p["up24"][k]), float(p["dn24"][k]), float(f["hrs_since_rally"][k])
        hot = up + dn
        thin = b["turnover"] < MIN_TURNOVER or not (b["spread"] < MAX_SPREAD)
        state = "HOT" if hot >= t_hot else "CHOP" if hs < 14 * 24 else "QUIET"
        lean = "PUMP" if up > 1.5 * dn else "DUMP" if dn > 1.5 * up else "TWO-WAY"
        rows.append(dict(sym=s, delta=b["delta"], state=state, lean=lean, hot=hot, up24=up, dn24=dn,
                         up4=float(p["up4"][k]), dn4=float(p["dn4"][k]),
                         rising=bool(hot > 2 * float(pb["up24"][k] + pb["dn24"][k])),
                         ret24=float(f["ret24"][k]), hrs_since=hs, thin=thin, turnover=b["turnover"],
                         spread=b["spread"], ask=b["ask"], bid=b["bid"]))
    rows.sort(key=lambda r: -r["hot"])
    hot_rows = [r for r in rows if r["state"] == "HOT"]
    os.makedirs(os.path.dirname(PRIORITY), exist_ok=True)
    with open(PRIORITY, "w") as fh:
        json.dump({"T": T, "rank": {r["sym"]: k + 1 for k, r in enumerate(hot_rows)}}, fh)
    os.makedirs(LOGS, exist_ok=True)
    if hot_rows:
        log = os.path.join(LOGS, "tracker.csv")
        new = not os.path.exists(log)
        with open(log, "a", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=["time"] + list(hot_rows[0]))
            if new:
                w.writeheader()
            for r in hot_rows:
                w.writerow(dict(r, time=time.strftime("%Y-%m-%d %H:%M", time.localtime(T))))
    if quiet:
        return rows
    n = {s: sum(r["state"] == s for r in rows) for s in ("HOT", "CHOP", "QUIET")}
    print(f"\n{time.strftime('%Y-%m-%d %H:%M', time.localtime(T))} IST | {len(rows)} Delta coins | "
          + "  ".join(f"{k} {v}" for k, v in n.items())
          + f" | tradable on Delta now: {sum(not r['thin'] for r in rows)}")
    print(f"\nHOT: in the test, 58% of these moved 15% or more within 24h (33% up, 31% down). Direction is your call.")
    print(f"  {'coin':14} {'lean':8} {'pump 24h':>8} {'dump 24h':>8} {'24h':>7} {'Delta vol':>10} {'spread':>7}  notes")
    for r in hot_rows:
        notes = (["RISING"] if r["rising"] else []) + (
            ["blasted <48h ago"] if r["hrs_since"] < 48 else [f"blast {r['hrs_since'] / 24:.0f}d ago"] if r["hrs_since"] < 336 else ["first move"])
        if r["thin"]:
            notes.append("THIN ON DELTA: skip")
        print(f"  {r['delta']:14} {r['lean']:8} {r['up24']:8.1%} {r['dn24']:8.1%} {r['ret24']:+7.1%} "
              f"${r['turnover'] / 1e6:8.2f}M {r['spread']:7.2%}  {', '.join(notes)}")
    chop = [r["delta"].replace("USD", "") for r in rows if r["state"] == "CHOP"]
    print(f"\nCHOP, ignore ({len(chop)}): " + " ".join(chop[:45]))
    return rows


def five_minute(rows, capital, risk):
    """Trigger pass on hot, Delta-liquid coins: 24h-range break on a volume surge (trigger.triggers)."""
    import trigger
    now = int(time.time())
    book = delta_book()
    for r in [r for r in rows if r["state"] == "HOT"]:
        b = book.get(r["sym"])
        if not b or b["turnover"] < MIN_TURNOVER or not (b["spread"] < MAX_SPREAD):
            continue
        j = feeds.get(feeds.BINANCE, "/fapi/v1/klines", symbol=r["sym"], interval="5m", limit=600)
        j = [k for k in j if k[6] // 1000 < now]                  # closed bars only
        z = {k: np.array([float(x[i]) for x in j]) for k, i in (("o", 1), ("h", 2), ("l", 3), ("c", 4), ("qv", 7), ("buy", 10))}
        lg, sh = trigger.triggers(z)
        side = 1 if lg[-1] else -1 if sh[-1] else 0
        if not side or side not in SIDES:
            continue
        pos = paper_open(r["sym"], b, side, now, f"{r['lean']} hot {r['hot']:.2f}")
        if pos is None:
            continue                                               # already in this coin
        px, stop = pos["entry"], pos["stop"]
        size = min(capital * risk / EXIT["sl"], b["turnover"] * 0.002)
        msg = (f"PAPER {'LONG' if side == 1 else 'SHORT'} {r['delta']} range break at {px:.6g} | stop {stop:.6g} "
               f"({EXIT['sl']:.0%}) | {EXIT_TEXT} | size at {risk:.1%} risk: {size:,.0f} | "
               f"model: pump {r['up24']:.0%} dump {r['dn24']:.0%}")
        print(time.strftime("%H:%M:%S"), msg, flush=True)
        alerts._beep("EARLY")
        alerts._telegram(msg)
    pos, closed = paper_advance(now)
    for c in closed:
        print(f"{time.strftime('%H:%M:%S')} CLOSED PAPER {c['side'].upper()} {c['coin']} {c['ret']:+.1%} after {c['minutes']} min", flush=True)
    return pos


def record():
    if os.path.exists(TRADES):
        rs = [float(r["ret"]) for r in csv.DictReader(open(TRADES))]
        if rs:
            print(f"paper record: {len(rs)} trades, {sum(x > 0 for x in rs)} winners, sum {sum(rs):+.1%}, "
                  f"avg {sum(rs) / len(rs):+.2%}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--loop", action="store_true")
    ap.add_argument("--triggers", action="store_true", help="paper-trade 5-minute range breaks on hot coins")
    ap.add_argument("--capital", type=float, default=1000.0)
    ap.add_argument("--risk", type=float, default=0.005, help="fraction of capital lost if the stop is hit")
    a = ap.parse_args()
    spec = lab.load_model()
    rows, last_T = [], 0
    while True:
        try:
            T = int(time.time()) // H * H
            if T != last_T and (time.time() - T > 75 or not rows):       # bars close at :30 IST
                rows, last_T = hourly(spec), T
                record()
            pos = five_minute(rows, a.capital, a.risk) if a.triggers else {}
            if not a.loop and pos:
                print("open paper trades: " + "  ".join(f"{v['delta']} {'long' if v['side'] == 1 else 'short'} stop {v['stop']:.6g}" for v in pos.values()))
        except feeds.Banned:
            raise
        except Exception as e:
            if not a.loop:
                raise
            print(f"{time.strftime('%H:%M:%S')} tracker pass failed: {e}", file=sys.stderr, flush=True)
        if not a.loop:
            break
        step = 300 if a.triggers else 3600                         # just after each bar closes
        time.sleep(max(5, step - time.time() % step + (8 if a.triggers else 80)))


if __name__ == "__main__":
    main()
