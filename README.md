# Delta perp spike radar

Early-warning scanner for pumps like RIVERUSD on 30 Nov 2026 (0.56 to 1.35 overnight).
Public data only (Binance futures + Delta Exchange India). No keys, no orders. Python 3 stdlib.

```
python scanner.py                     # live, scans 8s after every 5m close, Ctrl+C to stop
python scanner.py --min-tier EARLY    # skip WATCH alerts
python scanner.py --once              # single scan
python backtest.py --days 30          # replay the whole Delta universe (first run ~30 min, cached after)
python -m unittest test_detector      # 18 tests
```

Alerts go to the console, a beep, and `alerts.csv`. For Telegram, set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`.

## Tiers (5m bars, all thresholds in detector.py)

| Tier | Fires when |
|---|---|
| WATCH | 15m volume at least 4x the 24h median, price flat (within 2%) and within 3% of the 24h high, open interest up at least 2% in 30m. Accumulation before the break. |
| EARLY | Close above the 24h high, volume at least 3x, 15m return at least +2%, taker buys at least 50% |
| CONFIRMED | Same, with volume at least 6x and 15m return at least +4% |

All tiers skip: 24h volume under $1M, coins already up 40% on the day, dead-flat coins (24h range under 8%), and falling open interest.

## RIVER replay (Binance RIVERUSDT, IST, bar close)

- 21:30 WATCH conditions: volume 6x, OI +2.5% in 30m, price flat at 0.561
- 21:40 EARLY at 0.576, OI +4.9%
- 21:45 CONFIRMED at 0.596, OI +11.8%
- Peak 1.35 the next morning

## Backtest, 30 days to 2 Dec 2026, 199 coins

Long at next open, +15% target, -7% stop, 4h max hold, 0.15% cost:

| Tier | Alerts | Win | Avg/trade | Alerts followed by +30% within 12h |
|---|---|---|---|---|
| WATCH | 383 | 44% | +0.27% | 3% |
| EARLY | 467 | 36% | -0.10% | 5% |
| CONFIRMED | 213 | 31% | -0.86% | 9% |

161 rises of at least 30% within 12h: 47 caught before the half-way point (median 15 min earlier), 33 caught late, 81 missed.

## Cross-venue context (venues.py, `backtest.py --xv`)

Each alert also gets 24h futures vs spot volume (Binance + Bybit + Bitget, both sides) and the 30m open interest change on Binance, Bybit and Gate. Gate is best-effort. OKX does not answer from Indian networks, so it is not used.

Same 1063 trades, split by half of the period:

| | First half | Second half | +30% within 12h |
|---|---|---|---|
| FUT-HEAVY (futures at least 10x spot, or no spot) | +0.24%/trade, 41% win | +0.47%/trade, 44% win | 10% / 5% |
| Spot-backed | -0.45%/trade, 32% win | -0.88%/trade, 34% win | 3% / 3% |

34 of the 47 rises caught early were FUT-HEAVY. Before its breakout, RIVER was 30x (spot only on Bitget, $0.45M/day). BTC was 8x.
OI rising on Binance and Bybit together added nothing: it flips sign between halves.
`python scanner.py --fut-heavy-only` keeps only FUT-HEAVY alerts. It is cleaner, but you lose about a quarter of the early catches.

## The edge: get in the flow (edge.py)

`python edge.py study` scores every coin every hour over the 30 days (110k coin-hours) and asks what the coins looked like before a +30%-in-24h rally. Factors are picked on the first half and tested on the second.

- The coins that blast are the ones already in motion. Rallied 30% in the last 7 days: 7.5x / 6.4x the base rally rate (first half / second half). Also: futures-heavy (3.6x / 3.4x), wide 24h range, big 72h move, open interest small relative to volume.
- The hourly top-20 by that score: 8.2% rallied 30%+ within 24h on unseen data, against a 1.37% base (6.0x). It covered 61 of 84 rally coin-days.
- RIVER was on the list from 15:30 IST on 30 Nov, 6 hours before it went. It was #12 at 21:30.

Detector alerts by whether the coin was on the watchlist (+15% / -7% / 4h):

| | First half | Second half |
|---|---|---|
| EARLY on the watchlist | +2.00% (n=90) | +0.25% (n=114) |
| WATCH on the watchlist | +1.65% (n=73) | +0.37% (n=75) |
| EARLY elsewhere | -1.13% | -1.28% |
| CONFIRMED anywhere | negative: it is chasing | |

```
python edge.py now                 # today's top-20 loaded coins
python scanner.py --flow-only      # WATCH/EARLY alerts on watchlist coins only, refreshed hourly
python -m unittest test_edge_parity   # live features == research features (network)
```

Caveats: 30 days of one market regime (a falling one), n of about 100 per cell, and the second-half edge is thin (+0.3%). The choice to drop CONFIRMED looked at both halves. Paper-trade it before real money.

## Blast model v2 (hist.py + edge2.py): 180 days, walk-forward

```
python hist.py 180           # 180 days of hourly data for 199 coins (~40 min first time, cached)
python edge2.py study        # train + walk-forward test (two unseen 30-day months) + explanation
python edge2.py combo        # 5m alerts inside vs outside each watchlist
python edge2.py now          # live top-20 for short / day / long blasts (updates the cache)
python scanner.py --flow-only                  # v2 short-blast list (default)
python scanner.py --flow-only --flow-model v1  # the older list
```

Binned logistic regression on 33 features. Top-20 per hour, on months the model never saw:

| Blast | Base rate | Top-20 precision | Blast coin-days caught | AUC |
|---|---|---|---|---|
| short (+15% / 4h) | 0.7% | 5.4% / 6.0% (7.7x / 8.4x) | 174 / 228, 192 / 228 | 0.91 / 0.94 |
| day (+30% / 24h) | 1.4% | 8.2% / 9.7% (5.9x / 7.1x) | 137 / 199, 147 / 191 | 0.83 / 0.89 |
| long (+50% / 72h) | 2.0% | 8.0% / 11.1% | 125 / 198, 130 / 180 | 0.76 / 0.86 |

v2 beat v1 in 9 of 10 cells. What a pre-blast coin looks like: under $1M daily volume, a repeat blaster (8+ blasts in 90 days, last one under 54 hours ago), recently negative funding (shorts crowded), a wide 24h range, OI up 12%+ over 3 days, and 22%+ below its 7-day high.

Contagion: after **this coin** blasts, the odds of another blast within 24h are 10-12x. Blasts in **other** coins, or the same sector, predict nothing (about 1x).

Money: buying the list blind still loses, because these coins dump as hard as they pump. WATCH/EARLY alerts on the list were positive in all 8 half-period tests (about +0.7% average). Alerts off the list were flat to negative. v1 and v2 tie on that combined test.

## Order flow, listings, riding and fading (2 Dec 2026)

| Test | Result |
|---|---|
| **Order book before blasts** (`orderflow.py`, Binance bookDepth archive, 249 short-blast onsets over 60 days) | Thin book (depth within 1% under 8.3% of last hour's volume): 4.7% / 4.9% blast odds per hour vs 0.75-1.0% for thick books, in both halves. **Thin AND draining on both sides vs the coin's own last 6h: 6.4% / 6.2%** (about 3x base). Ask/bid imbalance: nothing. Heavy taker buying in the hour before: fewer blasts (0.6x). Adds lift on top of the v2 model (1.7x within high-score coins). |
| **VPIN, absorption, compression, jump clustering** (hourly) | Strong on their own, but the v2 model already captures them: AUC 0.921 → 0.919. Not added. |
| **Upbit listing announcements** (`listings.py`, 120 events 2024-26) | Median +18% inside the announcement minute (KRW +24%), taken by bots. Entering 1-5 min late on KRW listings: +1.3% to +1.9% over the next hour (n=52, flips sign by half-year). MEME on 2 Dec was Upbit (KRW+USDT), 15:42:07 IST. |
| **Ride the blast / fade the dump** (`waves.py`, 180 days, hourly) | Mirror images: riding won the second 90 days (+3.9%/trade), fading won the first (+0.5%). Neither works in both. A regime switch on each strategy's own recent results also fails. |

```
python scanner.py --flow-only     # adds THIN-BOOK tags and PRIMED alerts (thin + draining book on a watchlist coin; needs ~6h warm-up)
python listings.py watch          # Upbit + Binance new-listing alerts for Delta coins, polled every 3s
python orderflow.py 60            # rerun the order-book study
python waves.py                   # rerun ride/fade
```

## Running it 24/7 (deploy/setup.sh)

Needs an always-on Linux server **outside the US**. Binance futures returns HTTP 451 to US addresses, which rules out Streamlit Community Cloud, GitHub Actions, Google Cloud's free tier and Vercel's default region. Vercel Hobby also allows only one cron run a day and keeps no state between runs.
Recommended: Oracle Cloud Always Free, Mumbai region, Ubuntu VM. Copy this folder over (include `cache/hist` to skip the 40-minute download), then run:

```
sudo bash deploy/setup.sh <TELEGRAM_BOT_TOKEN> <TELEGRAM_CHAT_ID>
```

The script checks Binance is reachable, installs `spikes-scanner` and `spikes-listings` as systemd services (restart on crash and reboot), and sends a Telegram test message.

**What this means:** this is a radar, not a strategy. Blindly buying every alert is about breakeven. About 1 alert in 20 becomes a RIVER. CONFIRMED is the most reliable sign that a move is real, but buying it means chasing, and retraces stop you out. Use alerts to look at the coin, then decide yourself. Tested exit variants (wider targets, tighter stops, longer holds) did not fix this, in either half of the data.
