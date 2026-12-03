"""Historical order-book depth and trader positioning from Binance's public archive, reduced to
hourly numbers, for the coin-days the v3 model marked hot (direction study, radar/direction.py).

    python radar/book_hist.py [share]     # default 0.20: hot = top 20% of pump + dump odds

Per coin-day (UTC) -> cache/bookh/<SYM>-<day>.npz:
    book [24, 10]   mean USD resting within -5%..-1% and +1%..+5% of the mid, per hour
    last [24, 10]   the same at the last snapshot of the hour
    met  [24, 5]    open interest (USD), top-trader long/short by accounts, by positions,
                    all-account long/short (hour end), taker buy/sell volume ratio (hour mean)
Liquidations have no archive; radar/recorder.py records them going forward.
"""
import datetime as dt
import io
import os
import sys
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

import lab
import lab_report as R

BASE = "https://data.binance.vision/data/futures/um/daily"
DIR = os.path.join(lab.ROOT, "cache", "bookh")
LEVELS = [-5, -4, -3, -2, -1, 1, 2, 3, 4, 5]


def _csv(kind, sym, day):
    url = f"{BASE}/{kind}/{sym}/{sym}-{kind}-{day}.zip"
    for attempt in range(3):
        try:
            data = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "generic-client"}), timeout=60).read()
            z = zipfile.ZipFile(io.BytesIO(data))
            return pd.read_csv(z.open(z.namelist()[0]))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
        except Exception:
            pass
    return None


def one(sym, day):
    path = os.path.join(DIR, f"{sym}-{day}.npz")
    if os.path.exists(path):
        return 0
    book, last, met = (np.full((24, 10), np.nan, np.float32), np.full((24, 10), np.nan, np.float32),
                       np.full((24, 5), np.nan, np.float32))
    b = _csv("bookDepth", sym, day)
    if b is not None and len(b):
        hr = pd.to_datetime(b["timestamp"]).dt.hour.to_numpy()
        lvl = b["percentage"].round().astype(int)
        g = b.assign(hr=hr, lvl=lvl).groupby(["hr", "lvl"])["notional"]
        for (h, l), v in g.mean().items():
            if l in LEVELS:
                book[h, LEVELS.index(l)] = v
        for (h, l), v in g.last().items():
            if l in LEVELS:
                last[h, LEVELS.index(l)] = v
    m = _csv("metrics", sym, day)
    if m is not None and len(m):
        t = pd.to_datetime(m["create_time"])
        hr = ((t.dt.hour * 60 + t.dt.minute - 1) // 60).to_numpy()      # a sample at hh:00 closes the hour before
        cols = ["sum_open_interest_value", "count_toptrader_long_short_ratio", "sum_toptrader_long_short_ratio",
                "count_long_short_ratio", "sum_taker_long_short_vol_ratio"]
        x = m[cols].apply(pd.to_numeric, errors="coerce").to_numpy()
        for h in range(24):
            k = hr == h
            if k.any():
                met[h, :4] = x[k][-1, :4]
                met[h, 4] = np.nanmean(x[k][:, 4])
    np.savez_compressed(path + ".tmp.npz", book=book, last=last, met=met)
    os.replace(path + ".tmp.npz", path)
    return 1


def hot_days(share):
    ds, pr, pan, dpan, fold, ti, ci, sel, ks, sc = R.setup()
    pick = R.signals(ds, pr, pr["up24"] + pr["dn24"], "hot", share, sel)
    day = (int(ds["t0"]) + (ti[pick] + 1) * 3600) // 86400
    pairs = set(zip(ci[pick].tolist(), day.tolist()))
    pairs |= {(c, d - 1) for c, d in pairs}
    return sorted((str(ds["syms"][c]), dt.datetime.fromtimestamp(d * 86400, dt.timezone.utc).strftime("%Y-%m-%d"))
                  for c, d in pairs)


if __name__ == "__main__":
    os.makedirs(DIR, exist_ok=True)
    todo = hot_days(float(sys.argv[1]) if len(sys.argv) > 1 else 0.20)
    print(f"{len(todo)} coin-days", flush=True)
    with ProcessPoolExecutor(12) as pool:              # parsing is CPU work: processes, not threads
        for k, f in enumerate([pool.submit(one, s, d) for s, d in todo], 1):
            f.result()
            if k % 500 == 0:
                print(f"  {k}/{len(todo)}", flush=True)
    print("done", flush=True)
