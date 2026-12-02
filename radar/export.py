"""Turn the research caches into the CSV datasets in data/.

    python radar/export.py            # everything below except the live watchlist
    python radar/export.py --live     # also refresh data/watchlist_latest.csv (updates the cache, ~2 min)

Inputs come from the studies (cache/ is not in git): orderflow.py, waves.py, listings.py fetch.
"""
import csv
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CACHE = os.path.join(ROOT, "cache")
DATA = os.path.join(ROOT, "data")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def ist(t):
    return dt.datetime.fromtimestamp(t, IST).strftime("%Y-%m-%d %H:%M")


def write(name, rows, fields):
    path = os.path.join(DATA, name)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: (f"{v:.6g}" if isinstance(v, float) else v) for k, v in r.items()})
    print(f"  {name}: {len(rows)} rows")


def orderflow():
    p = os.path.join(CACHE, "bookdepth", "_samples.json")
    if not os.path.exists(p):
        return
    rows = [dict(coin=s["sym"].replace("USDT", ""), hour_ist=ist(s["T"]), blast_next_4h=int(bool(s["y"])),
                 depth_vol=s["depth_vol"], ask_change_vs_6h=s["ask_chg"], bid_change_vs_6h=s["bid_chg"],
                 imbalance_1pct=s["imb1"], imbalance_5pct=s["imb5"], taker_buy_sell_ratio=s["taker"],
                 top_trader_ls_change=s["top_ls"])
            for s in json.load(open(p))]
    write("orderflow_samples.csv", rows, list(rows[0]))


def waves():
    p = os.path.join(CACHE, "waves_trades.json")
    if not os.path.exists(p):
        return
    rows = [dict(strategy=name, coin=sym.replace("USDT", ""), entry_ist=ist(t_in), exit_ist=ist(t_out),
                 return_after_costs=ret)
            for name, trades in json.load(open(p)).items() for t_in, ret, sym, t_out in trades]
    write("waves_trades.csv", rows, list(rows[0]))


def upbit():
    p = os.path.join(CACHE, "listings", "upbit.json")
    if not os.path.exists(p):
        return
    rows = []
    for e in json.load(open(p, encoding="utf-8")):
        bars = e["bars"]
        k = next((i for i, b in enumerate(bars) if b[0] >= e["t"] // 60 * 60), None)
        if k is None or k < 30 or k + 61 > len(bars):
            continue
        base = bars[k - 1][4]
        rows.append(dict(announced_ist=ist(e["t"]), ticker=e["ticker"], binance_perp=e["sym"],
                         krw_market=int("KRW" in e["markets"]), markets=e["markets"],
                         move_30m_before=base / bars[k - 30][4] - 1,
                         high_in_announcement_minute=bars[k][2] / base - 1,
                         close_of_announcement_minute=bars[k][4] / base - 1,
                         best_within_60m=max(b[2] for b in bars[k:k + 60]) / base - 1,
                         close_after_60m=bars[k + 60][4] / base - 1))
    write("upbit_listings.csv", rows, list(rows[0]))


def watchlist_latest():
    sys.path.insert(0, HERE)
    import edge2
    out, T, n = edge2.live_rank()
    keys = ("ret24", "rng24", "log_qv24", "funding", "oi72", "dist7", "n_rally90", "hrs_since_rally")
    rows = [dict(hour_ist=ist(T), model=label, rank=k, coin=s.replace("USDT", ""), blast_probability=p,
                 **{f: r.get(f) for f in keys})
            for label, picks in out.items() if label in ("short", "day", "long") for k, s, p, r in picks]
    write("watchlist_latest.csv", rows, list(rows[0]))


def main():
    os.makedirs(DATA, exist_ok=True)
    print("exporting to data/")
    orderflow()
    waves()
    upbit()
    if "--live" in sys.argv:
        watchlist_latest()


if __name__ == "__main__":
    main()
