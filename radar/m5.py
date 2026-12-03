"""A year of 5-minute Binance futures bars for the coins that are liquid on Delta (v3 trigger study).

    python radar/m5.py [days]      # default 365 -> cache/m5/<SYM>.npz (t, o, h, l, c, qv, buy)
"""
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

import feeds
import lab

DIR = os.path.join(lab.ROOT, "cache", "m5")


def liquid_coins(min_share=0.05):
    ds = np.load(os.path.join(lab.LAB, "ds.npz"))
    ci, ti, dv = ds["ci"], ds["ti"], ds["dv24"]
    recent = ti >= ti.max() - 365 * 24
    out = []
    for j, s in enumerate(ds["syms"]):
        m = recent & (ci == j)
        if m.any() and (dv[m] >= 150_000).mean() >= min_share:
            out.append(str(s))
    return out


def fetch(sym, start, end):
    path = os.path.join(DIR, sym + ".npz")
    if os.path.exists(path):
        return 0
    rows, a = [], start
    while a < end:
        j = feeds.get(feeds.BINANCE, "/fapi/v1/klines", symbol=sym, interval="5m", startTime=a * 1000, limit=1000)
        if not j:
            break
        rows += [(k[0] // 1000, float(k[1]), float(k[2]), float(k[3]), float(k[4]), float(k[7]), float(k[10])) for k in j]
        if len(j) < 1000:
            break
        a = j[-1][0] // 1000 + 300
    if not rows:
        return 0
    x = np.array(rows)
    np.savez_compressed(path + ".tmp.npz", t=x[:, 0].astype(np.int64), o=x[:, 1], h=x[:, 2], l=x[:, 3], c=x[:, 4],
                        qv=x[:, 5].astype(np.float32), buy=x[:, 6].astype(np.float32))
    os.replace(path + ".tmp.npz", path)
    return len(rows)


if __name__ == "__main__":
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 365
    os.makedirs(DIR, exist_ok=True)
    end = int(time.time()) // 300 * 300
    coins = liquid_coins()
    print(f"{len(coins)} coins liquid on Delta", flush=True)
    with ThreadPoolExecutor(int(os.environ.get("M5_WORKERS", "6"))) as pool:
        for k, (s, f) in enumerate([(s, pool.submit(fetch, s, end - days * 86400, end)) for s in coins], 1):
            try:
                f.result()
            except Exception as e:
                print(f"  {s}: {e}", flush=True)
            if k % 10 == 0:
                print(f"  {k}/{len(coins)}", flush=True)
    print("done", flush=True)
