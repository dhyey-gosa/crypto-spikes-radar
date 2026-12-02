"""Public market data only. No API keys, no accounts, no orders. Standard library only."""
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

DELTA = "https://api.india.delta.exchange/v2"
BINANCE = "https://fapi.binance.com"
BAR_S = 300
_WEIGHT_CAP = 1800
SHARED_EGRESS = os.environ.get("RENDER") == "true" or os.environ.get("SHARED_EGRESS") == "1"
_pause_until = 0.0
_lock = threading.Lock()


class Banned(RuntimeError):
    pass


def _pause(seconds):
    global _pause_until
    with _lock:
        _pause_until = max(_pause_until, time.time() + seconds)


STATS = {}     # "binance 418" -> count, for logging on shared hosts


def _count(key):
    STATS[key] = STATS.get(key, 0) + 1


def get(base, path, tries=4, **params):
    url = base + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"User-Agent": "spikescan", "Accept": "application/json"})
    binance = "binance" in base
    if SHARED_EGRESS and binance:
        tries += 4                       # a retry usually leaves from another egress IP
    for attempt in range(tries):
        wait = _pause_until - time.time()
        if wait > 0:
            time.sleep(wait)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                used = r.headers.get("X-MBX-USED-WEIGHT-1M")
                # Weight is per IP. On shared egress the header counts other tenants and the next
                # request may use another IP, so a global pause only stalls us.
                if used and int(used) > _WEIGHT_CAP and not SHARED_EGRESS:
                    _pause(61 - time.time() % 60)
                if binance:
                    _count("binance ok")
                return json.load(r)
        except urllib.error.HTTPError as e:
            _count(f"{'binance' if binance else 'other'} {e.code}")
            if e.code == 418:
                # On shared-egress hosts (Render) some outbound IPs are banned by other tenants' bots;
                # a fresh connection can leave from a clean IP. On a home IP a 418 is ours: stop.
                if not SHARED_EGRESS:
                    raise Banned("Binance temporarily banned this IP. Stop and wait before retrying.")
                if attempt == tries - 1:
                    raise RuntimeError("Binance 418 from a shared egress IP: " + path)
                time.sleep(0.5 + attempt)
                continue
            if e.code == 429 and binance and SHARED_EGRESS:
                time.sleep(1 + attempt)
            elif e.code == 429 and binance:
                _pause(int(e.headers.get("Retry-After") or 60))   # Binance weight is per IP
            elif e.code == 429:
                time.sleep(2 + 2 ** attempt)                      # other venues: back off this call only
            elif e.code < 500 or attempt == tries - 1:
                raise
            else:
                time.sleep(2 ** attempt)
        except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError):
            if attempt == tries - 1:
                raise
            time.sleep(2 ** attempt)
    raise RuntimeError("gave up on " + path)


def universe(include_tradfi=False):
    """Delta India perpetuals -> (delta_symbol, binance_symbol or None, info).

    info is Delta's ticker plus 'contract_value' (underlying units per contract).
    Tokenized stocks and other 'tradfi' perps trade in market hours only, which breaks a 24h
    volume baseline, so they are left out unless include_tradfi is set.
    """
    tickers = get(DELTA, "/tickers", contract_types="perpetual_futures")["result"]
    products = {p["symbol"]: p for p in
                get(DELTA, "/products", contract_types="perpetual_futures")["result"]}
    info = get(BINANCE, "/fapi/v1/exchangeInfo")
    live = {s["symbol"] for s in info["symbols"]
            if s["status"] == "TRADING" and s.get("underlyingType") == "COIN"}
    out = []
    for t in tickers:
        sym = t["symbol"]
        p = products.get(sym, {})
        if p.get("state", "live") != "live":
            continue
        if (p.get("product_specs") or {}).get("top_tag") == "tradfi" and not include_tradfi:
            continue
        coin = sym[:-3] if sym.endswith("USD") else sym
        match = next((c for c in (coin + "USDT", "1000" + coin + "USDT") if c in live), None)
        out.append((sym, match, dict(t, contract_value=float(p.get("contract_value") or 1))))
    return out


def _bar(k):
    return [k[0] // 1000, float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[7]),
            float(k[10])]


