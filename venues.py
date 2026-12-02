"""Cross-venue context for one coin as of one 5m bar: open interest on Binance, Bybit and Gate,
and futures vs spot volume across Binance, Bybit and Bitget.

Everything is computed from data stamped at or before the bar close, so the backtest and the live
scanner call the same function. Venues that are unreachable or don't list the coin are skipped.
OKX is not used: it does not answer from Indian networks.
"""
import threading
import time
import urllib.error

import feeds

BYBIT = "https://api.bybit.com"
BITGET = "https://api.bitget.com"
GATE = "https://api.gateio.ws"
SPOT = "https://api.binance.com"
H = 3600
FUT_HEAVY = 10.0           # 24h futures volume / spot volume at or above this = futures-driven
_dead = {}                 # host -> unix time until which it is skipped
_lists, _lists_at = {}, 0.0
_lock = threading.Lock()


class Unavailable(RuntimeError):
    """A venue that should have answered did not. Callers must not treat this as 'no data'."""


def _get(base, path, optional=False, **params):
    """GET. None means the venue answered 'no such data' (unknown symbol, range too old).

    A failure (timeout, refused, 429, 5xx) raises Unavailable, so a backtest never caches a
    hole as a fact. optional=True venues (Gate) return None instead and are skipped for 10 min.
    """
    if optional and _dead.get(base, 0) > time.time():
        return None
    try:
        return feeds.get(base, path, tries=3, **params)
    except urllib.error.HTTPError as e:
        if e.code != 429 and e.code < 500:
            return None
        failure = e
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, RuntimeError) as e:
        failure = e
    if optional:
        _dead[base] = time.time() + 600
        return None
    raise Unavailable(f"{base}{path}: {failure}")


def _bybit_symbols(category):
    out, cursor = set(), None
    while True:
        p = dict(category=category, limit=1000)
        if cursor:
            p["cursor"] = cursor
        j = _get(BYBIT, "/v5/market/instruments-info", **p)
        if not j or j.get("retCode"):
            raise Unavailable(f"bybit {category} instruments: {j and j.get('retMsg')}")
        out |= {x["symbol"] for x in j["result"]["list"] if x.get("status") == "Trading"}
        cursor = j["result"].get("nextPageCursor")
        if not cursor:
            return out


def listings():
    """Which symbols each venue lists. Refreshed hourly."""
    global _lists, _lists_at
    with _lock:
        if time.time() - _lists_at < H and _lists:
            return _lists
        bs = _get(SPOT, "/api/v3/exchangeInfo")
        bgs = _get(BITGET, "/api/v2/spot/public/symbols")
        bgf = _get(BITGET, "/api/v2/mix/market/contracts", productType="usdt-futures")
        gate = _get(GATE, "/api/v4/futures/usdt/contracts", optional=True)
        if not (bs and bgs and bgf):
            raise Unavailable("a venue listing came back empty")
        _lists = {
            "binance_spot": {s["symbol"] for s in (bs or {}).get("symbols", []) if s["status"] == "TRADING"},
            "bybit_linear": _bybit_symbols("linear"),
            "bybit_spot": _bybit_symbols("spot"),
            "bitget_spot": {s["symbol"] for s in (bgs or {}).get("data", []) if s.get("status") == "online"},
            "bitget_fut": {s["symbol"] for s in (bgf or {}).get("data", []) if s.get("symbolStatus") == "normal"},
            "gate_fut": {c["name"] for c in (gate or []) if not c.get("in_delisting")},
        }
        _lists_at = time.time()
        return _lists


def coin_of(bsym):
    c = bsym[:-4] if bsym.endswith("USDT") else bsym
    for p in ("1000000", "1000", "1M"):
        if c.startswith(p) and len(c) > len(p) + 1:
            return c[len(p):]
    return c


def names(bsym):
    """Per-venue symbol for a Binance futures symbol, or None where not listed.
    Matching is by ticker, so a different token with the same ticker on another venue would
    be matched by mistake. Rare, but check before acting on a surprising number."""
    L, c = listings(), coin_of(bsym)
    pick = lambda pool, *cands: next((x for x in cands if x in pool), None)
    usdt = (bsym, c + "USDT", "1000" + c + "USDT")
    return {
        "binance_spot": pick(L["binance_spot"], c + "USDT", bsym),
        "bybit_linear": pick(L["bybit_linear"], *usdt),
        "bybit_spot": pick(L["bybit_spot"], c + "USDT"),
        "bitget_spot": pick(L["bitget_spot"], c + "USDT"),
        "bitget_fut": pick(L["bitget_fut"], *usdt),
        "gate_fut": pick(L["gate_fut"], c + "_USDT", "1000" + c + "_USDT"),
    }


# ---- 24h quote volume from completed 1h candles ending at hour_end ----

def _sum_window(rows, hour_end):
    """rows: (open_time_s, quote_volume). Sum the 24 hours before hour_end; None if incomplete."""
    got = {t: v for t, v in rows if hour_end - 24 * H <= t < hour_end}
    return sum(got.values()) if len(got) >= 22 else None


