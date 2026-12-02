# Research log

Everything tested, what held up out of sample, and what did not. Raw numbers: [`data/results_summary.csv`](../data/results_summary.csv).

Method rules used throughout:
- **No lookahead.** Features at hour T use only bars closed by T. Labels look forward from T.
- **Two halves or walk-forward.** A rule counts only if it works in both test halves (or on unseen months after training).
- **Costs.** 0.15% round trip on every trade. Funding charged in the ride/fade tests.
- **Thresholds are set from data, never by eye.**

---

## 1. The 5-minute detector (`detector.py`, `backtest.py`)

30 days, 199 coins. Long at the next open, +15% target, -7% stop, 4h max.

| Tier | Alerts | Win | Avg/trade | Followed by +30% in 12h |
|---|---|---|---|---|
| WATCH | 383 | 44% | +0.27% | 3% |
| EARLY | 467 | 36% | -0.10% | 5% |
| CONFIRMED | 213 | 31% | -0.86% | 9% |

161 rises of 30%+ in 12h: 47 caught before the half-way point (median 15 min earlier), 33 late, 81 missed ([`backtest_rises_30d.csv`](../data/backtest_rises_30d.csv)).

Robust filters (both halves): open interest not falling over 30m, 24h range at least 8%. CONFIRMED is the clearest sign that a move is real, but buying it is chasing. No exit variant (wider targets, tighter stops, longer holds) fixed this.

## 2. Cross-venue context (`venues.py`)

24h futures vs spot volume on Binance + Bybit + Bitget, and 30m OI on Binance, Bybit, Gate.

| | Half 1 | Half 2 |
|---|---|---|
| FUT-HEAVY (futures ≥ 10x spot, or no spot) | +0.24%, 41% win | +0.47%, 44% win |
| Spot-backed | -0.45%, 32% win | -0.88%, 34% win |

Before its breakout RIVER was 30x (spot only on Bitget, $0.45M/day). OI rising on several venues at once added nothing.

## 3. Watchlist v1 (`edge.py`)

Hourly percentile score over 110k coin-hours. Coins that rallied 30% in the last 7 days had 7.5x / 6.4x the base rally rate. The top-20 list: 8.2% rallied 30%+ in 24h vs 1.37% base (6.0x). RIVER was on the list from 15:30 IST on 30 Nov, 6 hours early.

## 4. Blast model v2 (`hist.py`, `edge2.py`)

180 days of hourly data, binned logistic regression (quantile bins plus a missing bin, AdaGrad with L2, negatives downsampled to 25% and corrected). Walk-forward: two unseen 30-day months.

| Blast | Base | Top-20 precision | Coin-days caught | AUC |
|---|---|---|---|---|
| short (+15% / 4h) | 0.7% | 5.4% / 6.0% | 174/228, 192/228 | 0.91 / 0.94 |
| day (+30% / 24h) | 1.4% | 8.2% / 9.7% | 137/199, 147/191 | 0.83 / 0.89 |
| long (+50% / 72h) | 2.0% | 8.0% / 11.1% | 125/198, 130/180 | 0.76 / 0.86 |

What a pre-blast coin looks like:
- under $1M daily volume
- a repeat blaster (8+ blasts in 90 days, the last under 54h ago)
- recently negative funding
- a wide 24h range
- OI up 12%+ over 3 days
- 22%+ below its 7-day high

**Contagion:** after *this coin* blasts, the odds of another blast within 24h are 10-12x. Blasts in other coins or in the same sector: about 1x.

**Money:** buying the list blind loses (-0.1% to -0.6%). WATCH/EARLY alerts on the list were positive in all 8 half-period tests (about +0.7%).

## 5. Live scorecard, 2 Dec 2026 (`scorecard.py`)

Hours after the model file was written only, so nothing here was seen in training.

- **Short blasts:** 8 of 11 were on the list before they started, most 12h+ early (VANA, H, BLESS, EVAA ×2, PIEVERSE, ARIA, RARE).
- **Missed:** MEME (an Upbit listing, which no chart can foresee), SAHARA, MON.
- **Precision:** 7.0% of top-20 slots blasted +15% within 4h, vs 1.1% for all coins (6.3x).

Per-blast detail: [`scorecard_2026-12-02_blasts.csv`](../data/scorecard_2026-12-02_blasts.csv).

## 6. Order book (`orderflow.py`)

Binance futures bookDepth archive (depth at ±1..5% every ~30s), 249 short-blast onsets over 60 days ([`orderflow_samples.csv`](../data/orderflow_samples.csv)).

| Book state | Blast odds per hour |
|---|---|
| Thick | 0.75% / 1.0% |
| Thin (depth within 1% < 8.3% of last hour's volume) | 4.7% / 4.9% |
| **Thin AND draining on both sides vs own last 6h** | **6.4% / 6.2%** |

Asks *and* bids get pulled before a blast: liquidity leaves, then price gaps. This adds 1.7x on top of the model within high-score coins, and ships as the **PRIMED** alert.
- Ask/bid imbalance: no signal.
- Heavy taker buying in the hour before: 0.6x, so fewer blasts.

## 7. Microstructure features

Hourly VPIN, absorption (volume without price movement), compression × activity, and jump clustering (Hawkes-style). Each separates blasts on its own, but the model already captures them: AUC 0.921 → 0.919. Not used.

## 8. Exchange listings (`listings.py`)

120 Upbit "new trading support" notices 2024-26 ([`upbit_listings.csv`](../data/upbit_listings.csv)).
- The announcement minute high: median +18% (KRW markets +24%). Bots polling the API take it.
- Entering 1-5 minutes late on KRW listings: +1.3% to +1.9% over the next hour (n=52, flips sign by half-year).
- MEME on 2 Dec 2026 was this: Upbit KRW+USDT, 15:42:07 IST, +60% inside the minute.

## 9. Ride the blast or fade the dump (`waves.py`)

180 days hourly, trailing stops, funding charged ([`waves_trades.csv`](../data/waves_trades.csv)). The two are mirror images: riding won the second 90 days (+3.9%/trade), fading won the first. A regime switch on each strategy's own recent results also failed.

## 10. Delta vs Binance prices (`gaps.py`)

7 days, 199 coins ([`delta_binance_gaps_7d.csv`](../data/delta_binance_gaps_7d.csv)).
- **Typical gap:** 0.21%.
- **Big gaps (bars where Delta traded):** over 3% only 28 times in the week, 17 of them MEME on its listing day. Over 10% once.
- **Empty bars:** 62% of Delta 5m bars have no trade at all, so the chart repeats a stale price.
- **Takeaway:** read signals on Binance, trade on Delta, and expect slippage at the blast.

## Not done yet

- Trade-level P&L of PRIMED alerts (only blast odds measured so far)
- Holder concentration and on-chain wallet flows
- A live track record: run `scorecard.py` daily
