"""Spike detector. Pure functions over 5m bars, no I/O.

A bar is [open_time_s, open, high, low, close, quote_volume] with an optional 7th field,
taker-buy quote volume (Binance gives it, Delta does not).
Every function looks only at bars[:i + 1], so a backtest sees what a live scanner would see.
"""
from statistics import median

DAY = 288            # 5m bars in 24h
WIN = 3              # 15 minutes: the window a spike is measured over
OI_BARS = 6          # 30 minutes of 5m open interest

# Thresholds. Tune with backtest.py, not by eye.
EARLY = dict(vol_ratio=3.0, ret15=0.02)
CONFIRMED = dict(vol_ratio=6.0, ret15=0.04)
MIN_DAY_QV = 1_000_000   # 24h quote volume floor in USD: below this, moves are noise or unfillable
MAX_RET24 = 0.40         # already up 40% on the day: late, not early
MAX_RANGE24 = 0.60       # baseline day already swinging 60%: not a quiet coin waking up
# Out-of-sample (30d, 195 coins, split in time) both of these lost money in each half:
MIN_RANGE24 = 0.08       # dead-flat coin: breakouts mostly fake
MIN_OI30 = 0.0           # open interest falling while price pops: shorts closing, not a squeeze


def features(bars, i):
    """Feature dict for bar i, or None when there is not a full day of history before it."""
    if i < DAY + WIN or i >= len(bars):
        return None
    now = bars[i - WIN + 1:i + 1]                  # the last 15 minutes
    base = bars[i - WIN + 1 - DAY:i - WIN + 1]     # the 24h before them
    typical = median(b[5] for b in base)
    if typical <= 0:
        return None                                # dead half the day: no baseline to compare to
    lo = min(b[3] for b in base)
    hi = max(b[2] for b in base)
    close = bars[i][4]
    f = {
        "vol_ratio": sum(b[5] for b in now) / WIN / typical,
        "ret15": close / bars[i - WIN][4] - 1,
        "breakout": close > hi,
        "dist_high": close / hi - 1,
        "ret24": close / bars[i - DAY][4] - 1,
        "range24": (max(b[2] for b in base) - lo) / lo if lo > 0 else 0.0,
        "day_qv": sum(b[5] for b in bars[i - DAY + 1:i + 1]),
        "price": close,
        "time": bars[i][0],
    }
    if all(len(b) > 6 for b in now):
        qv = sum(b[5] for b in now)
        f["buy"] = sum(b[6] for b in now) / qv if qv else 0.5
    return f


def tier(f, oi30=None):
    """'CONFIRMED', 'EARLY' or None. oi30 is optional: unknown open interest does not block."""
    if f is None or not f["breakout"] or f["day_qv"] < MIN_DAY_QV:
        return None
    if f["ret24"] > MAX_RET24 or not MIN_RANGE24 <= f["range24"] <= MAX_RANGE24:
        return None
    if oi30 is not None and oi30 < MIN_OI30:
        return None
    if f.get("buy", 1.0) < 0.5:                    # sellers driving the volume: not a squeeze up
        return None
    for name, t in (("CONFIRMED", CONFIRMED), ("EARLY", EARLY)):
        if f["vol_ratio"] >= t["vol_ratio"] and f["ret15"] >= t["ret15"]:
            return name
    return None


WATCH = dict(vol_ratio=4.0, max_abs_ret15=0.02, oi30=0.02, near_high=-0.03)


def watch(f, oi30):
    """Accumulation before a breakout: heavy volume and rising open interest while price sits
    just under the day's high. Fires before tier() can. Needs open interest, so it is noisier
    and only as good as backtest.py says it is."""
    if f is None or oi30 is None or f["day_qv"] < MIN_DAY_QV:
        return False
    if f["ret24"] > MAX_RET24 or not MIN_RANGE24 <= f["range24"] <= MAX_RANGE24:
        return False
    return (f["vol_ratio"] >= WATCH["vol_ratio"] and abs(f["ret15"]) <= WATCH["max_abs_ret15"]
            and oi30 >= WATCH["oi30"] and f["dist_high"] >= WATCH["near_high"])


def oi_change(oi):
    """Open interest change over the last 30 minutes, from 5m samples oldest first."""
    if len(oi) < OI_BARS + 1 or not oi[-OI_BARS - 1]:
        return None
    return oi[-1] / oi[-OI_BARS - 1] - 1


def trade(bars, i, tp, sl, horizon):
    """Return of a long entered at the open of bar i+1 after a signal on bar i closes.

    Exits at +tp or -sl, whichever comes first, else at the close of the last bar in the
    horizon. When one bar touches both, the stop is assumed to fill first. A gap through a
    level fills at the open. Fees and slippage are not included.
    """
    if i + 1 >= len(bars):
        return None
    entry = bars[i + 1][1]
    up, down = entry * (1 + tp), entry * (1 - sl)
    last = bars[i + 1:i + 1 + horizon]
    for k, b in enumerate(last):
        o, h, l = (entry if k == 0 else b[1]), b[2], b[3]
        if o <= down:
            return o / entry - 1
        if o >= up:
            return o / entry - 1
        if l <= down:
            return -sl
        if h >= up:
            return tp
    return last[-1][4] / entry - 1


def find_events(bars, rise=0.30, window=144):
    """Big rises: (start, early_end) per event.

    start is the trough before a high at least `rise` above it within `window` bars.
    early_end is the first bar whose high is rise/2 above that trough: a detector that fires
    after it caught the move late. Each rise is reported once.
    """
    n = len(bars)
    events = []
    i = 0
    while i < n - 1:
        target = bars[i][3] * (1 + rise)
        hit = next((j for j in range(i + 1, min(n, i + 1 + window)) if bars[j][2] >= target), None)
        if hit is None:
            i += 1
            continue
        trough = min(bars[k][3] for k in range(i, hit))
        start = max(k for k in range(i, hit) if bars[k][3] == trough)
        half = trough * (1 + rise / 2)
        early_end = next(k for k in range(start + 1, hit + 1) if bars[k][2] >= half)
        events.append((start, early_end))
        stop = min(n, hit + window)
        peak = max(range(hit, stop), key=lambda k: bars[k][2])
        i = peak + 1
    return events
