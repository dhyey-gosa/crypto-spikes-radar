"""What happens after a blast, when moves happen, and the pre-blast checklist.

    python radar/chop.py now        # live: first-blast setups and coins in post-blast ping-pong
    python radar/chop.py            # all three studies, writes data/aftermath_by_day.csv,
                                    # data/blast_hours_ist.csv, data/checklist_*.csv

1. Aftermath: after a +30%-in-24h blast, does the coin ping-pong for days (big range, no direction,
   still on 'top movers' lists)? Is the chop mean-reverting enough to fade?
2. Timing: IST hour and weekday of blast starts and of big hourly swings in the chop.
3. Checklist: the 8 conditions that most raise the blast rate (thresholds learned on the first 120
   days), then blast and dump rates by how many are lit, tested on the last 60 days.
"""
import csv
import datetime as dt
import json
import math
import os
import statistics as st
import sys
import time

import edge2

H = 3600
IST = 19800
ROOT = edge2.ROOT
OUT = os.path.join(ROOT, "data")
AFTER = 14                      # days of aftermath studied
FADE = 0.08                     # 4h move that counts as a swing to fade
COST = 0.0015
STEP = 2                        # checklist rows every 2h (memory)
med = lambda xs: st.median(xs) if xs else float("nan")
mean = lambda xs: sum(xs) / len(xs) if xs else float("nan")


def load_all():
    meta = json.load(open(os.path.join(edge2.HIST, "_meta.json")))
    coins = {}
    for f in sorted(os.listdir(edge2.HIST)):
        if f.startswith("_"):
            continue
        cd = edge2.load_coin(f[:-5])
        if cd:
            cd["onboard"] = meta.get("onboard", {}).get(cd["sym"])
            coins[cd["sym"]] = cd
    return coins, meta


def eff(c, a, b):
    """Efficiency ratio over closes a..b: |net log move| / sum of |hourly log moves|. 1 = straight line."""
    path = sum(abs(math.log(c[k] / c[k - 1])) for k in range(a + 1, b + 1) if c[k] > 0 and c[k - 1] > 0)
    return abs(math.log(c[b] / c[a])) / path if path > 0 and c[a] > 0 else float("nan")


def zigzag(hi, lo, a, b, th=0.08):
    """Number of th-sized reversals (up leg -> down leg or back) between a and b."""
    d, ext, hmax, lmin, swings = 0, 0.0, hi[a], lo[a], 0
    for k in range(a, b + 1):
        if d == 0:
            hmax, lmin = max(hmax, hi[k]), min(lmin, lo[k])
            if hi[k] >= lmin * (1 + th):
                d, ext = 1, hi[k]
            elif lo[k] <= hmax * (1 - th):
                d, ext = -1, lo[k]
        elif d == 1:
            ext = max(ext, hi[k])
            if lo[k] <= ext * (1 - th):
                swings, d, ext = swings + 1, -1, lo[k]
        else:
            ext = min(ext, lo[k])
            if hi[k] >= ext * (1 + th):
                swings, d, ext = swings + 1, 1, hi[k]
    return swings


MARKET_DAYS = set()             # UTC days where 20+ coins 'blast' together: market crash + rebound, not a coin blast