def _binance_qv(base, path, sym, hour_end):
    j = _get(base, path, symbol=sym, interval="1h", startTime=(hour_end - 24 * H) * 1000,
             endTime=hour_end * 1000 - 1, limit=24)
    return None if j is None else _sum_window([(k[0] // 1000, float(k[7])) for k in j], hour_end)


def _bybit_qv(category, sym, hour_end):
    j = _get(BYBIT, "/v5/market/kline", category=category, symbol=sym, interval="60",
             start=(hour_end - 24 * H) * 1000, end=hour_end * 1000 - 1, limit=24)
    if not j or j.get("retCode"):
        return None
    return _sum_window([(int(k[0]) // 1000, float(k[6])) for k in j["result"]["list"]], hour_end)


def _bitget_qv(kind, sym, hour_end):
    if kind == "spot":
        j = _get(BITGET, "/api/v2/spot/market/history-candles", symbol=sym, granularity="1h",
                 endTime=hour_end * 1000, limit=24)
    else:
        j = _get(BITGET, "/api/v2/mix/market/history-candles", symbol=sym, productType="usdt-futures",
                 granularity="1H", endTime=hour_end * 1000, limit=24)
    if not j or j.get("code") != "00000":
        return None
    return _sum_window([(int(k[0]) // 1000, float(k[6])) for k in j["data"]], hour_end)


# ---- open interest change over the 30 minutes ending at bar close ----

def _pct(samples, close_s):
    """samples: {stamp_s: oi}. Change from close-30m to close, both stamps required."""
    a, b = samples.get(close_s - 1800), samples.get(close_s)
    return b / a - 1 if a and b else None


def _oi_binance(bsym, close_s):
    j = _get(feeds.BINANCE, "/futures/data/openInterestHist", symbol=bsym, period="5m",
             startTime=(close_s - 1800) * 1000, endTime=close_s * 1000, limit=7)
    return None if j is None else _pct({r["timestamp"] // 1000: float(r["sumOpenInterest"]) for r in j}, close_s)


def _oi_bybit(sym, close_s):
    j = _get(BYBIT, "/v5/market/open-interest", category="linear", symbol=sym, intervalTime="5min",
             startTime=(close_s - 1800) * 1000, endTime=close_s * 1000, limit=10)
    if not j or j.get("retCode"):
        return None
    return _pct({int(r["timestamp"]) // 1000: float(r["openInterest"]) for r in j["result"]["list"]}, close_s)


def _oi_gate(contract, close_s):
    j = _get(GATE, "/api/v4/futures/usdt/contract_stats", optional=True, contract=contract,
             interval="5m", **{"from": close_s - 1800, "limit": 7})
    return None if not isinstance(j, list) else _pct({r["time"]: float(r["open_interest"]) for r in j}, close_s)


def volumes(bsym, hour_end):
    """(futures quote volume, spot quote volume) over the 24 complete hours before hour_end,
    summed over Binance, Bybit and Bitget. Missing venues count as zero."""
    n = names(bsym)
    fut = [_binance_qv(feeds.BINANCE, "/fapi/v1/klines", bsym, hour_end),
           _bybit_qv("linear", n["bybit_linear"], hour_end) if n["bybit_linear"] else None,
           _bitget_qv("fut", n["bitget_fut"], hour_end) if n["bitget_fut"] else None]
    spot = [_binance_qv(SPOT, "/api/v3/klines", n["binance_spot"], hour_end) if n["binance_spot"] else None,
            _bybit_qv("spot", n["bybit_spot"], hour_end) if n["bybit_spot"] else None,
            _bitget_qv("spot", n["bitget_spot"], hour_end) if n["bitget_spot"] else None]
    return sum(v for v in fut if v), sum(v for v in spot if v)


def snapshot(bsym, bar_open):
    """Cross-venue features for the 5m bar opening at bar_open (Binance futures symbol)."""
    close = bar_open + 300
    hour_end = close // H * H
    n = names(bsym)
    fut = {
        "binance": _binance_qv(feeds.BINANCE, "/fapi/v1/klines", bsym, hour_end),
        "bybit": _bybit_qv("linear", n["bybit_linear"], hour_end) if n["bybit_linear"] else None,
        "bitget": _bitget_qv("fut", n["bitget_fut"], hour_end) if n["bitget_fut"] else None,
    }
    spot = {
        "binance": _binance_qv(SPOT, "/api/v3/klines", n["binance_spot"], hour_end) if n["binance_spot"] else None,
        "bybit": _bybit_qv("spot", n["bybit_spot"], hour_end) if n["bybit_spot"] else None,
        "bitget": _bitget_qv("spot", n["bitget_spot"], hour_end) if n["bitget_spot"] else None,
    }
    oi = {
        "binance": _oi_binance(bsym, close),
        "bybit": _oi_bybit(n["bybit_linear"], close) if n["bybit_linear"] else None,
        "gate": _oi_gate(n["gate_fut"], close) if n["gate_fut"] else None,
    }
    fut_qv = sum(v for v in fut.values() if v)
    spot_qv = sum(v for v in spot.values() if v)
    spot_venues = sum(1 for k in ("binance_spot", "bybit_spot", "bitget_spot") if n[k])
    known = [v for v in oi.values() if v is not None]
    fs = fut_qv / spot_qv if spot_qv > 0 else None
    return {
        # Backtest 30d/199 coins: signals with futures >= 10x spot (or no spot) were net positive
        # in both halves of the period; spot-backed ones lost in both.
        "fut_heavy": fut_qv > 0 and (fs is None or fs >= FUT_HEAVY),
        "fut_qv24": fut_qv,
        "spot_qv24": spot_qv,
        "spot_venues": spot_venues,
        "fs_ratio": fs,                                           # None = no spot volume found
        "oi30_binance": oi["binance"],
        "oi30_bybit": oi["bybit"],
        "oi30_gate": oi["gate"],
        "oi_venues": len(known),
        "oi_up": sum(1 for v in known if v >= 0.02),
        "oi30_mean": sum(known) / len(known) if known else None,
    }
