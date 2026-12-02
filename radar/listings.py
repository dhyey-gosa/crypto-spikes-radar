"""Exchange listing announcements -> instant blast trades.

    python listings.py fetch      # Upbit trade notices -> cache/listings/upbit.json
    python listings.py study      # event study on Binance futures 1m candles around each announcement
    python listings.py watch      # live: poll Upbit / Bithumb / Binance announcements, alert on Delta coins

Upbit 'new trading support' notices move coins tens of percent within a minute (MEME, 2 Dec 2026:
+60% in the announcement minute, +52% more over the next hour). The study measures what is left
for someone who enters 1, 2 or 5 minutes late.
"""
import datetime as dt
import json
import os
import re
import statistics as st
import sys
import time

import feeds

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # repo root
DIR = os.path.join(ROOT, "cache", "listings")
UPBIT_NOTICES = "https://api-manager.upbit.com"
NEW = "신규 거래지원"
TICKER = re.compile(r"\(([A-Z0-9]{2,15})\)")
COST = 0.0015
HEAD = {"User-Agent": "Mozilla/5.0"}


def _get(base, path, **p):
    return feeds.get(base, path, **p)


def upbit_notices(pages=None, per_page=20):
    out, page = [], 1
    while True:
        j = _get(UPBIT_NOTICES, "/api/v1/announcements", os="web", page=page, per_page=per_page, category="trade")
        d = j["data"]
        out += d["notices"]
        if page >= d["total_pages"] or (pages and page >= pages):
            return out
        page += 1
        time.sleep(0.3)


