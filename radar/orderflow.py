"""Order-book depth before blasts: event study on Binance's public archive (data.binance.vision).

    python orderflow.py [days]     # default 60

bookDepth files hold the futures order book's cumulative depth within +-1..5% of mid, every ~30s.
For every short blast (high within the next 4h >= +15%, first one in 12h) in the last `days`, and for
control coin-days, we aggregate the book per hour and ask: in the hour BEFORE, does the book look
different? Features (hour T-1..T):
    imb1  = ask depth within 1% / bid depth within 1%      (< 1: asks thin vs bids)
    imb5  = same within 5%
    ask_chg = ask1 last hour / ask1 over the 6 hours before (ask liquidity thinning)
    bid_chg = bid1 last hour / bid1 over the 6 hours before (bids building)
    depth_vol = (ask1 + bid1) / last hour quote volume       (thin book relative to activity)
    taker = taker buy/sell volume ratio, last hour (metrics file)
    top_ls = top-trader long/short position ratio change over 6h (metrics file)
Downloaded zips are parsed as CSV and deleted; only hourly aggregates are kept.
"""
import csv
import datetime as dt
import io
import json
import os
import random
import statistics as st
import sys
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor

import edge2

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # repo root
OUT = os.path.join(ROOT, "cache", "bookdepth")
BASE = "https://data.binance.vision/data/futures/um/daily"
H = 3600


def _zip_rows(kind, sym, day):
    url = f"{BASE}/{kind}/{sym}/{sym}-{kind}-{day}.zip"
    req = urllib.request.Request(url, headers={"User-Agent": "generic-client"})
    try:
        data = urllib.request.urlopen(req, timeout=60).read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    z = zipfile.ZipFile(io.BytesIO(data))
    return list(csv.reader(io.TextIOWrapper(z.open(z.namelist()[0]), encoding="utf-8")))


def hourly_book(sym, day):
    """{hour_epoch: {ask1,bid1,ask5,bid5,taker,top_ls,oi}} for one UTC day, cached."""
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, f"{sym}-{day}.json")
    if os.path.exists(path):
        with open(path) as fh:
            return {int(k): v for k, v in json.load(fh).items()}
    rows = _zip_rows("bookDepth", sym, day)
    if rows is None:
        out = {}
    else:
        acc = {}
        for r in rows[1:]:
            t = int(dt.datetime.fromisoformat(r[0]).replace(tzinfo=dt.timezone.utc).timestamp()) // H * H
            lvl = int(float(r[1]))
            if lvl in (1, -1, 5, -5):
                a = acc.setdefault(t, {1: [], -1: [], 5: [], -5: []})
                a[lvl].append(float(r[3]))
        out = {t: {"ask1": st.mean(a[1]), "bid1": st.mean(a[-1]), "ask5": st.mean(a[5]), "bid5": st.mean(a[-5])}
               for t, a in acc.items() if all(a.values())}
        m = _zip_rows("metrics", sym, day) or []
        tk = {}
        for r in m[1:]:
            t = int(dt.datetime.fromisoformat(r[0]).replace(tzinfo=dt.timezone.utc).timestamp())
            h = (t - 1) // H * H                          # a sample stamped at hh:00 closes the previous hour
            try:
                tk.setdefault(h, []).append((float(r[7]), float(r[5])))
            except (ValueError, IndexError):
                pass
        for h, v in tk.items():
            if h in out:
                out[h]["taker"] = st.mean(x for x, _ in v)
                out[h]["top_ls"] = v[-1][1]
    with open(path, "w") as fh:
        json.dump(out, fh)
    return out


def events(days):
    """Short-blast onsets from the hourly cache: (sym, T) where the high within T..T+4h >= +15%
    over the close before T, and none in the previous 12h."""
    ev, all_coins = [], []
    end = None
    for cd in edge2_coins():
        all_coins.append(cd["sym"])
        n, c, hi, t0 = cd["n"], cd["c"], cd["hi"], cd["t0"]
        end = max(end or 0, t0 + n * H)
        last = -99
        for i in range(n - 5):
            T = t0 + (i + 1) * H
            if T < t0 + n * H - days * 86400:
                continue
            if max(hi[i + 1:i + 5]) / c[i] - 1 >= 0.15:
                if i - last > 12:
                    ev.append((cd["sym"], T))
                last = i
    return ev, all_coins