def binance_bars(symbol, limit=499, end_s=None):
    """Closed 5m bars [open_time_s, o, h, l, c, quote_volume, taker_buy_quote_volume]."""
    params = dict(symbol=symbol, interval="5m", limit=limit)
    if end_s is not None:
        params["endTime"] = end_s * 1000
    now = time.time()
    return [_bar(k) for k in get(BINANCE, "/fapi/v1/klines", **params) if k[6] / 1000 < now]


def binance_history(symbol, start_s, end_s):
    """Closed 5m bars from start_s to end_s, paged 1000 at a time (weight 5 per page)."""
    out, cursor, now = [], start_s * 1000, time.time()
    while cursor < end_s * 1000:
        rows = get(BINANCE, "/fapi/v1/klines", symbol=symbol, interval="5m", limit=1000,
                   startTime=cursor, endTime=end_s * 1000)
        if not rows:
            break
        out += [_bar(k) for k in rows if k[6] / 1000 < now]
        cursor = rows[-1][0] + BAR_S * 1000
    return out


def binance_open_interest(symbol, end_s=None, limit=7):
    params = dict(symbol=symbol, period="5m", limit=limit)
    if end_s is not None:
        params["endTime"] = end_s * 1000
    rows = get(BINANCE, "/futures/data/openInterestHist", **params)
    return [float(r["sumOpenInterest"]) for r in rows]


def binance_oi_history(symbol, start_s, end_s):
    """{bar_open_time_s: open_interest}. Binance keeps only the last 30 days."""
    # Binance returns the newest 500 samples in a range, so page backwards from the end.
    out, start, cursor = {}, max(start_s, int(time.time()) - 29 * 86400) * 1000, end_s * 1000
    while cursor > start:
        rows = get(BINANCE, "/futures/data/openInterestHist", symbol=symbol, period="5m",
                   limit=500, startTime=start, endTime=cursor)
        if not rows:
            break
        # A sample stamped t is the open interest at t, i.e. at the close of the bar opening t-300.
        for r in rows:
            out[r["timestamp"] // 1000 - BAR_S] = float(r["sumOpenInterest"])
        first = min(r["timestamp"] for r in rows)
        if first - BAR_S * 1000 >= cursor:
            break
        cursor = first - BAR_S * 1000
    return out


def binance_depth_1pct(symbol):
    """USD notional resting within +-1% of mid on the Binance futures book (same definition as the
    data.binance.vision bookDepth archive used in orderflow.py). Weight 10."""
    s = binance_depth_sides(symbol)
    return s[0] + s[1] if s else None


def binance_depth_sides(symbol):
    """(ask notional within +1%, bid notional within -1%)."""
    j = get(BINANCE, "/fapi/v1/depth", symbol=symbol, limit=500)
    bids = [(float(p), float(q)) for p, q in j["bids"]]
    asks = [(float(p), float(q)) for p, q in j["asks"]]
    if not bids or not asks:
        return None
    mid = (bids[0][0] + asks[0][0]) / 2
    ask1 = sum(p * q for p, q in asks if p <= mid * 1.01)
    bid1 = sum(p * q for p, q in bids if p >= mid * 0.99)
    return ask1, bid1


def delta_bars(symbol, limit=499, contract_value=1.0):
    now = int(time.time())
    rows = get(DELTA, "/history/candles", resolution="5m", symbol=symbol,
               start=now - limit * BAR_S, end=now)["result"]
    # Delta volume is in contracts: contracts * contract_value * price = USD volume.
    bars = [[r["time"], float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"]),
             float(r["volume"] or 0) * contract_value * float(r["close"])]
            for r in rows if r["time"] + BAR_S <= now]
    return sorted(bars)


def delta_open_interest(symbol, limit=7):
    now = int(time.time())
    rows = get(DELTA, "/history/candles", resolution="5m", symbol="OI:" + symbol,
               start=now - (limit + 2) * BAR_S, end=now)["result"]
    rows = sorted((r for r in rows if r["time"] + BAR_S <= now), key=lambda r: r["time"])
    return [float(r["close"]) for r in rows][-limit:]
