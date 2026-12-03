# Crypto Spikes Radar

**An open-source early-warning system for sudden pumps in small-cap crypto perpetual futures.**

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![Dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)
![Tests](https://img.shields.io/badge/tests-32%20passing-brightgreen)

Some small coins jump 15-100% in a few hours, often overnight. This project watches about 200 perpetual futures markets and tries to flag those moves **before or as they start**. It does this with four independent signals:

1. **Hourly watchlist.** A trained model ranks every coin by its chance of blasting in the next few hours.
2. **5-minute breakout alerts.** A rule-based detector catches the first candles of a move.
3. **Order-book alerts.** Flags coins whose order book is emptying out before a move, a pattern found in Binance's historical depth data.
4. **Listing alerts.** Polls Upbit and Binance announcements, the biggest single source of instant pumps.

It reads **public market data only**. There are no API keys and no accounts, it **never places orders**, and the core tools run on the Python standard library with nothing to install (the v3 tracker needs numpy and pandas).

> [!IMPORTANT]
> **What a year of testing says (Dec 2026).** The radar is good at finding **where** the next big move will be: 58% of the coins it marks HOT moved 15% or more within 24 hours, against 8% of the rest, in every one of 11 unseen months. It is **not** good at the **direction**, and no mechanical rule tested here (buying signals, the checklist, shorting, following 5-minute breakouts) made money on Delta Exchange after fees over those 11 months. Earlier results that looked profitable came from 30-60 day windows. Use it to know where to look and what to ignore, not as a signal to buy. Details: [the year-long test](#the-year-long-test-v3).

> [!WARNING]
> This is a research tool, not a trading bot or financial advice. Alerts tilt the odds; they do not guarantee moves, and leveraged perps can liquidate you in minutes. Read [Limitations](#limitations) first.

---

## Contents

- [Example output](#example-output)
- [Quick start](#quick-start)
- [How it works](#how-it-works)
- [Results](#results)
- [Configuration](#configuration)
- [Project structure](#project-structure)
- [Datasets](#datasets)
- [Limitations](#limitations)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [License](#license)

---

## Example output

**The hourly watchlist** (`python radar/edge2.py now`, real output, 2 Dec 2026):

```
ranked 199 coins at 2026-12-02 22:30

SHORT (+15% within 4h): rank, coin, probability, 24h, 7d, blasts in 30d, fut/spot
   1 RIVERUSDT        22.9%   -5.8%  +46.7%   3     163x
   2 MEMEUSDT         19.2%  +91.0%  +98.9%   2      19x
   3 EVAAUSDT          9.5%   -4.0% +483.1%  38      50x
   4 HUSDT             9.4%   +7.8%  -35.5%   2      36x
```

The probability is the model's estimate that the coin trades 15% higher within 4 hours. The base rate for a random coin-hour is about 0.7%.

**Live alerts** (`python radar/scanner.py`). These are the real alerts the detector produces when replayed on RIVER, which went from 0.56 to 1.35 overnight on 30 Nov 2026:

```
[11-30 21:30] WATCH     RIVERUSD     IN-FLOW #12 FUT-HEAVY  px 0.5614  vol x6.3  15m +0.5%  OI30m +2.5%  buy 44%  24h +10.4%  24h vol $11.8M
[11-30 21:40] EARLY     RIVERUSD     IN-FLOW #12 FUT-HEAVY  px 0.5763  vol x8.5  15m +2.2%  OI30m +4.9%  buy 53%  24h +13.8%  24h vol $12.3M
[11-30 21:45] CONFIRMED RIVERUSD     IN-FLOW #12 FUT-HEAVY  px 0.5964  vol x21.1  15m +6.2%  OI30m +11.8%  buy 54%  24h +17.3%  24h vol $13.6M
```

RIVER had been on the watchlist since 15:30 that day. Each alert also goes to `logs/alerts.csv` and, optionally, Telegram.

---

## Quick start

**Requirements:** Python 3.10+, and an internet connection that can reach Binance futures. That means **not a US IP**, and not a shared cloud IP (see [Limitations](#limitations)).

```bash
git clone https://github.com/dhyey-gosa/crypto-spikes-radar
cd crypto-spikes-radar

# 180 days of hourly history for the model (bundled; or rebuild it with: python radar/hist.py 180)
mkdir -p cache && tar -xzf deploy/hist.tar.gz -C cache

python radar/edge2.py now            # which coins are loaded right now
python radar/chop.py now             # first-blast setups + coins stuck in post-blast ping-pong

# v3 tracker for Delta Exchange India (needs: pip install numpy pandas)
python radar/tracker.py              # HOT / CHOP / QUIET for every Delta coin, with Delta liquidity
python radar/tracker.py --loop       # every hour

# record liquidations and order-book depth (no history exists for these; leave it running)
python radar/recorder.py             # writes rec/ ; `python radar/recorder.py status` shows coverage
python radar/scanner.py --flow-only  # live alerts, refreshed every 5 minutes (Ctrl+C to stop)
python radar/listings.py watch       # exchange listing alerts, in a second terminal
```

The first `edge2.py now` takes about 2 minutes, because it brings the history up to date. After that, scans take about 40 seconds.

Run the tests with:

```bash
python -m unittest discover -s tests -t .
```

---

## How it works

```mermaid
flowchart LR
    A[Public APIs<br/>Binance, Bybit, Bitget,<br/>Delta Exchange, Upbit] --> B[hist.py<br/>hourly history]
    B --> C[edge2.py<br/>blast model<br/>top 20 every hour]
    A --> D[scanner.py<br/>5-minute scan]
    C --> D
    A --> E[order book depth]
    E --> F{PRIMED}
    D --> G{WATCH / EARLY<br/>CONFIRMED}
    A --> H[listings.py<br/>announcements]
    F --> I[Console, CSV log, Telegram]
    G --> I
    H --> I
```

### Glossary

| Term | Meaning |
|---|---|
| **Blast** | A fast pump. *Short*: +15% within 4 hours. *Day*: +30% within 24 hours. *Long*: +50% within 72 hours. |
| **Watchlist** | The 20 coins the model rates most likely to blast, rebuilt every hour. |
| **WATCH** | Volume surging (4x+ normal) while price is still flat near its high and open interest is rising. Accumulation before a break. |
| **EARLY** | Price breaks its 24h high on 3x+ volume, up 2%+ in 15 minutes, with buyers in control. |
| **CONFIRMED** | Same as EARLY but stronger (6x volume, +4%). The move is real, but buying here is usually chasing. |
| **PRIMED** | A watchlist coin whose order book is thin *and* being drained on both sides compared with its own last 6 hours. Fires before any price move. |
| **IN-FLOW #k** | The coin is rank *k* on the current watchlist. |
| **FUT-HEAVY** | Futures volume is at least 10x spot volume, so the pump is driven by futures. |
| **THIN-BOOK** | Little resting liquidity within ±1% of the price compared with recent volume. |
| **Ping-pong** | The days after a blast: wide two-way swings, slow bleed, still on "top movers" lists, no direction. |
| **First-blast setup** | A coin with no +30% rally in 7 days that lights 4+ of the 6 checklist conditions (5-6 is the strong tier). |
| **JUST LIT** | The setup switched on within the last 12 hours. |

### What the model learned

A binned logistic regression (a scorecard model) with 33 features, trained on 180 days of hourly data for 199 coins. Coins that blast next usually show several of these:

- **small daily volume** (under about $1M)
- **blasted recently.** The same coin blasting again within 24 hours is 10-12x more likely than average. Blasts in *other* coins or the same sector don't predict anything.
- **negative funding**, meaning shorts are crowded
- **a wide 24h range and open interest building** over 3 days
- **trading 20%+ below** the 7-day high
- **a thin order book**, with both bids and asks being pulled

Full details and every experiment: [docs/RESEARCH.md](docs/RESEARCH.md).

---

## Results

### The year-long test (v3)

Trained on 2 years of hourly data for all 522 Binance perps (3.66 million coin-hours), tested month by month on 11 unseen months, with trades simulated on **Delta Exchange's own candles** at 0.32% cost per trade (fees, GST, slippage) and only on coins liquid there. Full write-up: [studies 14-16](docs/RESEARCH.md#14-more-data-a-stronger-model-and-the-test-that-mattered-labpy). Numbers: [`data/v3_results.csv`](data/v3_results.csv).

**Works: where the move will be**

| Tracker state | Moved 15%+ within 24h | Up 15% | Down 15% |
|---|---|---|---|
| HOT (top 10%) | **58%** | 33% | 31% |
| HOT, top 1% | **91%** | 55% | 59% |
| Not hot | 8% | 6% | 3% |

**Does not work: mechanical trading rules on Delta**

| Rule | Per trade, after costs | Months positive |
|---|---|---|
| Buy the model's top 0.2% | +0.2% to -0.3% | 4-6 of 11 |
| Buy first-blast checklist setups (5+ of 6) | -0.03% | 4 of 11 |
| Short when dump odds lead (funding included) | +0.3% (negative if stops fill 2% worse) | 6 of 11 |
| Buy 5-minute breakouts, with or without the model | -0.4% to -0.5% | 1 of 11 |
| Direction model with a year of order-book depth and top-trader positioning: buy its "up" calls | -0.2% to -0.6% | 1-3 of 7 |
| Same model: short its "down" calls | +0.2% to +0.55% | 4-5 of 7 |
| Published ideas: daily reversal, momentum, funding extremes, fading 40% movers, token unlocks ([study 18](docs/RESEARCH.md#18-direction-ideas-from-the-research-literature-factorspy-unlockspy-lagpy)) | none holds up | |

Only **52 of Delta's 199 coins** trade $150k or more a day on Delta (median: $28k), so most "blasts" there cannot be traded at size.

### Earlier, shorter tests

These were run on 30-180 days. The year-long test above did not confirm the trading results; the ranking results held.

All numbers are **out of sample**: the model was tested on months it never saw, and each trading rule had to work in both halves of the test period. Every number has its source in [`data/results_summary.csv`](data/results_summary.csv).

| Signal | Result |
|---|---|
| Watchlist, short blasts | Top 20 hit 5.4% / 6.0% vs a 0.7% base rate (**7.7x / 8.4x**), AUC 0.91 / 0.94 |
| Watchlist, day blasts | 8.2% / 9.7% vs 1.4% (**5.9x / 7.1x**), AUC 0.83 / 0.89 |
| PRIMED order-book state | 6.4% / 6.2% blast odds per hour vs about 2% (**~3x**) |
| WATCH/EARLY alerts on watchlist coins | Positive in all 8 test cells over 30 days (+0.7% per trade). **Not confirmed over a year: -0.4%** |
| The same alerts on other coins | Flat to negative |
| Buying watchlist coins blind | **Loses**: these coins dump as hard as they pump |
| First-blast checklist (quiet coin, 5-6 of 6 conditions) | +15% in 4h **5.2-8.3%** vs -15% **0.0-0.4%** over 60 days. **As a trade over a year: -0.03%** |
| All 8 checklist conditions (post-blast coins) | +15% 17.2% vs -15% 16.1%: wild, **no direction** |

**After a blast** ([study](docs/RESEARCH.md#11-after-the-blast-the-ping-pong-chopy-aftermath)): the coin closes the day 17% under its peak and bleeds to -23% over two weeks. Range stays wide for about 6 days. These coins take 42% of the "top movers" slots while being 11% of coins, and fading their swings loses money. Blasts cluster at **13:30-15:30 and 19:30-21:30 IST**. The quietest window is 00:30-09:30.

**A live check.** On 2 Dec 2026, a day after the model was trained, 8 of the day's 11 short blasts were on the watchlist beforehand, most of them 12+ hours early ([scorecard](data/scorecard_2026-12-02_blasts.csv)). That is one day, not proof. Run `python radar/scorecard.py` daily to build a real record.

**What did not work.** All tested and dropped:
- order-book imbalance
- heavy taker buying (it came before *fewer* blasts)
- VPIN and other microstructure features (redundant with the model)
- ride-or-fade rules after a blast (each one flips between winning and losing periods)
- late entries on listings

---

## Configuration

**Environment variables**

| Variable | Purpose |
|---|---|
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Send alerts to Telegram ([setup](docs/HOSTING.md#telegram)) |
| `JOBS` | Which processes `radar/server.py` runs: `scanner`, `listings`, or both (default) |
| `SHARED_EGRESS=1` | Retry Binance 418 responses instead of stopping (for cloud hosts) |

**Scanner flags**

| Flag | Effect |
|---|---|
| `--flow-only` | Only WATCH/EARLY alerts on watchlist coins, plus PRIMED. **Recommended.** |
| `--min-tier EARLY` | Skip WATCH alerts |
| `--fut-heavy-only` | Only futures-driven moves |
| `--flow-model v1` | Use the simpler 30-day watchlist |
| `--once`, `--quiet` | Single scan; no beep |

**Using a different exchange.** The coin list comes from Delta Exchange India's perpetuals (`feeds.universe()`), mapped to Binance symbols. All the signals come from Binance, Bybit and Bitget data, so pointing `universe()` at another exchange's list is all it takes to watch that exchange's coins.

Running 24/7 on a server: see [docs/HOSTING.md](docs/HOSTING.md).

---

## Project structure

```
radar/            source code; every file runs directly
  scanner.py      live 5-minute loop: tiers, watchlist, PRIMED
  detector.py     5-minute features and tier rules (pure functions)
  edge2.py        blast model: train (study), evaluate, rank live (now)
  hist.py         hourly history from Binance, Bybit, Bitget
  listings.py     Upbit / Binance listing watcher and event study
  scorecard.py    did today's watchlist call today's blasts?
  feeds.py        Binance and Delta public endpoints, rate-limit aware
  venues.py       cross-exchange open interest and futures/spot volume
  alerts.py       console, CSV, Telegram
  server.py       process supervisor and status page for hosting
  chop.py         post-blast ping-pong, blast hours, pre-blast checklist (+ live `now`)
  tracker.py      v3 live tracker for Delta: HOT / CHOP / QUIET, liquidity flags, paper trades
  lab.py, lab_report.py   v3: 2-year panel, boosted trees, walk-forward, Delta-price trade tests
  trigger.py, m5.py       v3: 5-minute trigger study
  direction.py, book_hist.py   v3: order-book depth and positioning history vs direction
  factors.py, unlocks.py, lag.py   published direction ideas: reversal, funding, unlocks, Binance-to-Delta lag
  delta_hist.py   Delta Exchange's own hourly candles
  recorder.py     records liquidations (WebSocket) and order-book depth on Binance and Delta, every minute
  backtest.py, edge.py, orderflow.py, waves.py, gaps.py, export.py   research scripts
models/           trained model files (JSON)
data/             research results as CSV, documented in data/README.md
docs/             RESEARCH.md (all experiments), HOSTING.md (deployment)
tests/            unit tests and a live/research parity test
deploy/           VPS setup script and bundled history
```

---

## Datasets

All in [`data/`](data), with every column explained in [`data/README.md`](data/README.md):

| File | Contents |
|---|---|
| `results_summary.csv` | Every headline number, both test halves |
| `backtest_alerts_30d.csv` | 1,063 detector alerts with trade outcomes and cross-exchange context |
| `orderflow_samples.csv` | 11,619 coin-hours of order-book state, labelled by whether a blast followed |
| `upbit_listings.csv` | 120 Upbit listing announcements and the price path after each |
| `waves_trades.csv` | 6,565 ride-the-blast and fade-the-dump trades |
| `delta_binance_gaps_7d.csv` | How far Delta Exchange prices stray from Binance, per coin |
| `aftermath_by_day.csv` | 14 days after 310 blasts: range, volume, drift, movers-list share, second legs |
| `blast_hours_ist.csv` | Blasts, peaks and chop swings by IST hour |
| `checklist_*.csv` | The 8 pre-blast conditions and their out-of-sample pump and dump rates |
| `v3_results.csv` | The year-long walk-forward test: ranking, every trading rule, Delta liquidity |
| `scorecard_*.csv`, `watchlist_latest.csv` | Live watchlist snapshots and daily scorecards |

---

## Limitations

- **Network.** Binance futures blocks US IPs (HTTP 451). Shared IPs on free cloud hosts are mostly banned already (418): Render Frankfurt and Singapore failed 99% of requests in testing. Upbit also blocks Render. Use a home connection or a VPS with its own IP. Details in [docs/HOSTING.md](docs/HOSTING.md).
- **Evidence.** The v3 test covers 11 unseen months and 2 years of training data. The older studies cover a few months of one market regime. PRIMED has only been measured as blast odds, not as trades.
- **Survivorship.** The 2-year history only has coins still listed on Binance today, so delisted coins are missing.
- **Execution.** Small perps have thin books. On Delta Exchange, 62% of 5-minute candles had no trades at all, and prices can stray several percent from Binance right at the moment of a blast. Expect slippage.
- **Not a strategy.** Over a year, every mechanical rule tested was breakeven or negative on Delta after costs. Use the radar to decide what to look at and what to ignore.

---

## Roadmap

- [x] A year-long, Delta-priced test of every trading rule (none survived; see Results)
- [x] Recorder for liquidations and order-book depth (`radar/recorder.py`)
- [x] Direction test on a year of archived order-book depth and positioning (adds almost nothing: AUC 0.560 to 0.566)
- [ ] After 2-3 months of recordings: retest with liquidations and sub-1% depth
- [ ] Trade-level backtest of PRIMED alerts
- [ ] Forward paper record (`tracker.py --loop --triggers` logs it automatically)
- [ ] A dump model (-15% within 4h) so every coin gets a pump and a dump probability
- [ ] Time-of-day weighting of alerts (13:30-15:30 and 19:30-21:30 IST)
- [ ] Daily scorecard published automatically
- [ ] Holder concentration and on-chain wallet flows as features
- [ ] More listing sources (Bithumb, Coinbase)
- [ ] Pluggable exchange lists (Bybit, OKX, Hyperliquid)

## Contributing

Issues and pull requests are welcome. Ground rules for research changes:
- **No lookahead.** Features may only use data available at that moment.
- **Show out-of-sample evidence**, either both test halves or walk-forward.
- **Include costs** in any trading claim.
- **Keep the core dependency-free**, standard library only. The v3 lab and tracker may use numpy, pandas and xgboost (`requirements-ml.txt`).
- **Run the tests** before submitting: `python -m unittest discover -s tests -t .`

## License

[MIT](LICENSE). Use it, fork it, build on it. Not financial advice: you are responsible for your own trades.
