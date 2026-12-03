"""Delta Exchange India's own hourly candles, so trades are tested at the prices and volumes you
actually get there (signals still come from Binance, where the volume is).

    python radar/delta_hist.py [days]     # default 730 -> cache/delta_hist/<BINANCE_SYMBOL>.json

Each file: bars {open time: [open, high, low, close, volume in USD]} of the last traded price, plus
the Delta symbol, contract value, launch time and fee rates.
"""
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import feeds

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR = os.path.join(ROOT, "cache", "delta_hist")
H = 3600


def candles(symbol, start, end):
    out, b = {}, end
    while b > start:
        a = max(start, b - 4000 * H)
        rows = feeds.get(feeds.DELTA, "/history/candles", symbol=symbol, resolution="1h", start=a, end=b)["result"]
        for r in rows:
            out[r["time"]] = [r["open"], r["high"], r["low"], r["close"], r.get("volume") or 0.0]
        if not rows:
            break
        b = a
    return out


def fetch(dsym, bsym, prod, start, end):
    cv = float(prod.get("contract_value") or 1)
    bars = candles(dsym, start, end)
    for v in bars.values():
        v[4] = v[4] * cv * v[3]                      # contracts -> USD
    data = dict(delta=dsym, contract_value=cv, launch=prod.get("launch_time"),
                taker=float(prod.get("taker_commission_rate") or 0.0005),
                maker=float(prod.get("maker_commission_rate") or 0.0002), bars=bars)
    tmp = os.path.join(DIR, bsym + ".json.tmp")
    with open(tmp, "w") as fh:
        json.dump(data, fh)
    os.replace(tmp, os.path.join(DIR, bsym + ".json"))
    return len(bars)


def main():
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 730
    os.makedirs(DIR, exist_ok=True)
    end = int(time.time()) // H * H
    prods = {p["symbol"]: p for p in feeds.get(feeds.DELTA, "/products", contract_types="perpetual_futures")["result"]}
    todo = [(d, b) for d, b, _ in feeds.universe() if b]
    n = 0
    with ThreadPoolExecutor(6) as pool:
        futs = [(b, pool.submit(fetch, d, b, prods.get(d, {}), end - days * 86400, end)) for d, b in todo]
        for b, f in futs:
            try:
                n += f.result() > 0
            except Exception as e:
                print(f"  {b}: {e}", file=sys.stderr)
    print(f"done: {n} of {len(todo)} Delta coins")


if __name__ == "__main__":
    main()
