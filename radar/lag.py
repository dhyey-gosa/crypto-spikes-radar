"""Does Delta Exchange's price lag Binance when a coin jumps? If it does, Binance tells you the
direction a moment before Delta moves.

    python radar/lag.py [minutes] [coins]      # default 12 minutes, 15 busiest Delta coins

Listens to best bid/ask on both exchanges at once (same clock: this machine's receive time). For
every Binance jump of 0.25%+ within one second it measures how long Delta's mid takes to cover half
of it, and how much of the jump was still on offer at Delta's quote after fees.
"""
import bisect
import json
import statistics as st
import sys
import threading
import time

import feeds
from recorder import WS

BINANCE_WS = "wss://fstream.binance.com/{}/stream?streams="
DELTA_WS = "wss://socket.india.delta.exchange"
FEES = 2 * 0.0005 * 1.18


def listen_binance(syms, out, stop, path):
    while not stop.is_set():
        try:
            ws = WS(BINANCE_WS.format(path) + "/".join(s.lower() + "@bookTicker" for s in syms), timeout=30)
            while not stop.is_set():
                d = json.loads(ws.recv()).get("data") or {}
                if "b" in d:
                    out.append((time.time(), d["s"], float(d["b"]), float(d["a"])))
        except Exception:
            time.sleep(1)                                    # reconnect


def listen_delta(dsyms, out, stop):
    while not stop.is_set():
        try:
            ws = WS(DELTA_WS, timeout=30)
            ws._send(1, json.dumps({"type": "subscribe", "payload": {"channels": [{"name": "l1_orderbook", "symbols": dsyms}]}}).encode())
            while not stop.is_set():
                d = json.loads(ws.recv())
                if d.get("type") == "l1_orderbook" and d.get("best_bid") and d.get("best_ask"):
                    out.append((time.time(), d["symbol"], float(d["best_bid"]), float(d["best_ask"])))
        except Exception:
            time.sleep(1)


def main():
    minutes = float(sys.argv[1]) if len(sys.argv) > 1 else 12
    k = int(sys.argv[2]) if len(sys.argv) > 2 else 15
    uni = sorted((u for u in feeds.universe() if u[1]), key=lambda u: -float(u[2].get("turnover_usd") or 0))[:k]
    pair = {b: d for d, b, _ in uni}
    B, D, stop = [], [], threading.Event()
    path = "public"                                       # best bid/ask streams live under /public, trades under /market
    for fn, args in ((listen_binance, (list(pair), B, stop, path)), (listen_delta, (list(pair.values()), D, stop))):
        threading.Thread(target=fn, args=args, daemon=True).start()
    print(f"listening {minutes:g} min to {len(pair)} coins: " + " ".join(d.replace("USD", "") for d in pair.values()), flush=True)
    time.sleep(minutes * 60)
    stop.set()
    print(f"quotes received: Binance {len(B)}, Delta {len(D)}")
    lags, edges, led, n_jump = [], [], 0, 0
    for b, d in pair.items():
        bq = [(t, (x + y) / 2) for t, s, x, y in B if s == b]
        dq = [(t, x, y) for t, s, x, y in D if s == d]
        if len(bq) < 50 or len(dq) < 5:
            continue
        bt, dt_ = [q[0] for q in bq], [q[0] for q in dq]
        last = -1e9
        for i, (t, m) in enumerate(bq):
            j = bisect.bisect_left(bt, t - 1.0)
            jump = m / bq[j][1] - 1
            if abs(jump) < 0.0025 or t - last < 5 or t > bt[-1] - 10:
                continue
            last, s = t, (1 if jump > 0 else -1)
            n_jump += 1
            k0 = bisect.bisect_right(dt_, t - 1.0) - 1
            k1 = bisect.bisect_right(dt_, t) - 1
            if k0 < 0 or k1 < 0:
                continue
            mid = lambda q: (q[1] + q[2]) / 2
            if s * (mid(dq[k1]) / mid(dq[k0]) - 1) >= abs(jump) / 2:
                led += 1                                     # Delta had already moved
                lags.append(0.0)
                continue
            base, lag = mid(dq[k1]), None
            for q in dq[k1 + 1:]:
                if q[0] - t > 10:
                    break
                if s * (mid(q) / base - 1) >= abs(jump) / 2:
                    lag = q[0] - t
                    break
            lags.append(lag if lag is not None else 10.0)
            # what a taker on Delta could still get: Binance's new mid vs Delta's quote at the jump
            px = dq[k1][2] if s == 1 else dq[k1][1]
            edges.append(s * (m / px - 1) - FEES)
    if not lags:
        print(f"Binance jumps of 0.25%+ in 1s: {n_jump}. Not enough to measure; run longer or in a busier hour.")
        return
    lags.sort()
    print(f"Binance jumps of 0.25%+ within 1s: {n_jump}; measured on Delta: {len(lags)}")
    print(f"Delta had already moved (no lag): {led / len(lags):.0%}")
    print(f"lag to cover half the jump: median {st.median(lags):.2f}s; over 0.5s: {sum(x > .5 for x in lags) / len(lags):.0%}; "
          f"over 1s: {sum(x > 1 for x in lags) / len(lags):.0%}; over 3s: {sum(x > 3 for x in lags) / len(lags):.0%}; "
          f"never within 10s: {sum(x >= 10 for x in lags) / len(lags):.0%}")
    if edges:
        print(f"edge left at Delta's quote when Binance jumped, after fees: median {st.median(edges):+.2%}; "
              f"positive in {sum(e > 0 for e in edges) / len(edges):.0%} of {len(edges)} lagging jumps; mean {sum(edges) / len(edges):+.2%}")


if __name__ == "__main__":
    main()
