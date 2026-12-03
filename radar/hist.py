"""180 days of HOURLY history per coin, for training the blast model (edge2.py).

    python hist.py [days]       # default 180; cached in cache/hist/<SYM>.json, rerun retries failures

Per coin: Binance futures 1h candles (OHLC, quote volume, taker buy), Bybit open interest 1h,
Binance funding, hourly futures volume on Bybit and Bitget, hourly spot volume on Binance, Bybit,
Bitget. Plus Delta sector tags. Public endpoints only.
"""
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import feeds
import venues

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # repo root
HIST = os.environ.get("HIST_DIR") or os.path.join(ROOT, "cache", "hist")
H = 3600
SKIP_BITGET = os.environ.get("HIST_SKIP_BITGET") == "1"   # 200 bars a page: half of all requests on long histories


def _pages_forward(fetch, start, end, step_hours):
    """Call fetch(a, b) over [start, end) in windows of step_hours; merge dicts."""
    out, a = {}, start
    while a < end:
        b = min(end, a + step_hours * H)
        out.update(fetch(a, b))
        a = b
    return out


def binance_fut(sym, start, end):
    def f(a, b):
        j = feeds.get(feeds.BINANCE, "/fapi/v1/klines", symbol=sym, interval="1h",
                      startTime=a * 1000, endTime=b * 1000 - 1, limit=1000)
        return {k[0] // 1000: [float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[7]), float(k[10])]
                for k in j if k[6] // 1000 < time.time()}
    return _pages_forward(f, start, end, 1000)


def binance_spot_qv(sym, start, end):
    def f(a, b):
        j = venues._get(venues.SPOT, "/api/v3/klines", symbol=sym, interval="1h",
                        startTime=a * 1000, endTime=b * 1000 - 1, limit=1000)
        return {k[0] // 1000: float(k[7]) for k in (j or [])}
    return _pages_forward(f, start, end, 1000)


def bybit_qv(category, sym, start, end):
    def f(a, b):
        j = venues._get(venues.BYBIT, "/v5/market/kline", category=category, symbol=sym, interval="60",
                        start=a * 1000, end=b * 1000 - 1, limit=1000)
        if not j or j.get("retCode"):
            return {}
        return {int(k[0]) // 1000: float(k[6]) for k in j["result"]["list"]}
    return _pages_forward(f, start, end, 1000)


def bitget_qv(kind, sym, start, end):
    path = "/api/v2/spot/market/history-candles" if kind == "spot" else "/api/v2/mix/market/history-candles"
    extra = {"granularity": "1h"} if kind == "spot" else {"granularity": "1H", "productType": "usdt-futures"}

    def f(a, b):
        j = venues._get(venues.BITGET, path, symbol=sym, endTime=b * 1000, limit=200, **extra)
        return {int(k[0]) // 1000: float(k[6]) for k in ((j or {}).get("data") or []) if a <= int(k[0]) // 1000 < b}
    return _pages_forward(f, start, end, 200)


def bybit_oi(sym, start, end):
    def f(a, b):
        j = venues._get(venues.BYBIT, "/v5/market/open-interest", category="linear", symbol=sym,
                        intervalTime="1h", startTime=a * 1000, endTime=b * 1000, limit=200)
        if not j or j.get("retCode"):
            return {}
        return {int(r["timestamp"]) // 1000: float(r["openInterest"]) for r in j["result"]["list"]}
    return _pages_forward(f, start, end, 199)


def funding(sym, start, end):
    out, a = [], start * 1000
    while a < end * 1000:
        j = venues._get(feeds.BINANCE, "/fapi/v1/fundingRate", symbol=sym, startTime=a, endTime=end * 1000, limit=1000)
        if not j:
            break
        out += [[r["fundingTime"] // 1000, float(r["fundingRate"])] for r in j]
        if len(j) < 1000:
            break
        a = j[-1]["fundingTime"] + 1
    return out


def fetch_one(sym, start, end):
    path = os.path.join(HIST, sym + ".json")
    if os.path.exists(path):
        return
    fut = binance_fut(sym, start, end)
    if not fut:
        return
    first = min(fut)                                   # don't page through time before listing
    n = venues.names(sym)
    data = {
        "names": n,
        "bars": fut,
        "oi_bybit": bybit_oi(n["bybit_linear"], first, end) if n["bybit_linear"] else {},
        "funding": funding(sym, first, end),
        "fut_bybit": bybit_qv("linear", n["bybit_linear"], first, end) if n["bybit_linear"] else {},
        "fut_bitget": bitget_qv("fut", n["bitget_fut"], first, end) if n["bitget_fut"] and not SKIP_BITGET else {},
        "spot_binance": binance_spot_qv(n["binance_spot"], first, end) if n["binance_spot"] else {},
        "spot_bybit": bybit_qv("spot", n["bybit_spot"], first, end) if n["bybit_spot"] else {},
        "spot_bitget": bitget_qv("spot", n["bitget_spot"], first, end) if n["bitget_spot"] and not SKIP_BITGET else {},
    }
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(data, fh)
    os.replace(tmp, path)


def update_one(sym, days=180):
    """Append the hours since the cached file ends (or fetch it fresh). Returns the file path."""
    path = os.path.join(HIST, sym + ".json")
    end = int(time.time()) // H * H
    if not os.path.exists(path):
        fetch_one(sym, end - days * 86400, end)
        return path
    with open(path) as fh:
        x = json.load(fh)
    last = max(int(t) for t in x["bars"]) + H
    if last >= end:
        return path
    start = last - 2 * H                                  # small overlap re-fetches late corrections
    n = x["names"]
    x["bars"].update({str(k): v for k, v in binance_fut(sym, start, end).items()})
    for key, fn, name in (("oi_bybit", bybit_oi, "bybit_linear"),
                          ("fut_bybit", lambda s, a, b: bybit_qv("linear", s, a, b), "bybit_linear"),
                          ("fut_bitget", lambda s, a, b: bitget_qv("fut", s, a, b), "bitget_fut"),
                          ("spot_binance", binance_spot_qv, "binance_spot"),
                          ("spot_bybit", lambda s, a, b: bybit_qv("spot", s, a, b), "bybit_spot"),
                          ("spot_bitget", lambda s, a, b: bitget_qv("spot", s, a, b), "bitget_spot")):
        if n.get(name):
            x.setdefault(key, {}).update({str(k): v for k, v in fn(n[name], start, end).items()})
    have = {r[0] for r in x.get("funding", [])}
    x["funding"] = sorted(x.get("funding", []) + [r for r in funding(sym, start - 86400, end) if r[0] not in have])
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(x, fh)
    os.replace(tmp, path)
    return path


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    days = int(args[0]) if args else 180
    os.makedirs(HIST, exist_ok=True)
    end = int(time.time()) // H * H
    start = end - days * 86400
    uni = feeds.universe()
    syms = sorted({b for _, b, _ in uni if b})
    prods = feeds.get(feeds.DELTA, "/products", contract_types="perpetual_futures")["result"]
    tags = {p["symbol"]: (p.get("product_specs") or {}).get("tags", []) for p in prods}
    info = feeds.get(feeds.BINANCE, "/fapi/v1/exchangeInfo")
    onboard = {s["symbol"]: s["onboardDate"] // 1000 for s in info["symbols"] if s.get("onboardDate")}
    meta = {"end": end, "start": start, "tags": {b: tags.get(ds, []) for ds, b, _ in uni if b},
            "onboard": {b: onboard.get(b) for _, b, _ in uni if b}, "delta": syms}
    if "--all" in sys.argv:                            # every Binance USDT perp: more blasts to learn from
        allp = sorted(s["symbol"] for s in info["symbols"] if s.get("contractType") == "PERPETUAL"
                      and s.get("quoteAsset") == "USDT" and s.get("status") == "TRADING")
        meta["onboard"].update({s: onboard.get(s) for s in allp})
        for s in allp:
            meta["tags"].setdefault(s, [])
        syms = sorted(set(syms) | set(allp))
    with open(os.path.join(HIST, "_meta.json"), "w") as fh:
        json.dump(meta, fh)
    venues.listings()
    ok = fail = 0
    with ThreadPoolExecutor(int(os.environ.get("HIST_WORKERS", "16"))) as pool:
        futs = [(s, pool.submit(fetch_one, s, start, end)) for s in syms]
        for k, (s, fut) in enumerate(futs, 1):
            try:
                fut.result()
                ok += 1
            except feeds.Banned:
                raise
            except Exception as e:
                fail += 1
                print(f"  {s}: {e}", file=sys.stderr)
            if k % 20 == 0:
                print(f"  {k}/{len(syms)}", file=sys.stderr, flush=True)
    print(f"done: {ok} ok, {fail} failed (rerun to retry)")


if __name__ == "__main__":
    main()