def edge2_coins():
    import glob
    for p in sorted(glob.glob(os.path.join(edge2.HIST, "*.json"))):
        s = os.path.basename(p)[:-5]
        if not s.startswith("_"):
            cd = edge2.load_coin(s)
            if cd:
                yield cd


def main():
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    ev, coins = events(days)
    ev = [(s, T) for s, T in ev if dt.datetime.fromtimestamp(T, dt.timezone.utc).hour >= 8]
    rnd = random.Random(3)
    need = set()
    for s, T in ev:
        day = dt.datetime.fromtimestamp(T, dt.timezone.utc).strftime("%Y-%m-%d")
        need.add((s, day))
        for c in rnd.sample(coins, 2):
            need.add((c, day))
    print(f"{len(ev)} short-blast onsets (hour >= 08 UTC) in {days} days; downloading {len(need)} coin-days",
          file=sys.stderr, flush=True)
    books = {}
    with ThreadPoolExecutor(8) as pool:
        futs = {k: pool.submit(hourly_book, *k) for k in need}
        for k, f in futs.items():
            try:
                books[k] = f.result()
            except Exception as e:
                print("  fail", k, e, file=sys.stderr)
    # hourly quote volume and labels from the hourly cache
    vol, lab = {}, {}
    evset = set(ev)
    for cd in edge2_coins():
        if not any(k[0] == cd["sym"] for k in books):
            continue
        for i in range(cd["n"] - 5):
            T = cd["t0"] + (i + 1) * H
            vol[(cd["sym"], T)] = cd["qv"][i]
            lab[(cd["sym"], T)] = (cd["sym"], T) in evset
            lab[(cd["sym"], T, "any")] = max(cd["hi"][i + 1:i + 5]) / cd["c"][i] - 1 >= 0.15
    samples = []
    for (s, day), bk in books.items():
        for T0 in bk:
            T = T0 + H                                        # features from the hour ending at T
            prev6 = [bk.get(T0 - k * H) for k in range(1, 7)]
            if (s, T) not in lab or None in prev6 or dt.datetime.fromtimestamp(T0, dt.timezone.utc).hour < 7:
                continue
            if lab[(s, T, "any")] and not lab[(s, T)]:
                continue                                      # inside an ongoing blast: not an onset, not a control
            b = bk[T0]
            a6 = st.mean(p["ask1"] for p in prev6)
            b6 = st.mean(p["bid1"] for p in prev6)
            v = vol.get((s, T - H)) or 0
            samples.append({
                "sym": s, "T": T, "y": lab[(s, T)],
                "imb1": b["ask1"] / b["bid1"], "imb5": b["ask5"] / b["bid5"],
                "ask_chg": b["ask1"] / a6 if a6 else None, "bid_chg": b["bid1"] / b6 if b6 else None,
                "depth_vol": (b["ask1"] + b["bid1"]) / v if v else None,
                "taker": b.get("taker"),
                "top_ls": (b["top_ls"] / prev6[-1]["top_ls"] - 1) if b.get("top_ls") and prev6[-1].get("top_ls") else None,
            })
    print(f"samples {len(samples)}, onsets {sum(s['y'] for s in samples)}")
    mid = st.median(s["T"] for s in samples)
    for f in ("imb1", "imb5", "ask_chg", "bid_chg", "depth_vol", "taker", "top_ls"):
        vals = sorted(s[f] for s in samples if s[f] is not None)
        if len(vals) < 200:
            continue
        edges = [vals[int(len(vals) * k / 5)] for k in range(1, 5)]
        line = []
        for half in (0, 1):
            hv = [s for s in samples if (s["T"] >= mid) == half and s[f] is not None]
            base = sum(s["y"] for s in hv) / len(hv)
            cells = []
            for q in range(5):
                sub = [s for s in hv if sum(s[f] >= e for e in edges) == q]
                cells.append(sum(s["y"] for s in sub) / len(sub) / base if sub and base else 0)
            line.append(" ".join(f"{x:4.1f}" for x in cells))
        print(f"  {f:10} Q1..Q5 lift  " + "  |  ".join(line) +
              f"    edges {', '.join(f'{e:.3g}' for e in edges)}")
    json.dump(samples, open(os.path.join(OUT, "_samples.json"), "w"))


if __name__ == "__main__":
    main()
