"""What do coins look like BEFORE they rally 30%+? An event study over the cached 30 days.

    python edge.py fetch      # extra data per coin: funding, long/short ratio, hourly spot+futures volume
    python edge.py study      # features every coin-hour, rally rate by quintile, first vs second half
    python edge.py now        # today's top-20 'loaded' coins by the score the study picked

Every feature at hour T uses only data stamped before T. The label is whether the high within
the next 24h reaches +30% over the close at T.
"""
import glob
import json
import math
import os
import statistics as st
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import detector as d
import feeds
import venues

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # repo root
CACHE = os.path.join(ROOT, "cache")
EXTRA = os.path.join(CACHE, "extra")
SPAN_END = 1796149500
SPAN = f"_1793471100_{SPAN_END}.json"
H = 3600
RALLY = 0.30
MODEL = os.path.join(ROOT, "models", "edge_model.json")


# ------------------------------------------------------------------ fetch

def _hourly_binance(base, path, sym, start, end):
    j = venues._get(base, path, symbol=sym, interval="1h", startTime=start * 1000,
                    endTime=end * 1000 - 1, limit=1000)
    return {k[0] // 1000: float(k[7]) for k in (j or [])}


def _hourly_bybit(category, sym, start, end):
    j = venues._get(venues.BYBIT, "/v5/market/kline", category=category, symbol=sym, interval="60",
                    start=start * 1000, end=end * 1000 - 1, limit=1000)
    if not j or j.get("retCode"):
        return {}
    return {int(k[0]) // 1000: float(k[6]) for k in j["result"]["list"]}


def _hourly_bitget(kind, sym, start, end):
    out, cursor = {}, end * 1000
    path = "/api/v2/spot/market/history-candles" if kind == "spot" else "/api/v2/mix/market/history-candles"
    extra = {"granularity": "1h"} if kind == "spot" else {"granularity": "1H", "productType": "usdt-futures"}
    while cursor > start * 1000:
        j = venues._get(venues.BITGET, path, symbol=sym, endTime=cursor, limit=200, **extra)
        rows = (j or {}).get("data") or []
        if not rows:
            break
        for k in rows:
            out[int(k[0]) // 1000] = float(k[6])
        first = min(int(k[0]) for k in rows)
        if first >= cursor:
            break
        cursor = first
    return {t: v for t, v in out.items() if start <= t < end}


def _funding(sym, start, end):
    j = venues._get(feeds.BINANCE, "/fapi/v1/fundingRate", symbol=sym, startTime=start * 1000,
                    endTime=end * 1000, limit=1000)
    return [[r["fundingTime"] // 1000, float(r["fundingRate"])] for r in (j or [])]


def _long_short(sym, start, end):
    out, cursor = {}, end * 1000
    start = max(start, int(time.time()) - 29 * 86400)
    while cursor > start * 1000:
        j = venues._get(feeds.BINANCE, "/futures/data/globalLongShortAccountRatio", symbol=sym,
                        period="1h", startTime=start * 1000, endTime=cursor, limit=500)
        if not j:
            break
        for r in j:
            out[r["timestamp"] // 1000] = float(r["longShortRatio"])
        first = min(r["timestamp"] for r in j)
        if first - H * 1000 >= cursor:
            break
        cursor = first - H * 1000
    return out


def fetch_one(sym, start, end):
    path = os.path.join(EXTRA, sym + ".json")
    if os.path.exists(path):
        return "cached"
    n = venues.names(sym)
    data = {
        "funding": _funding(sym, start, end),
        "ls": _long_short(sym, start, end),
        "fut_bybit": _hourly_bybit("linear", n["bybit_linear"], start, end) if n["bybit_linear"] else {},
        "fut_bitget": _hourly_bitget("fut", n["bitget_fut"], start, end) if n["bitget_fut"] else {},
        "spot_binance": _hourly_binance(venues.SPOT, "/api/v3/klines", n["binance_spot"], start, end)
        if n["binance_spot"] else {},
        "spot_bybit": _hourly_bybit("spot", n["bybit_spot"], start, end) if n["bybit_spot"] else {},
        "spot_bitget": _hourly_bitget("spot", n["bitget_spot"], start, end) if n["bitget_spot"] else {},
        "names": n,
    }
    with open(path, "w") as fh:
        json.dump(data, fh)
    return "ok"


def fetch(workers=8):
    os.makedirs(EXTRA, exist_ok=True)
    syms = sorted(os.path.basename(p).replace(SPAN, "") for p in glob.glob(os.path.join(CACHE, "*" + SPAN)))
    start, end = SPAN_END - 31 * 86400, SPAN_END + 300
    venues.listings()
    ok = fail = 0
    with ThreadPoolExecutor(workers) as pool:
        for s, fut in [(s, pool.submit(fetch_one, s, start, end)) for s in syms]:
            try:
                fut.result()
                ok += 1
            except feeds.Banned:
                raise
            except Exception as e:
                fail += 1
                print(f"  {s}: {e}", file=sys.stderr)
    print(f"fetched {ok}, failed {fail} (rerun to retry failures)")


# ------------------------------------------------------------------ features

def hourly(bars):
    """5m bars -> {hour: [high, low, close, qv, buy_qv]} (complete hours only)."""
    out, count = {}, {}
    for b in bars:
        h = b[0] // H * H
        r = out.get(h)
        if r is None:
            out[h] = [b[2], b[3], b[4], b[5], b[6] if len(b) > 6 else 0.0]
            count[h] = 1
        else:
            r[0] = max(r[0], b[2]); r[1] = min(r[1], b[3]); r[2] = b[4]
            r[3] += b[5]; r[4] += b[6] if len(b) > 6 else 0.0
            count[h] += 1
    return {h: r for h, r in out.items() if count[h] == 12}


def rally_times(hr, hours):
    """Completion times (hour end) of past +30%-within-12h rallies, from hourly bars only."""
    b6 = [[h, hr[h][2], hr[h][0], hr[h][1], hr[h][2], hr[h][3]] for h in hours]
    out = []
    for s, e in d.find_events(b6, rise=RALLY, window=12):
        target = b6[s][3] * (1 + RALLY)
        hit = next((k for k in range(e, min(len(b6), s + 13)) if b6[k][2] >= target), None)
        if hit is not None:
            out.append(hours[hit] + H)
    return sorted(out)


def pick_features(hr, hours, idx, oi_close, ev_times, fs):
    """The features the live watchlist ranks on. Shared by research and live so they can't drift.
    hr: {hour: [high, low, close, qv, buy]}, idx: index of the last CLOSED hour, oi_close: OI at its end."""
    h = hours[idx]
    T = h + H
    close = hr[h][2]
    w24 = [hr[hours[k]] for k in range(idx - 23, idx + 1)]
    qv24 = sum(r[3] for r in w24)
    lo24, hi24 = min(r[1] for r in w24), max(r[0] for r in w24)
    return {
        "px24": close / hr[hours[idx - 24]][2] - 1,
        "px72": close / hr[hours[idx - 72]][2] - 1,
        "rng24": hi24 / lo24 - 1,
        "oi_turnover": oi_close * close / qv24 if oi_close and qv24 else None,
        "rally7d": any(T - 7 * 86400 <= t <= T for t in ev_times),
        "fs24": fs,
    }


def coin_samples(sym):
    with open(os.path.join(CACHE, sym + SPAN)) as fh:
        raw = json.load(fh)
    bars, oi5 = raw["bars"], {int(k): v for k, v in raw["oi"].items()}
    xp = os.path.join(EXTRA, sym + ".json")
    x = None
    if os.path.exists(xp):
        with open(xp) as fh:
            x = json.load(fh)
    hr = hourly(bars)
    hours = sorted(hr)
    if len(hours) < 24 * 9:
        return []
    # OI at the close of each hour = OI stamped at the hour end (mapped to the last bar's open)
    oi = {h: oi5.get(h + H - 300) for h in hours}
    ev_hours = rally_times(hr, hours)     # completion times, so rally7d at T never peeks past T
    fund = sorted((x or {}).get("funding", []))
    ls = {int(k): v for k, v in (x or {}).get("ls", {}).items()}
    fut_x = [{int(k): v for k, v in (x or {}).get(n, {}).items()} for n in ("fut_bybit", "fut_bitget")]
    spot = [{int(k): v for k, v in (x or {}).get(n, {}).items()} for n in ("spot_binance", "spot_bybit", "spot_bitget")]
    out = []
    fi = 0
    for idx in range(24 * 7, len(hours) - 24):
        h = hours[idx]
        T = h + H                                       # sample time: just after hour h closes
        if hours[idx - 24 * 7] != h - 24 * 7 * H or hours[idx + 24] != h + 24 * H:
            continue                                    # gap in data
        w24 = [hr[hours[k]] for k in range(idx - 23, idx + 1)]
        w7 = [hr[hours[k]] for k in range(idx - 24 * 7 + 1, idx + 1)]
        close = hr[h][2]
        c24, c72 = hr[hours[idx - 24]][2], hr[hours[idx - 72]][2]
        qv24 = sum(r[3] for r in w24)
        qv_prev = (sum(r[3] for r in w7) - qv24) / 6
        lo24, hi24 = min(r[1] for r in w24), max(r[0] for r in w24)
        lo7, hi7 = min(r[1] for r in w7), max(r[0] for r in w7)
        path = [(hr[hours[k]][0] / close, hr[hours[k]][1] / close) for k in range(idx + 1, idx + 25)]
        fwd = max(p[0] for p in path) - 1
        f = {
            "sym": sym, "T": T, "fwd": fwd, "rally": fwd >= RALLY,
            "path": path, "end": hr[hours[idx + 24]][2] / close,
            "px24": close / c24 - 1,
            "px72": close / c72 - 1,
            "rng24": hi24 / lo24 - 1,
            "squeeze": (hi24 / lo24 - 1) / max(hi7 / lo7 - 1, 1e-9),
            "dist7": close / hi7 - 1,
            "vol_trend": qv24 / qv_prev if qv_prev > 0 else None,
            "buy24": sum(r[4] for r in w24) / qv24 if qv24 > 0 else None,
            "log_qv24": math.log10(qv24) if qv24 > 0 else None,
            "rally7d": any(T - 7 * 86400 <= t <= T for t in ev_hours),
        }
        o, o24, o72 = oi.get(h), oi.get(h - 24 * H), oi.get(h - 72 * H)
        f["oi24"] = o / o24 - 1 if o and o24 else None
        f["oi72"] = o / o72 - 1 if o and o72 else None
        f["oi_minus_px24"] = f["oi24"] - f["px24"] if f["oi24"] is not None else None
        f["oi_turnover"] = o * close / qv24 if o and qv24 else None
        while fi < len(fund) and fund[fi][0] < T:
            fi += 1
        f["funding"] = fund[fi - 1][1] if fi else None
        f["funding_min3"] = min((r[1] for r in fund[max(0, fi - 3):fi]), default=None)
        f["ls"] = ls.get(T - 2 * H)                     # stamp semantics unclear: lag 2h to be safe
        f["ls_chg24"] = (f["ls"] / ls[T - 26 * H] - 1) if f["ls"] and ls.get(T - 26 * H) else None
        if x is not None:
            fut = qv24 + sum(sum(s.get(h - k * H, 0.0) for k in range(24)) for s in fut_x)
            sp = sum(sum(s.get(h - k * H, 0.0) for k in range(24)) for s in spot)
            f["fs24"] = fut / sp if sp > 0 else 1e4    # no spot market: treat as extremely futures-heavy
            f["spot_venues"] = sum(1 for n in ("binance_spot", "bybit_spot", "bitget_spot") if x["names"].get(n))
        f.update(pick_features(hr, hours, idx, o, ev_hours, f.get("fs24")))
        out.append(f)
    return out


FEATURES = ["px24", "px72", "rng24", "squeeze", "dist7", "vol_trend", "buy24", "log_qv24", "oi24", "oi72",
            "oi_minus_px24", "oi_turnover", "funding", "funding_min3", "ls", "ls_chg24", "fs24"]


def load_samples():
    syms = sorted(os.path.basename(p).replace(SPAN, "") for p in glob.glob(os.path.join(CACHE, "*" + SPAN)))
    rows = []
    for s in syms:
        try:
            rows += coin_samples(s)
        except Exception as e:
            print(f"  skip {s}: {e}", file=sys.stderr)
    return rows


def quantile_edges(vals, q=5):
    v = sorted(vals)
    return [v[int(len(v) * k / q)] for k in range(1, q)]


def bucket(x, edges):
    return sum(x >= e for e in edges)


def study():
    rows = load_samples()
    mid = st.median(r["T"] for r in rows)
    halves = [[r for r in rows if r["T"] < mid], [r for r in rows if r["T"] >= mid]]
    base = [sum(r["rally"] for r in hv) / len(hv) for hv in halves]
    print(f"coin-hours {len(rows)}  coins {len({r['sym'] for r in rows})}  "
          f"rally rate (+30% within 24h): first half {base[0]:.2%}  second half {base[1]:.2%}")
    print(f"\nrally rate by quintile (Q1 lowest .. Q5 highest) and lift vs base, first half | second half")
    lifts = {}
    for feat in FEATURES + ["rally7d"]:
        vals = [r[feat] for r in rows if r.get(feat) is not None]
        if len(vals) < 1000:
            print(f"  {feat:14} too little data ({len(vals)})")
            continue
        if feat == "rally7d":
            groups = lambda r: int(bool(r[feat]))
            labels = ["no", "yes"]
        else:
            edges = quantile_edges(vals)
            groups = (lambda e: lambda r: bucket(r[feat], e))(edges)
            labels = [f"Q{k + 1}" for k in range(5)]
        line, per_half = [], []
        for hv, b in zip(halves, base):
            cells = []
            for g in range(len(labels)):
                sub = [r for r in hv if r.get(feat) is not None and groups(r) == g]
                rate = sum(r["rally"] for r in sub) / len(sub) if sub else 0
                cells.append(rate / b if b else 0)
            per_half.append(cells)
            line.append(" ".join(f"{c:4.1f}" for c in cells))
        lifts[feat] = per_half
        print(f"  {feat:14} " + "  |  ".join(line))
    return rows, halves, base, lifts


def top_sets(rows, picks, top=20):
    """{T: [sym, ...]} the top-N coins by score at each sample hour. Ranks only within an hour."""
    import bisect
    by_t = {}
    for r in rows:
        by_t.setdefault(r["T"], []).append(r)
    out = {}
    for T, grp in by_t.items():
        score = {id(r): 0.0 for r in grp}
        for f, s, _ in picks:
            vals = sorted(float(r[f]) for r in grp if r.get(f) is not None)
            for r in grp:
                if r.get(f) is None:
                    continue
                p = bisect.bisect_left(vals, float(r[f])) / max(len(vals) - 1, 1)
                score[id(r)] += p if s > 0 else 1 - p
        grp = sorted(grp, key=lambda r: -score[id(r)])
        out[T] = [r["sym"] for r in grp[:top]]
    return out


def combo(rows, picks, top=20):
    """Detector alerts on coins in the top-N at the last hour boundary vs alerts elsewhere."""
    import backtest as bt
    tops = {T: set(v) for T, v in top_sets(rows, picks, top).items()}
    mid = st.median(r["T"] for r in rows)
    res = {}
    for p in glob.glob(os.path.join(CACHE, "*" + SPAN)):
        sym = os.path.basename(p).replace(SPAN, "")
        raw = json.load(open(p))
        bars, oi = raw["bars"], {int(k): v for k, v in raw["oi"].items()}
        for i, t, f, o in bt.signals(bars, oi):
            T = (bars[i][0] + 300) // H * H             # last hour boundary at or before the bar close
            if T not in tops:
                continue
            r = d.trade(bars, i, 0.15, 0.07, 48)
            if r is None:
                continue
            key = ("IN TOP-%d" % top if sym in tops[T] else "elsewhere", t, "H1" if T < mid else "H2")
            res.setdefault(key, []).append((r - COST, bt.mfe(bars, i, 144)))
    print(f"\ndetector alerts (+15%/-7%/4h) inside vs outside the hourly top-{top} watchlist:")
    for where in ("IN TOP-%d" % top, "elsewhere"):
        for t in ("WATCH", "EARLY", "CONFIRMED", "ALL"):
            cells = []
            for h in ("H1", "H2"):
                xs = [x for (w, tt, hh), v in res.items() if w == where and hh == h and (t == "ALL" or tt == t) for x in v]
                if xs:
                    rets = [a for a, _ in xs]
                    mf = [b for _, b in xs if b is not None]
                    cells.append(f"{h} n={len(xs):4} avg {st.mean(rets):+.2%} win {100 * sum(a > 0 for a in rets) / len(rets):3.0f}% "
                                 f"MFE30 {100 * sum(b >= .3 for b in mf) / max(len(mf), 1):3.0f}%")
                else:
                    cells.append(f"{h} n=0")
            print(f"  {where:10} {t:9} " + "   ".join(cells))


def live_row(bsym, T):
    """pick_features for one coin at hour boundary T, from live public data."""
    kl = feeds.get(feeds.BINANCE, "/fapi/v1/klines", symbol=bsym, interval="1h",
                   endTime=T * 1000 - 1, limit=24 * 8)
    hr = {k[0] // 1000: [float(k[2]), float(k[3]), float(k[4]), float(k[7]), float(k[10])]
          for k in kl if k[6] // 1000 < T}
    hours = sorted(hr)
    if len(hours) < 24 * 7 or hours[-1] != T - H or hours[-73] != T - 73 * H:
        return None                                   # too new or gappy to rank
    oi = feeds.get(feeds.BINANCE, "/futures/data/openInterestHist", symbol=bsym, period="5m",
                   endTime=T * 1000, limit=2)
    oi_close = next((float(r["sumOpenInterest"]) for r in oi if r["timestamp"] // 1000 == T), None)
    fut, sp = venues.volumes(bsym, T)
    fs = fut / sp if sp > 0 else 1e4
    f = pick_features(hr, hours, len(hours) - 1, oi_close, rally_times(hr, hours), fs)
    f.update(sym=bsym, T=T)
    return f


def live_watchlist(bsyms, T=None, workers=8):
    """[(rank, sym, features)] for the top-N at hour boundary T (default: the last one)."""
    model = json.load(open(MODEL))
    T = T or int(time.time()) // H * H
    venues.listings()
    rows = []
    with ThreadPoolExecutor(workers) as pool:
        for fut in [pool.submit(live_row, s, T) for s in bsyms]:
            try:
                r = fut.result()
            except feeds.Banned:
                raise
            except Exception:
                continue
            if r:
                rows.append(r)
    ranked = top_sets(rows, model["picks"], model["top"]).get(T, [])
    by = {r["sym"]: r for r in rows}
    return [(k + 1, s, by[s]) for k, s in enumerate(ranked)], len(rows)


COST = 0.0015


def hourly_trade(r, tp, sl):
    """Long at the close of T. Hourly bars: if one hour touches both levels, the stop wins."""
    for hi, lo in r["path"]:
        if lo <= 1 - sl:
            return -sl - COST
        if hi >= 1 + tp:
            return tp - COST
    return r["end"] - 1 - COST


def score_test(rows, halves, base, lifts, top=20):
    """Pick features and directions on the first half only; test top-N-per-hour on the second."""
    h1, h2 = halves
    picks = []
    for feat, (c1, _) in lifts.items():
        if feat == "rally7d":
            if c1[1] >= 1.5:
                picks.append((feat, +1, c1[1]))
            continue
        hi, lo = c1[-1], c1[0]
        if max(hi, lo) >= 1.5:
            picks.append((feat, +1 if hi >= lo else -1, max(hi, lo)))
    picks.sort(key=lambda p: -p[2])
    picks = picks[:6]
    print("\nchosen on first half only:", [(f, "high" if s > 0 else "low", round(l, 1)) for f, s, l in picks])
    if not picks:
        return None
    # percentile rank per feature within each hour's cross-section, averaged
    def ranked(hv):
        by_t = {}
        for r in hv:
            by_t.setdefault(r["T"], []).append(r)
        chosen = []
        for T, grp in by_t.items():
            for f, s, _ in picks:
                vals = sorted((r[f] if f != "rally7d" else float(r[f])) for r in grp if r.get(f) is not None)
                for r in grp:
                    v = r.get(f)
                    if v is None:
                        r.setdefault("_score", 0.0)
                        continue
                    v = float(v)
                    import bisect
                    p = bisect.bisect_left(vals, v) / max(len(vals) - 1, 1)
                    r["_score"] = r.get("_score", 0.0) + (p if s > 0 else 1 - p)
            grp.sort(key=lambda r: -r.get("_score", 0))
            chosen += grp[:top]
        return chosen
    for name, hv, b in (("first half (in-sample)", h1, base[0]), ("second half (unseen)", h2, base[1])):
        for r in hv:
            r.pop("_score", None)
        sel = ranked(hv)
        rate = sum(r["rally"] for r in sel) / len(sel)
        ev = {(r["sym"], r["T"] // 86400) for r in sel if r["rally"]}
        allev = {(r["sym"], r["T"] // 86400) for r in hv if r["rally"]}
        print(f"  {name}: top {top}/hour rally rate {rate:.2%} vs base {b:.2%} = {rate / b:.1f}x lift; "
              f"covers {len(ev)} of {len(allev)} rally coin-days")
        # Can you actually make money buying them? One entry per coin per day (first time it ranks).
        seen, entries = set(), []
        for r in sorted(sel, key=lambda r: r["T"]):
            k = (r["sym"], r["T"] // 86400)
            if k not in seen:
                seen.add(k)
                entries.append(r)
        others = [r for r in hv if (r["sym"], r["T"] // 86400) not in seen and r["T"] % 86400 == 0]
        for tp, sl in ((0.30, 0.10), (0.30, 0.15), (0.20, 0.08), (0.50, 0.15)):
            rp, ro = [hourly_trade(r, tp, sl) for r in entries], [hourly_trade(r, tp, sl) for r in others]
            print(f"     buy picks, +{tp:.0%}/-{sl:.0%}/24h: n={len(rp)} avg {st.mean(rp):+.2%} "
                  f"win {100 * sum(x > 0 for x in rp) / len(rp):.0f}%   |  non-picks: avg {st.mean(ro):+.2%}")
    with open(MODEL, "w") as fh:
        json.dump({"picks": picks, "top": top}, fh, indent=1)
    return picks


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "study"
    if cmd == "fetch":
        fetch()
    elif cmd == "study":
        rows, halves, base, lifts = study()
        picks = score_test(rows, halves, base, lifts)
        if picks:
            combo(rows, picks)
    elif cmd == "now":
        syms = sorted({b for _, b, _ in feeds.universe() if b})
        top, n = live_watchlist(syms)
        print(f"loaded-gun watchlist, {len(top)} of {n} ranked coins (rank, coin, 24h, 72h, range24, fut/spot, rallied 7d):")
        for k, s, f in top:
            fs = "no spot" if f["fs24"] >= 1e4 else f"{f['fs24']:.0f}x"
            print(f"  {k:2} {s:16} {f['px24']:+7.1%} {f['px72']:+7.1%} {f['rng24']:6.1%} {fs:>8} "
                  f"{'YES' if f['rally7d'] else '-'}")
