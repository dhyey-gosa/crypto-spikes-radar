<div align="center">

# 🌊 Crypto Spikes Radar

**Spots crypto perp pumps ("blasts") before or as they start, on every Delta Exchange India perpetual.**

Public data only · no API keys · no orders · Python standard library

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/dhyey-gosa/crypto-spikes-radar)

![python](https://img.shields.io/badge/python-3.10%2B-blue) ![deps](https://img.shields.io/badge/dependencies-none-brightgreen) ![data](https://img.shields.io/badge/data-Binance%20%C2%B7%20Bybit%20%C2%B7%20Bitget%20%C2%B7%20Delta%20%C2%B7%20Upbit-orange) ![status](https://img.shields.io/badge/status-research%20radar-yellow)

</div>

> Born from **RIVERUSD on 30 Nov 2026**: 0.56 → 1.35 overnight. The question was simple: *could you have seen it coming?*
> The replay says yes. RIVER sat on the watchlist **6 hours early**, and the 5-minute detector fired at **0.576**, before the run.

---

## ⚡ What it does

```mermaid
flowchart LR
    A[Binance · Bybit · Bitget<br/>Delta · Upbit<br/>public APIs] --> B[hist.py<br/>180-day hourly cache]
    B --> C[edge2.py<br/>blast model<br/>hourly top-20 watchlist]
    A --> D[scanner.py<br/>every 5 min, ~200 perps]
    C --> D
    A --> E[order book depth<br/>±1% of mid]
    E --> F{PRIMED?<br/>thin + draining}
    D --> G{WATCH / EARLY<br/>on the watchlist}
    A --> H[listings.py<br/>Upbit + Binance<br/>new listings, 3s poll]
    F --> I[📣 Telegram · console · alerts.csv]
    G --> I
    H --> I
```

| Layer | Question it answers | Lift vs random |
|---|---|---|
| **Watchlist** (`edge2.py`) | *Which coins are loaded right now?* | **6-8x** blast odds, AUC 0.83-0.94 on unseen months |
| **PRIMED** (`scanner.py`) | *Is the order book emptying out before a move?* | **~3x** blast odds per hour, both test halves |
| **WATCH / EARLY** (`detector.py`) | *Is the breakout starting this 5-min bar?* | Positive in all 8 out-of-sample cells on the watchlist |
| **Listings** (`listings.py`) | *Did Upbit or Binance just list a Delta coin?* | MEME on 2 Dec 2026: +60% in the announcement minute |

---

## 🚀 Run it

<details open>
<summary><b>Locally (30 seconds)</b></summary>

```bash
git clone https://github.com/dhyey-gosa/crypto-spikes-radar && cd crypto-spikes-radar
mkdir -p cache && tar -xzf deploy/hist.tar.gz -C cache   # 180 days of history, or: python hist.py 180

python scanner.py --flow-only      # watchlist alerts + PRIMED (the recommended mode)
python listings.py watch           # exchange listing alerts, second terminal
python edge2.py now                # today's top-20 loaded coins
```

Telegram alerts: set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` before starting.
</details>

<details>
<summary><b>24/7 in the cloud (free)</b></summary>

Click **Deploy to Render** above. `render.yaml` sets up a free web service in **Frankfurt**. `server.py` runs the scanner and listing watcher, restarts them on crash, keeps the instance awake, and serves a status page.

> ⚠️ **The scanner needs a clean IP of its own.** Binance futures returns 451 to US IPs (Streamlit Cloud, GitHub Actions, most free tiers). Render's shared IPs in Frankfurt and Singapore were tested on 2 Dec 2026: **99% of requests got 418 (IP banned by other tenants' bots)**. On Render, run only the listing watcher (`JOBS=listings`). Run the scanner on a home connection or a VPS with its own IP.

Own Linux VM instead? `sudo bash deploy/setup.sh <BOT_TOKEN> <CHAT_ID>` installs systemd services.
</details>

<details>
<summary><b>All commands</b></summary>

```bash
python scanner.py                     # every tier, every coin
python scanner.py --min-tier EARLY    # skip WATCH
python scanner.py --fut-heavy-only    # only futures-driven moves (futures >= 10x spot)
python scanner.py --once              # single scan
python backtest.py --days 30 --xv     # replay the universe with cross-venue context
python edge2.py study                 # retrain + walk-forward test the blast model
python edge2.py combo                 # 5m alerts inside vs outside the watchlist
python orderflow.py 60                # order-book study on the Binance bookDepth archive
python listings.py fetch && python listings.py study   # Upbit listing event study
python waves.py                       # ride-the-blast vs fade-the-dump
python -m unittest test_detector test_venues           # 26 unit tests
```
</details>

---

## 🔍 How a blast looks before it happens

The model learned this from **180 days × 199 coins**, walk-forward, never peeking at the future:

| Signal | What it means |
|---|---|
| 💤 **Tiny volume** (under $1M/day) | Thin coins move the most on little money |
| 🔁 **Repeat blaster** (8+ blasts in 90 days, last under 54h ago) | Same-coin blasts cluster **10-12x** within 24h. Other coins and sectors predict nothing |
| 🩳 **Negative funding** | Shorts are crowded: fuel for a squeeze |
| 📏 **Wide 24h range** | Already volatile |
| 📈 **Open interest up 12%+ over 3 days** | Positions building |
| 📉 **22%+ below the 7-day high** | Room to snap back |
| 🧱 **Thin order book, draining on both sides** | Asks *and* bids being pulled: nothing to stop a move |
| 🏦 **Futures volume ≥ 10x spot** | Futures-driven pump (RIVER was 30x) |

### What did NOT work (tested, so you don't have to)

- ❌ Ask vs bid imbalance in the book: no signal
- ❌ Heavy taker buying in the hour before: **fewer** blasts (0.6x)
- ❌ VPIN, absorption, compression, jump clustering: real, but the model already has them (AUC 0.921 → 0.919)
- ❌ Riding blasts with a trailing stop: +3.9%/trade one 90 days, losing the next. Fading does the mirror image
- ❌ Late entries on listings: bots take the first minute, about +1.5% left after
- ❌ Buying the watchlist blind: these coins dump as hard as they pump

---

## 📊 Results

<details>
<summary><b>Blast model v2: 180 days, walk-forward, top-20 per hour on unseen months</b></summary>

| Blast | Base rate | Top-20 precision | Blast coin-days caught | AUC |
|---|---|---|---|---|
| short (+15% / 4h) | 0.7% | 5.4% / 6.0% (7.7x / 8.4x) | 174/228, 192/228 | 0.91 / 0.94 |
| day (+30% / 24h) | 1.4% | 8.2% / 9.7% (5.9x / 7.1x) | 137/199, 147/191 | 0.83 / 0.89 |
| long (+50% / 72h) | 2.0% | 8.0% / 11.1% | 125/198, 130/180 | 0.76 / 0.86 |

Binned logistic regression (scorecard), 33 features, AdaGrad + L2, negatives downsampled 25% and corrected. Two unseen 30-day test months.
</details>

<details>
<summary><b>Order book before blasts: 249 short-blast onsets, 60 days, Binance bookDepth archive</b></summary>

| Book state | Blast odds per hour (half 1 / half 2) |
|---|---|
| Thick book | 0.75% / 1.0% |
| Thin book (depth within 1% < 8.3% of last hour's volume) | 4.7% / 4.9% |
| **Thin AND draining on both sides vs own last 6h** | **6.4% / 6.2%** |

Adds 1.7x on top of the model among high-score coins. Shipped as the **PRIMED** alert (needs ~6h of live samples to arm).
</details>

<details>
<summary><b>5-minute detector: 30 days, 199 coins (+15% target / -7% stop / 4h)</b></summary>

| Tier | Alerts | Win | Avg/trade |
|---|---|---|---|
| WATCH | 383 | 44% | +0.27% |
| EARLY | 467 | 36% | -0.10% |
| CONFIRMED | 213 | 31% | -0.86% (chasing) |

| On the watchlist? | Half 1 | Half 2 |
|---|---|---|
| EARLY on the watchlist | +2.00% (n=90) | +0.25% (n=114) |
| WATCH on the watchlist | +1.65% (n=73) | +0.37% (n=75) |
| EARLY elsewhere | -1.13% | -1.28% |

Cross-venue: FUT-HEAVY alerts +0.24% / +0.47%, spot-backed -0.45% / -0.88%.
</details>

<details>
<summary><b>RIVER replay, 30 Nov 2026 (IST, bar close)</b></summary>

| Time | Event | Price |
|---|---|---|
| 15:30 | Enters the top-20 watchlist | |
| 21:30 | WATCH conditions: volume 6x, OI +2.5% in 30m, price flat | 0.561 |
| 21:40 | **EARLY**, OI +4.9% | 0.576 |
| 21:45 | CONFIRMED, OI +11.8% | 0.596 |
| next morning | Peak | 1.35 |
</details>

<details>
<summary><b>Alert tiers (thresholds in detector.py)</b></summary>

| Tier | Fires when |
|---|---|
| WATCH | 15m volume ≥ 4x the 24h median, price flat (±2%) near the 24h high, OI +2% in 30m |
| EARLY | Close above the 24h high, volume ≥ 3x, 15m return ≥ +2%, taker buys ≥ 50% |
| CONFIRMED | Same with volume ≥ 6x and 15m return ≥ +4% |
| PRIMED | Watchlist coin, book depth ≤ 8.3% of hourly volume, asks and bids both down ~10% vs its last 6h |

All tiers skip: 24h volume under $1M, coins already up 40% on the day, dead-flat coins (24h range under 8%), falling OI. Tags: `IN-FLOW #k`, `FUT-HEAVY`, `THIN-BOOK`.
</details>

---

## 🗂️ Files

| File | Role |
|---|---|
| `detector.py` | Pure 5m features and tiers |
| `feeds.py` | Binance + Delta public endpoints, rate-limit aware |
| `venues.py` | Bybit / Bitget / Gate open interest and futures vs spot volume |
| `scanner.py` | Live 5m loop, watchlist, PRIMED |
| `alerts.py` | Console, beep, CSV, Telegram |
| `hist.py` · `edge2.py` | 180-day cache and blast model v2 (`edge2_model.json`) |
| `edge.py` | v1 30-day watchlist |
| `orderflow.py` · `listings.py` · `waves.py` | Order-book, listing and ride/fade studies |
| `backtest.py` | Universe replay |
| `server.py` · `render.yaml` · `deploy/` | 24/7 hosting |

---

## ⚠️ Read this before trading

This is a **radar, not a money printer**. It tells you which coins are loaded and when the odds tilt, at 3-8x normal. It does not tell you the move will happen, and blindly buying alerts is roughly breakeven. Tested regimes are a few months long, and PRIMED has not yet been tested as trades. Perps with leverage can wipe you out in minutes. **Not financial advice.** Paper-trade first.