def parse_upbit(notices):
    """[(epoch_s, ticker, markets_text, title)] for first-time 'new trading support' notices."""
    events, seen = [], set()
    for n in sorted(notices, key=lambda n: n["first_listed_at"]):
        title = n["title"]
        if NEW not in title:
            continue
        t = int(dt.datetime.fromisoformat(n["first_listed_at"]).timestamp())
        markets = title[title.rfind("(") + 1:title.rfind(")")] if "마켓" in title else ""
        for tk in TICKER.findall(title):
            if tk in ("KRW", "USDT", "BTC") or (tk, t // 86400) in seen:
                continue
            seen.add((tk, t // 86400))
            events.append((t, tk, markets, title))
    return events


def binance_symbol(tk, live):
    for c in (tk + "USDT", "1000" + tk + "USDT", re.sub(r"\d+$", "", tk) + "USDT",
              "1000" + re.sub(r"\d+$", "", tk) + "USDT"):
        if c in live:
            return c
    return None


def minute_bars(sym, t0, before=60, after=360):
    j = _get(feeds.BINANCE, "/fapi/v1/klines", symbol=sym, interval="1m",
             startTime=(t0 - before * 60) * 1000, endTime=(t0 + after * 60) * 1000, limit=1000)
    return [[k[0] // 1000, float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[7])] for k in j]


def fetch():
    os.makedirs(DIR, exist_ok=True)
    notices = upbit_notices()
    events = parse_upbit(notices)
    info = feeds.get(feeds.BINANCE, "/fapi/v1/exchangeInfo")
    live = {s["symbol"] for s in info["symbols"]}
    out = []
    for t, tk, mk, title in events:
        sym = binance_symbol(tk, live)
        if not sym or t > time.time() - 600:
            continue
        try:
            bars = minute_bars(sym, t)
        except Exception as e:
            print("  skip", tk, e, file=sys.stderr)
            continue
        if len(bars) < 120:
            continue                                    # perp did not exist yet
        out.append({"t": t, "ticker": tk, "sym": sym, "markets": mk, "title": title, "bars": bars})
    with open(os.path.join(DIR, "upbit.json"), "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)
    print(f"{len(notices)} notices, {len(events)} new-listing tickers, {len(out)} with Binance perp candles")


# ------------------------------------------------------------------ study

def trade(bars, k0, tp=None, sl=None, trail=None, hold=60):
    """Long from the open of minute index k0. Exit at tp / sl / trailing stop (from the peak) or at
    the close after `hold` minutes. Same-bar ties go to the stop."""
    entry = bars[k0][1]
    peak = entry
    for k in range(k0, min(len(bars), k0 + hold)):
        o, h, l, c = bars[k][1:5]
        stop = max(entry * (1 - sl) if sl else 0, peak * (1 - trail) if trail else 0)
        if stop and l <= stop:
            return min(o, stop) / entry - 1 - COST
        if tp and h >= entry * (1 + tp):
            return tp - COST
        peak = max(peak, h)
    return bars[min(len(bars), k0 + hold) - 1][4] / entry - 1 - COST


def study():
    ev = json.load(open(os.path.join(DIR, "upbit.json"), encoding="utf-8"))
    rows = []
    for e in ev:
        bars = e["bars"]
        k = next((i for i, b in enumerate(bars) if b[0] >= e["t"] // 60 * 60), None)
        if k is None or k < 30 or k + 61 > len(bars):
            continue
        base = bars[k - 1][4]
        rows.append(dict(e=e, k=k, base=base,
                         pre60=base / bars[k - 30][4] - 1,
                         jump1=bars[k][2] / base - 1,                 # max inside the announcement minute
                         close1=bars[k][4] / base - 1,
                         max60=max(b[2] for b in bars[k:k + 60]) / base - 1,
                         krw="KRW" in e["markets"]))
    print(f"events with data: {len(rows)}  (KRW market: {sum(r['krw'] for r in rows)})")
    pct = lambda xs, q: sorted(xs)[int(len(xs) * q)] if xs else float("nan")
    for name, sub in (("ALL", rows), ("KRW listings", [r for r in rows if r["krw"]]),
                      ("non-KRW", [r for r in rows if not r["krw"]])):
        if not sub:
            continue
        print(f"\n== {name} (n={len(sub)})")
        print(f"  30m before: median {st.median(r['pre60'] for r in sub):+.1%}   (leak check)")
        print(f"  announcement minute high: median {st.median(r['jump1'] for r in sub):+.1%}, "
              f"75th pct {pct([r['jump1'] for r in sub], .75):+.1%}")
        print(f"  best price within 60m:    median {st.median(r['max60'] for r in sub):+.1%}, "
              f"75th pct {pct([r['max60'] for r in sub], .75):+.1%}")
        for delay in (1, 2, 5):
            line = []
            for label, kw in (("hold 15m", dict(hold=15)), ("hold 60m", dict(hold=60)),
                              ("hold 4h", dict(hold=240)), ("trail 10%", dict(trail=0.10, hold=240)),
                              ("trail 15%", dict(trail=0.15, hold=360)), ("tp20/sl8", dict(tp=0.20, sl=0.08, hold=240))):
                rs = [trade(r["e"]["bars"], r["k"] + delay, **kw) for r in sub if r["k"] + delay < len(r["e"]["bars"])]
                line.append(f"{label} {st.mean(rs):+.1%}/{100 * sum(x > 0 for x in rs) / len(rs):.0f}%")
            print(f"  enter +{delay}m: " + "  ".join(line))
    print("\nper-year (KRW, enter +1m, trail 10%):")
    by = {}
    for r in rows:
        if r["krw"]:
            y = dt.datetime.fromtimestamp(r["e"]["t"]).strftime("%Y-%m")[:7]
            by.setdefault(y[:4] + ("H1" if int(y[5:]) <= 6 else "H2"), []).append(
                trade(r["e"]["bars"], r["k"] + 1, trail=0.10, hold=240))
    for y, rs in sorted(by.items()):
        print(f"  {y}: n={len(rs):3} avg {st.mean(rs):+.1%} win {100 * sum(x > 0 for x in rs) / len(rs):.0f}%")
    return rows


def watch(poll=3.0):
    """Poll Upbit trade notices and Binance new-listing announcements; alert on coins that trade on
    Delta. Study result: the first minute is taken by bots (median +18%, KRW +24%); KRW listings
    still drifted +1.3% to +1.9% on average over the next hour for late entries (n=52, noisy)."""
    import alerts
    # Delta's own list only: Binance futures is unreachable from shared cloud IPs (see docs/HOSTING.md)
    uni = [p["symbol"] for p in feeds.get(feeds.DELTA, "/products", contract_types="perpetual_futures")["result"]
           if p.get("state", "live") == "live"]
    delta_by_coin = {}
    for ds in uni:
        coin = ds[:-3] if ds.endswith("USD") else ds
        delta_by_coin[coin] = ds
        delta_by_coin[re.sub(r"^1000", "", coin)] = ds
    def fire(line):
        print(time.strftime("%H:%M:%S"), line, flush=True)
        alerts._beep("CONFIRMED")
        alerts._telegram(line)

    def upbit_poll(seen, first):
        j = _get(UPBIT_NOTICES, "/api/v1/announcements", os="web", page=1, per_page=20, category="trade")
        for n in j["data"]["notices"]:
            if n["id"] in seen:
                continue
            seen.add(n["id"])
            if first or NEW not in n["title"]:
                continue
            krw = "KRW" in n["title"]
            for tk in TICKER.findall(n["title"]):
                if tk in ("KRW", "USDT", "BTC"):
                    continue
                ds = delta_by_coin.get(tk) or delta_by_coin.get(re.sub(r"\d+$", "", tk))
                line = (f"UPBIT LISTING {'KRW ' if krw else ''}{tk} -> "
                        f"{('DELTA ' + ds) if ds else 'not on Delta'} | {n['title']}")
                if ds:
                    fire(line)
                else:
                    print(time.strftime("%H:%M:%S"), line, flush=True)

    def binance_poll(seen, first):
        b = _get("https://www.binance.com", "/bapi/composite/v1/public/cms/article/list/query",
                 type=1, catalogId=48, pageNo=1, pageSize=10)
        for art in b["data"]["catalogs"][0]["articles"]:
            if art["id"] in seen:
                continue
            seen.add(art["id"])
            if first:
                continue
            hits = [delta_by_coin[t] for t in TICKER.findall(art["title"]) if t in delta_by_coin]
            if hits and "Futures" not in art["title"]:
                fire(f"BINANCE LISTING {', '.join(hits)} | {art['title']}")

    # Each source runs on its own: one failing (e.g. a 403 from a cloud IP) never blocks the other.
    sources = {"upbit": dict(fn=upbit_poll, every=poll), "binance": dict(fn=binance_poll, every=10.0)}
    for s in sources.values():
        s.update(seen=set(), first=True, last=0.0, ok=0, err=0, last_err_print=0.0)
    print(f"watching Upbit + Binance listings; {len(uni)} Delta perps mapped", file=sys.stderr)
    last_report = time.time()
    while True:
        for name, s in sources.items():
            if time.time() - s["last"] < s["every"]:
                continue
            s["last"] = time.time()
            try:
                s["fn"](s["seen"], s["first"])
                s["first"] = False
                s["ok"] += 1
            except feeds.Banned:
                raise
            except Exception as e:
                s["err"] += 1
                if time.time() - s["last_err_print"] > 300:
                    s["last_err_print"] = time.time()
                    print(time.strftime("%H:%M:%S"), f"{name} poll error: {e}", file=sys.stderr, flush=True)
                s["last"] += 30                                  # back off this source a little
        if time.time() - last_report > 3600:
            last_report = time.time()
            print(time.strftime("%H:%M:%S"), "listing polls last hour: " + ", ".join(
                f"{n} ok {s['ok']} err {s['err']}" for n, s in sources.items()), file=sys.stderr, flush=True)
            for s in sources.values():
                s["ok"] = s["err"] = 0
        time.sleep(1.0)


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "study"
    {"fetch": fetch, "study": study, "watch": watch}[cmd]()
