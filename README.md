<div align="center">

# 🌊 Crypto Spikes Radar

**Finds the crypto perps that are about to blast, hours before they move.**
Every Delta Exchange India perpetual, scored every hour, scanned every 5 minutes.

![python](https://img.shields.io/badge/python-3.10%2B-blue) ![deps](https://img.shields.io/badge/dependencies-none-brightgreen) ![tests](https://img.shields.io/badge/tests-27%20passing-brightgreen) ![data](https://img.shields.io/badge/data-Binance%20%C2%B7%20Bybit%20%C2%B7%20Bitget%20%C2%B7%20Delta%20%C2%B7%20Upbit-orange)

Public market data only · no API keys · never places orders · pure Python standard library

</div>

---

## 🎯 Did it work today?

On **2 Dec 2026** the hourly watchlist had **8 of the day's 11 short blasts** on it before they started. Most were listed 12+ hours early. The model was trained before that day, so none of this was in its training data.

| Coin | Blast | Listed from | Best rank |
|---|---|---|---|
| VANA | +26% | 1 Dec 18:30 | #3 |
| H | +26% | 2 Dec 04:30 | #10 |
| BLESS | +23% | 1 Dec 23:30 | #8 |
| EVAA | +17% (twice) | 1 Dec 19:30 | #1 |
| PIEVERSE | +16% | 1 Dec 21:30 | #10 |
| ARIA | +15% | 1 Dec 19:30 | #5 |
| RARE | +18% | 2 Dec 08:30 | #19 |
| ~~MEME~~ | +85% | missed: Upbit listing, caught by the listing watcher instead | |
| ~~SAHARA~~, ~~MON~~ | +28%, +20% | missed | |

The list's coins blasted **7.0%** of the time vs **1.1%** for all coins, **6.3x** better than random. Full detail: [`data/scorecard_2026-12-02_blasts.csv`](data/scorecard_2026-12-02_blasts.csv). Reproduce it with `python radar/scorecard.py`.

---

## ⚙️ How it works

```mermaid
flowchart LR
    A[Public APIs<br/>Binance · Bybit · Bitget<br/>Delta · Upbit] --> B[hist.py<br/>180-day hourly cache]
    B --> C[edge2.py<br/>blast model<br/>top-20 every hour]
    A --> D[scanner.py<br/>every 5 min · ~200 perps]
    C --> D
    A --> E[order book<br/>±1% depth]
    E --> F{PRIMED<br/>thin + draining}
    D --> G{WATCH / EARLY<br/>on the list}
    A --> H[listings.py<br/>Upbit + Binance<br/>3s poll]
    F --> I[📣 Telegram · console · logs/alerts.csv]
    G --> I
    H --> I
```

| Layer | Question | Edge (out of sample) |
|---|---|---|
| **Watchlist** · `edge2.py` | Which coins are loaded right now? | 6-8x blast odds, AUC 0.83-0.94 |
| **PRIMED** · `scanner.py` | Is the order book emptying out before a move? | ~3x blast odds per hour, both halves |
| **WATCH / EARLY** · `detector.py` | Is the breakout starting this 5-min bar? | about +0.7%/alert on the list; flat or negative off it |
| **Listings** · `listings.py` | Did Upbit or Binance just list a Delta coin? | the +60% MEME minute |

### What a coin looks like before it blasts

💤 tiny volume · 🔁 blasted recently (the **same coin** blasting again within 24h is 10-12x more likely) · 🩳 negative funding · 📏 wide range · 📈 open interest building · 📉 well below its 7-day high · 🧱 order book thinning on both sides · 🏦 futures volume 10x+ spot

---

## 🚀 Quick start

```bash
git clone https://github.com/dhyey-gosa/crypto-spikes-radar && cd crypto-spikes-radar
mkdir -p cache && tar -xzf deploy/hist.tar.gz -C cache     # 180 days of history (or: python radar/hist.py 180)

python radar/scanner.py --flow-only     # the radar: watchlist alerts + PRIMED
python radar/listings.py watch          # listing alerts (second terminal)
python radar/edge2.py now               # today's loaded coins
python radar/scorecard.py               # did today's list call today's blasts?
```

Phone alerts: set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` ([how](docs/HOSTING.md#telegram)).

> ⚠️ The scanner needs a **non-US IP that isn't shared**. Binance blocks US servers (451), and free cloud hosts' shared IPs are already banned (418). Home connection or a VPS: see [docs/HOSTING.md](docs/HOSTING.md).

<details>
<summary><b>All commands</b></summary>

```bash
python radar/scanner.py                      # every tier, every coin
python radar/scanner.py --min-tier EARLY     # skip WATCH
python radar/scanner.py --fut-heavy-only     # only futures-driven moves
python radar/scanner.py --once               # one scan
python radar/edge2.py study                  # retrain + walk-forward test
python radar/edge2.py combo                  # 5m alerts on vs off the list
python radar/scorecard.py 2026-12-02         # score a past day
python radar/backtest.py --days 30 --xv      # replay the universe
python radar/orderflow.py 60                 # order-book study (Binance bookDepth archive)
python radar/listings.py fetch && python radar/listings.py study
python radar/waves.py                        # ride vs fade
python radar/gaps.py                         # Delta vs Binance price gaps
python radar/export.py --live                # rebuild the CSVs in data/
python -m unittest discover -s tests -t .    # 27 tests
```
</details>

---

## 📁 Repository

```
crypto-spikes-radar/
├── radar/                 the code (run any file directly)
│   ├── scanner.py         live 5m loop: tiers, watchlist, PRIMED
│   ├── detector.py        pure 5m features and tier rules
│   ├── edge2.py           blast model v2 (train, evaluate, live rank)
│   ├── hist.py            180-day hourly cache from 5 venues
│   ├── listings.py        Upbit/Binance listing watcher + event study
│   ├── scorecard.py       daily: did the list call the blasts?
│   ├── feeds.py, venues.py, alerts.py, server.py
│   └── backtest.py, edge.py, orderflow.py, waves.py, gaps.py, export.py
├── models/                trained models (JSON)
├── data/                  results as CSV  →  data/README.md explains every column
├── docs/
│   ├── RESEARCH.md        every test, what held up, what failed
│   └── HOSTING.md         where it can run (and where it can't)
├── tests/                 27 unit tests + live/research parity test
├── deploy/                VPS setup script + packed history
└── render.yaml            listing watcher on Render
```

## 📊 Data

| CSV | What's inside |
|---|---|
| [`results_summary.csv`](data/results_summary.csv) | Every headline number, both test halves |
| [`scorecard_2026-12-02_*.csv`](data/) | Blasts of the day vs the hourly list |
| [`watchlist_latest.csv`](data/watchlist_latest.csv) | Current top-20 with probabilities |
| [`backtest_alerts_30d.csv`](data/backtest_alerts_30d.csv) | 1,063 detector alerts with outcomes |
| [`orderflow_samples.csv`](data/orderflow_samples.csv) | 11,619 coin-hours of order-book state |
| [`upbit_listings.csv`](data/upbit_listings.csv) | 120 listing announcements and price paths |
| [`waves_trades.csv`](data/waves_trades.csv) | 6,565 ride/fade trades |
| [`delta_binance_gaps_7d.csv`](data/delta_binance_gaps_7d.csv) | How far Delta strays from Binance |

## ❌ What didn't work

Tested and dropped, details in [RESEARCH.md](docs/RESEARCH.md):
- **Order-book imbalance:** no signal.
- **Heavy taker buying in the hour before:** *fewer* blasts.
- **VPIN and other microstructure features:** add nothing on top of the model.
- **Riding or fading blasts:** each wins in some periods and loses in others.
- **Late entries on listings:** small and noisy.
- **Buying the list blind:** loses.

---

## ⚠️ Disclaimer

This is a radar, not a money printer. It tells you which coins are loaded and when the odds tilt 3-8x in your favour. It does not promise the move, and blindly buying alerts is roughly breakeven. The tested periods are a few months long, and PRIMED has not yet been tested as trades. Perps with leverage can wipe you out in minutes. **Not financial advice.** Paper-trade first.