def market_days(coins, k=20):
    per = {}
    for cd in coins.values():
        for T in set(T // 86400 for T in edge2.rally_completions(cd["hi"], cd["lo"], cd["t0"])):
            per[T] = per.get(T, 0) + 1
    return {d for d, v in per.items() if v >= k}


def blasts(cd):
    """Blast events: +30% from a low to a later high within 24h, at least AFTER days apart.
    Returns [(start index = the low, completion index, peak index)]."""
    hi, lo, n = cd["hi"], cd["lo"], cd["n"]
    out, last = [], -10 ** 9
    for T in edge2.rally_completions(hi, lo, cd["t0"]):
        e = (T - cd["t0"]) // H - 1
        if T // 86400 in MARKET_DAYS or e - last < AFTER * 24:
            continue
        last = e
        s = min(range(max(0, e - 23), e + 1), key=lambda k: lo[k])
        p = max(range(e, min(n, e + 24)), key=lambda k: hi[k])
        out.append((s, e, p))
    return out


# ------------------------------------------------------------------ 1. aftermath

def aftermath(coins):
    by_day = {d: dict(rng=[], eff=[], vol=[], vs_peak=[], vs_base=[], mover=[], rally=[]) for d in range(-1, AFTER + 1)}
    swings_before, swings_after, fade_after, fade_normal = [], [], [], []
    trend_lists = dict(post=0, other=0, post_next=[], other_next=[])
    in_after = {}
    n_ev = 0
    for sym, cd in coins.items():
        hi, lo, c, qv, n = cd["hi"], cd["lo"], cd["c"], cd["qv"], cd["n"]
        marks = bytearray(n)
        for s, e, p in blasts(cd):
            if s < 14 * 24 + 24 or p + (AFTER + 1) * 24 + 1 >= n:
                continue
            n_ev += 1
            base_days = [(s - 24 * (k + 1), s - 24 * k) for k in range(14)]
            b_rng = med([max(hi[a:b]) / min(lo[a:b]) - 1 for a, b in base_days if min(lo[a:b]) > 0])
            b_vol = mean([sum(qv[a:b]) for a, b in base_days]) or float("nan")
            base_px, peak_px = c[s - 1] if s else lo[s], hi[p]
            swings_before.append(zigzag(hi, lo, s - 14 * 24, s - 1))
            swings_after.append(zigzag(hi, lo, p + 24, p + AFTER * 24))
            for d in range(-1, AFTER + 1):
                a, b = (s - 24, s) if d == -1 else (p, p + 24) if d == 0 else (p + 24 * d, p + 24 * (d + 1))
                lo_ab = min(lo[a:b])
                if lo_ab <= 0 or b_rng != b_rng or b_rng <= 0:
                    continue
                x = by_day[d]
                x["rng"].append((max(hi[a:b]) / lo_ab - 1) / b_rng)
                x["eff"].append(eff(c, a, b - 1))
                x["vol"].append(sum(qv[a:b]) / b_vol if b_vol and b_vol > 0 else float("nan"))
                x["vs_peak"].append(c[b - 1] / peak_px - 1)
                x["vs_base"].append(c[b - 1] / base_px - 1)
                # would a 'top movers' screen (24h change >= 10% either way) show it at the day's close?
                x["mover"].append(abs(c[b - 1] / c[b - 25] - 1) >= 0.10)
                x["rally"].append(any(t for t in edge2.rally_completions(hi[a:b], lo[a:b], 0)))
            for k in range(p + 24, p + AFTER * 24 + 1):
                marks[k] = 1
        in_after[sym] = marks
        # fade the 4h swing: short after +8% in 4h, long after -8%; hold 4h
        for i in range(200, n - 4):
            if c[i - 4] <= 0 or c[i] <= 0:
                continue
            r4 = c[i] / c[i - 4] - 1
            if abs(r4) < FADE:
                continue
            ret = (c[i + 4] / c[i] - 1) * (-1 if r4 > 0 else 1) - COST
            (fade_after if marks[i] else fade_normal).append(ret)
    # 'top movers' lists: every hour, the 10 coins with the biggest |24h change|. Who are they?
    t_lo = max(cd["t0"] for cd in coins.values()) + 200 * H
    t_hi = min(cd["t0"] + (cd["n"] - 25) * H for cd in coins.values())
    for T in range(t_lo, t_hi, H):
        rows = []
        for sym, cd in coins.items():
            i = (T - cd["t0"]) // H
            c = cd["c"]
            if c[i - 24] > 0 and c[i] > 0:
                rows.append((abs(c[i] / c[i - 24] - 1), sym, i))
        rows.sort(reverse=True)
        for _, sym, i in rows[:10]:
            cd = coins[sym]
            post = in_after[sym][i]
            trend_lists["post" if post else "other"] += 1
            trend_lists["post_next" if post else "other_next"].append(
                (eff(cd["c"], i, i + 24), max(cd["hi"][i + 1:i + 25]) / cd["c"][i] - 1,
                 min(cd["lo"][i + 1:i + 25]) / cd["c"][i] - 1))

    print(f"\n=== 1. AFTERMATH of {n_ev} coin-specific blasts (+30% in 24h, 180 days, 200 coins) ===")
    print("day  range vs normal  efficiency  volume vs normal  close vs peak  close vs pre-blast  "
          "on movers list  new +30% rally")
    rows = []
    for d, x in by_day.items():
        lab = "pre" if d == -1 else "blast" if d == 0 else f"+{d}"
        r = dict(day=lab, n=len(x["rng"]), range_x_normal=round(med(x["rng"]), 2), efficiency=round(med(x["eff"]), 3),
                 volume_x_normal=round(med([v for v in x["vol"] if v == v]), 2),
                 close_vs_peak=round(med(x["vs_peak"]), 3), close_vs_preblast=round(med(x["vs_base"]), 3),
                 pct_on_movers_list=round(mean(x["mover"]), 3), pct_new_rally=round(mean(x["rally"]), 3))
        rows.append(r)
        print(f"{lab:>5}  {r['range_x_normal']:8.2f}x  {r['efficiency']:10.3f}  {r['volume_x_normal']:12.2f}x  "
              f"{r['close_vs_peak']:+12.1%}  {r['close_vs_preblast']:+14.1%}  {r['pct_on_movers_list']:12.0%}  "
              f"{r['pct_new_rally']:12.1%}")
    normal_eff = []
    for cd in list(coins.values())[:200]:
        for a in range(400, cd["n"] - 24, 24 * 7):
            normal_eff.append(eff(cd["c"], a, a + 23))
    print(f"normal day efficiency (all coins, weekly samples): {med(normal_eff):.3f}")
    print(f"8% swings: 14 days before the blast median {med(swings_before)}, "
          f"days +1..+{AFTER} median {med(swings_after)}  (mean {mean(swings_before):.1f} -> {mean(swings_after):.1f})")
    for name, xs in (("post-blast chop", fade_after), ("normal times", fade_normal)):
        print(f"fade an 8%/4h swing, hold 4h, {name:16}: n={len(xs):6}  avg {mean(xs):+.2%}  "
              f"win {sum(x > 0 for x in xs) / max(1, len(xs)):.0%}")
    tot = trend_lists["post"] + trend_lists["other"]
    print(f"hourly top-10 |24h change| list: {trend_lists['post'] / tot:.0%} of slots are coins 1-{AFTER} days "
          f"after a blast (they are ~{sum(m.count(1) for m in in_after.values()) / sum(len(m) for m in in_after.values()):.0%} of coin-hours)")
    for k in ("post_next", "other_next"):
        xs = trend_lists[k]
        print(f"   next 24h for {'post-blast' if k == 'post_next' else 'other':10} movers: efficiency {med([x[0] for x in xs]):.3f}  "
              f"+15% reached {mean([x[1] >= .15 for x in xs]):.0%}  -15% reached {mean([x[2] <= -.15 for x in xs]):.0%}")
    with open(os.path.join(OUT, "aftermath_by_day.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return in_after


# ------------------------------------------------------------------ 2. timing

def timing(coins, in_after):
    start_h, peak_h, dow = [0] * 24, [0] * 24, [0] * 7
    swing_after, swing_norm, hours_after, hours_norm = [0] * 24, [0] * 24, [0] * 24, [0] * 24
    events = []
    for sym, cd in coins.items():
        c, t0 = cd["c"], cd["t0"]
        for s, e, p in blasts(cd):
            # the explosive hour: biggest close-to-close gain after the low, up to the completion
            k = max(range(s + 1, e + 1), key=lambda k: c[k] / c[k - 1] if c[k - 1] > 0 else 0) if e > s else e
            events.append((sym, t0 + k * H, t0 + p * H))
    same = {}
    for _, t, _ in events:
        same[t // 86400] = same.get(t // 86400, 0) + 1
    for sym, t, tp in events:
        start_h[((t + IST) // H) % 24] += 1
        dow[dt.datetime.fromtimestamp(t + IST, dt.timezone.utc).weekday()] += 1
        peak_h[((tp + IST) // H) % 24] += 1
    for sym, cd in coins.items():
        c, t0 = cd["c"], cd["t0"]
        marks = in_after[sym]
        for i in range(1, cd["n"]):
            h = ((t0 + i * H + IST) // H) % 24
            big = c[i - 1] > 0 and abs(c[i] / c[i - 1] - 1) >= 0.04
            if marks[i]:
                hours_after[h] += 1
                swing_after[h] += big
            else:
                hours_norm[h] += 1
                swing_norm[h] += big
    n = sum(start_h)
    ra = sum(swing_after) / sum(hours_after)
    rn = sum(swing_norm) / sum(hours_norm)
    print(f"\n=== 2. TIMING (IST). lift = share of events in that hour vs a flat 1/24 ===")
    print("hour  blast burst  blast peak  4% hourly swings in chop  4% swings normal")
    rows = []
    for h in range(24):
        r = dict(bar_start_ist=f"{h:02d}:30", blast_burst=start_h[h], burst_lift=round(start_h[h] * 24 / n, 2),
                 blast_peak=peak_h[h], peak_lift=round(peak_h[h] * 24 / sum(peak_h), 2),
                 chop_swing_lift=round(swing_after[h] / max(1, hours_after[h]) / ra, 2),
                 normal_swing_lift=round(swing_norm[h] / max(1, hours_norm[h]) / rn, 2))
        rows.append(r)
        bar = "#" * int(r["burst_lift"] * 10)
        print(f"{h:02d}:30  {start_h[h]:4} x{r['burst_lift']:.2f}  {peak_h[h]:4} x{r['peak_lift']:.2f}   "
              f"x{r['chop_swing_lift']:.2f}   x{r['normal_swing_lift']:.2f}   {bar}")
    print("weekday (IST) of the burst: " + "  ".join(
        f"{d} {v} (x{v * 7 / n:.2f})" for d, v in zip(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"], dow)))
    print(f"4% hourly swing rate: chop {ra:.1%} of hours vs normal {rn:.1%}")
    with open(os.path.join(OUT, "blast_hours_ist.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


# ------------------------------------------------------------------ 3. checklist

def checklist(coins, meta, k=8, test_days=60):
    rows_by, rallies = {}, {}
    for sym, cd in coins.items():
        rows, ral = edge2.coin_rows(cd, need_labels=True, step=STEP)
        hi, lo, c, t0 = cd["hi"], cd["lo"], cd["c"], cd["t0"]
        for r in rows:
            i = (r["T"] - t0) // H - 1
            r["dump"] = min(lo[i + 1:i + 5]) / c[i] - 1 <= -0.15
            r["sym"] = sym
        rows_by[sym], rallies[sym] = rows, ral
    edge2.add_market(rows_by, rallies, meta["tags"])
    allr = [r for rs in rows_by.values() for r in rs]
    cut = max(r["T"] for r in allr) - test_days * 86400
    train = [r for r in allr if r["T"] < cut]
    test = [r for r in allr if r["T"] >= cut]
    base = mean([r["short"] for r in train])
    import bisect
    cands = []
    for f in edge2.FEATURES:
        vals = sorted(r[f] for r in train if r[f] == r[f])
        if len(vals) < 1000:
            continue
        edges = [vals[len(vals) * q // 10] for q in range(1, 10)]
        if edges[0] == edges[-1]:
            continue
        cnt, pos = [0] * 10, [0] * 10
        for r in train:
            v = r[f]
            if v == v:
                j = bisect.bisect_right(edges, v)
                cnt[j] += 1
                pos[j] += r["short"]
        best = None
        for j in range(10):
            if cnt[j] < len(train) // 25:
                continue
            lift = pos[j] / cnt[j] / base
            if best is None or lift > best[0]:
                best = (lift, -math.inf if j == 0 else edges[j - 1], math.inf if j == 9 else edges[j])
        if best:
            cands.append((best[0], f, best[1], best[2]))
    cands.sort(reverse=True)
    # skip near-duplicates (e.g. ret24 and rng24 light up on the same rows)
    chosen = []
    for lift, f, a, b in cands:
        on = lambda r, f=f, a=a, b=b: r[f] == r[f] and a <= r[f] < b
        dup = False
        for _, g, ga, gb in chosen:
            both = sum(1 for r in train[::7] if on(r) and r[g] == r[g] and ga <= r[g] < gb)
            one = sum(1 for r in train[::7] if on(r))
            if one and both / one > 0.7:
                dup = True
                break
        if not dup:
            chosen.append((lift, f, a, b))
        if len(chosen) == k:
            break
    print(f"\n=== 3. PRE-BLAST CHECKLIST (thresholds from first {len(set(r['T'] for r in train)) * STEP // 24} days, "
          f"tested on last {test_days}) ===")
    print(f"base rate +15% within 4h (train): {base:.2%}")
    for lift, f, a, b in chosen:
        print(f"  x{lift:4.1f}  {f:22} in [{a:.4g}, {b:.4g})")
    for r in allr:
        r["flags"] = sum(1 for _, f, a, b in chosen if r[f] == r[f] and a <= r[f] < b)
    print("\nflags lit  coin-hours  +15% in 4h  -15% in 4h   (test period, out of sample)")
    out = []
    t_base_up, t_base_dn = mean([r["short"] for r in test]), mean([r["dump"] for r in test])
    for m in range(k + 1):
        sub = [r for r in test if r["flags"] == m]
        if not sub:
            continue
        up, dn = mean([r["short"] for r in sub]), mean([r["dump"] for r in sub])
        out.append(dict(flags=m, coin_hours=len(sub), pump_15pct_4h=round(up, 4), dump_15pct_4h=round(dn, 4),
                        pump_lift=round(up / t_base_up, 1), dump_lift=round(dn / t_base_dn, 1)))
        print(f"{m:9}  {len(sub):10}  {up:9.2%} (x{up / t_base_up:4.1f})  {dn:9.2%} (x{dn / t_base_dn:4.1f})")
    # fresh vs persistent: 6+ flags now, but 3 or fewer 12h earlier
    key = {(r["sym"], r["T"]): r["flags"] for r in allr}
    fresh, old = [], []
    for r in test:
        if r["flags"] >= 6:
            prev = key.get((r["sym"], r["T"] - 12 * H))
            if prev is not None:
                (fresh if prev <= 3 else old).append(r)
    for name, sub in (("just lit (<=3 flags 12h ago)", fresh), ("lit for 12h+", old)):
        print(f"6+ flags, {name:30}: n={len(sub):5}  +15% {mean([r['short'] for r in sub]):.1%}  "
              f"-15% {mean([r['dump'] for r in sub]):.1%}")
    # first blast: coins with no +30% rally in the last 7 days. The rally-history flags cannot fire,
    # so count only the other rules.
    other = [x for x in chosen if x[1] not in ("hrs_since_rally", "n_rally30", "n_rally90")]
    quiet = [r for r in test if not (r["hrs_since_rally"] == r["hrs_since_rally"] and r["hrs_since_rally"] < 168)]
    print(f"\nFIRST BLAST (no +30% rally in 7 days), {len(other)} non-history flags, test period:")
    fb = []
    qu, qd = mean([r["short"] for r in quiet]), mean([r["dump"] for r in quiet])
    for m in range(len(other) + 1):
        sub = [r for r in quiet if sum(1 for _, f, a, b in other if r[f] == r[f] and a <= r[f] < b) == m]
        if not sub:
            continue
        up, dn = mean([r["short"] for r in sub]), mean([r["dump"] for r in sub])
        fb.append(dict(flags=m, coin_hours=len(sub), pump_15pct_4h=round(up, 4), dump_15pct_4h=round(dn, 4)))
        print(f"{m:9}  {len(sub):10}  +15% {up:6.2%} (x{up / qu:4.1f})  -15% {dn:6.2%} (x{dn / qd:4.1f})")
    with open(os.path.join(OUT, "checklist_first_blast.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(fb[0]))
        w.writeheader()
        w.writerows(fb)
    # how early: for test-period blasts (first hour the 4h label turns on), when did >=K flags first light?
    lead = {4: [], 5: [], 6: []}
    for sym, rs in rows_by.items():
        rs = [r for r in rs if r["T"] >= cut]
        for j, r in enumerate(rs):
            if not r["short"] or (j and rs[j - 1]["short"]):
                continue
            for K in lead:
                hrs = None
                for back in range(0, 24 // STEP + 1):
                    if j - back < 0 or rs[j - back]["T"] != r["T"] - back * STEP * H:
                        break
                    if rs[j - back]["flags"] >= K:
                        hrs = back * STEP
                lead[K].append(hrs)
    for K, xs in lead.items():
        got = [x for x in xs if x is not None]
        print(f">= {K} flags lit in the 24h before the 4h blast window: {len(got) / len(xs):.0%} of {len(xs)} blasts, "
              f"median {med(got)}h before")
    with open(os.path.join(OUT, "checklist_rules.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["feature", "from", "to", "train_lift"])
        for lift, f, a, b in chosen:
            w.writerow([f, a, b, round(lift, 2)])
    with open(os.path.join(OUT, "checklist_test.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)


# ------------------------------------------------------------------ live

HISTORY_RULES = ("hrs_since_rally", "n_rally30", "n_rally90")


def now():
    """Live: coins setting up a FIRST blast (quiet coin, 4+ of the non-history conditions lit) and
    coins in post-blast ping-pong (blasted in the last 14 days: two-way, ignore the movers lists)."""
    rules = [(r["feature"], float(r["from"]), float(r["to"]))
             for r in csv.DictReader(open(os.path.join(OUT, "checklist_rules.csv")))]
    other = [x for x in rules if x[0] not in HISTORY_RULES]
    hours = {r["bar_start_ist"][:2]: r for r in csv.DictReader(open(os.path.join(OUT, "blast_hours_ist.csv")))}
    lit = lambda r, rs: [f for f, a, b in rs if r.get(f) == r.get(f) and r.get(f) is not None and a <= r[f] < b]
    _, T, n = edge2.live_rank()
    h = ((T - H + IST) // H) % 24                  # the bar that just closed
    print(f"{n} coins at {time.strftime('%Y-%m-%d %H:%M', time.localtime(T))} IST | "
          f"last bar {h:02d}:30 IST blast lift x{hours[f'{h:02d}']['burst_lift']}, "
          f"next x{hours[f'{(h + 1) % 24:02d}']['burst_lift']}")
    setup, chop = [], []
    for sym, rs in edge2.LAST_ROWS.items():
        r = rs[-1]
        hs = r["hrs_since_rally"]
        if hs == hs and hs < AFTER * 24:
            chop.append((hs, sym, r, len(lit(r, rules))))
            continue
        on = lit(r, other)
        if len(on) >= 4:
            before = len(lit(rs[0], other)) if len(rs) == 13 else None
            setup.append((len(on), sym, r, on, before))
    print(f"\nFIRST-BLAST SETUPS (no +30% rally in 7d, conditions lit out of {len(other)}). Test period: "
          f"5 lit -> +15%/4h 5.2% vs -15% 0.4%; 6 lit -> 8.3% vs 0.0% (base 0.2%)")
    for k, sym, r, on, before in sorted(setup, key=lambda x: (-x[0], x[1])):
        tag = "JUST LIT" if before is not None and before <= 3 else ""
        print(f"  {k}/{len(other)} {sym:16} 24h {r['ret24']:+6.1%}  range24 {r['rng24']:5.1%}  {tag:8}  {' '.join(on)}")
    if not setup:
        print("  none right now")
    print(f"\nPOST-BLAST PING-PONG (blasted in the last {AFTER} days: big two-way swings, no edge either way)")
    for hs, sym, r, k in sorted(chop)[:25]:
        print(f"  {sym:16} blast {hs / 24:4.1f}d ago  24h {r['ret24']:+6.1%}  range24 {r['rng24']:5.1%}  flags {k}/8")


if __name__ == "__main__":
    if sys.argv[1:] == ["now"]:
        now()
        sys.exit()
    which = sys.argv[1:] or ["aftermath", "timing", "checklist"]
    coins, meta = load_all()
    MARKET_DAYS.update(market_days(coins))
    print(f"{len(coins)} coins loaded; market-wide days excluded: "
          + ", ".join(dt.datetime.fromtimestamp(d * 86400, dt.timezone.utc).strftime("%d %b") for d in sorted(MARKET_DAYS)))
    in_after = aftermath(coins) if ("aftermath" in which or "timing" in which) else None
    if "timing" in which:
        timing(coins, in_after)
    if "checklist" in which:
        checklist(coins, meta)
