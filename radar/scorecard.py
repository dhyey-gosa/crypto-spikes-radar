"""Did the hourly watchlist call the day's blasts before they happened?

    python scorecard.py                 # today (IST), writes data/scorecard_<date>_*.csv
    python scorecard.py 2026-12-02      # a past day still inside the hourly cache

Replays the live watchlist hour by hour with the saved model (edge2_model.json) and the same
feature code as `edge2.py now`, then finds every blast that started that day and checks whether
the coin was on the top-20 list at or before the hour it started. Only hours after the model file
was written are scored, so nothing here was seen in training.

Blast (short): from the close of hour T, price trades +15% above it within the next 4 hours.
Blast (day):   +30% within the next 24 hours (only fully known for hours at least 24h old).
"""
import csv
import datetime as dt
import math
import os
import sys
import time

import edge2

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # repo root
OUT = os.path.join(ROOT, "data")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
H = 3600
TOP = 20
LEAD = 12                     # hours before the onset in which a listing counts as "called"
KINDS = {"short": (4, 0.15), "day": (24, 0.30)}


def ist(t):
    return dt.datetime.fromtimestamp(t, IST).strftime("%m-%d %H:%M")


def main(day=None):
    import json
    if day is None:
        print("updating the hourly cache (same as edge2.py now)...", file=sys.stderr)
        edge2.live_rank()
        day = dt.datetime.now(IST).strftime("%Y-%m-%d")
    d0 = int(dt.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=IST).timestamp())
    d1 = d0 + 86400
    trained = int(os.path.getmtime(edge2.MODEL)) // H * H + H
    start = max(d0, trained)
    models = json.load(open(edge2.MODEL))
    meta = json.load(open(os.path.join(edge2.HIST, "_meta.json")))

    rows_by_sym, rallies_by_sym, bars = {}, {}, {}
    for f in sorted(os.listdir(edge2.HIST)):
        if f.startswith("_") or not f.endswith(".json"):
            continue
        s = f[:-5]
        cd = edge2.load_coin(s)
        if cd is None:
            continue
        cd["onboard"] = meta.get("onboard", {}).get(s)
        rows, rallies = edge2.coin_rows(cd, need_labels=False, step=1)
        rallies_by_sym[s] = rallies
        rows_by_sym[s] = [r for r in rows if start - LEAD * H <= r["T"] < d1]
        bars[s] = cd
    edge2.add_market(rows_by_sym, rallies_by_sym, meta["tags"])

    # hour -> {sym: (rank, prob)} for the short-blast list (the one the scanner uses)
    by_T = {}
    for s, rows in rows_by_sym.items():
        for r in rows:
            by_T.setdefault(r["T"], []).append((edge2.score(models["short"], r), s))
    lists = {}
    for T, sc in by_T.items():
        sc.sort(reverse=True)
        lists[T] = {s: (k + 1, 1 / (1 + math.exp(-(z + math.log(0.25))))) for k, (z, s) in enumerate(sc[:TOP])}
    now = max(lists) if lists else start

    # blasts: first onset per coin, then skip to the peak before looking for another
    blasts = []
    for kind, (hz, rise) in KINDS.items():
        for s, cd in bars.items():
            t0, c, hi = cd["t0"], cd["c"], cd["hi"]
            i = max(0, (start - t0) // H - 1)
            while i < cd["n"]:
                T = t0 + (i + 1) * H                 # close of hour i
                if T >= d1:
                    break
                if T < start or c[i] <= 0:
                    i += 1
                    continue
                window = range(i + 1, min(cd["n"], i + 1 + hz))
                peak = max(window, key=lambda j: hi[j], default=None)
                if peak is not None and hi[peak] >= c[i] * (1 + rise):
                    hit = next(j for j in window if hi[j] >= c[i] * (1 + rise))
                    listed = [(Tl, lists[Tl][s][0]) for Tl in sorted(lists) if T - LEAD * H <= Tl <= T and s in lists[Tl]]
                    blasts.append(dict(kind=kind, coin=s.replace("USDT", ""), onset_ist=ist(T),
                                       entry=c[i], hit_ist=ist(t0 + (hit + 1) * H), peak=hi[peak],
                                       peak_gain=hi[peak] / c[i] - 1,
                                       on_list_at_onset=s in lists.get(T, {}),
                                       rank_at_onset=lists.get(T, {}).get(s, (None,))[0],
                                       first_listed_ist=ist(listed[0][0]) if listed else "",
                                       lead_hours=(T - listed[0][0]) // H if listed else "",
                                       best_rank=min(k for _, k in listed) if listed else "",
                                       called=bool(listed)))
                    i = peak + 1
                else:
                    i += 1

    # precision: of each hour's top 20, how many blasted (short) within 4h; vs all coins
    hits = tot = base_hits = base_tot = 0
    hours = []
    for T in sorted(lists):
        if T < start or T + 4 * H > now + H:
            continue
        def blasted(s):
            cd = bars[s]
            i = (T - cd["t0"]) // H - 1
            if i < 0 or i + 4 >= cd["n"] or cd["c"][i] <= 0:
                return None
            return max(cd["hi"][i + 1:i + 5]) >= cd["c"][i] * 1.15
        lst = [blasted(s) for s in lists[T]]
        allc = [blasted(s) for s in bars if (T - bars[s]["t0"]) // H - 1 >= 0]
        h, b = sum(x for x in lst if x), sum(x for x in allc if x)
        hits, tot = hits + h, tot + sum(x is not None for x in lst)
        base_hits, base_tot = base_hits + b, base_tot + sum(x is not None for x in allc)
        hours.append(dict(hour_ist=ist(T), top20=" ".join(f"{k}.{s.replace('USDT', '')}" for s, (k, _) in
                                                          sorted(lists[T].items(), key=lambda x: x[1][0])),
                          blasted_within_4h=h))

    os.makedirs(OUT, exist_ok=True)
    for name, rows in (("blasts", blasts), ("watchlist", hours)):
        path = os.path.join(OUT, f"scorecard_{day}_{name}.csv")
        with open(path, "w", newline="", encoding="utf-8") as fh:
            if rows:
                w = csv.DictWriter(fh, fieldnames=list(rows[0]))
                w.writeheader()
                for r in rows:
                    w.writerow({k: (f"{v:.6g}" if isinstance(v, float) else v) for k, v in r.items()})
        print("wrote", os.path.relpath(path, ROOT), file=sys.stderr)

    print(f"\n{day} IST, scored from {ist(start)} (model written {ist(trained - H)}) to {ist(now)}")
    for kind in KINDS:
        b = [x for x in blasts if x["kind"] == kind]
        if not b:
            print(f"\n{kind}: no blasts")
            continue
        c = [x for x in b if x["called"]]
        a = [x for x in b if x["on_list_at_onset"]]
        print(f"\n{kind} blasts (+{KINDS[kind][1]:.0%} in {KINDS[kind][0]}h): {len(b)} | on the list within "
              f"{LEAD}h before: {len(c)} ({len(c) / len(b):.0%}) | on the list at the onset hour: {len(a)}")
        for x in sorted(b, key=lambda x: -x["peak_gain"]):
            lead = f"{x['lead_hours']}h+" if x["lead_hours"] == LEAD else f"{x['lead_hours']}h"
            tag = (f"CALLED  listed from {x['first_listed_ist']} ({lead} early), best #{x['best_rank']}"
                   if x["called"] else "missed")
            print(f"  {x['coin']:10} onset {x['onset_ist']} @ {x['entry']:.5g}  peak +{x['peak_gain']:.0%}  {tag}")
    if tot:
        print(f"\nprecision: {hits}/{tot} top-20 slots blasted +15% within 4h ({hits / tot:.1%}) "
              f"vs {base_hits / max(base_tot, 1):.1%} for all coins ({hits / tot / max(base_hits / max(base_tot, 1), 1e-9):.1f}x)")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
