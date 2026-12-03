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

## 11. After the blast: the ping-pong (`chop.py aftermath`)

310 coin-specific blasts (+30% from a low within 24h), 180 days, 200 coins. Market-wide crash-and-rebound days (21-22 Aug 2026, when 76 coins "blasted" off one wick) are excluded. Per-day table: [`aftermath_by_day.csv`](../data/aftermath_by_day.csv).

| | Blast day | Day +1 | Day +2 | Days +3 to +6 | Days +7 to +14 |
|---|---|---|---|---|---|
| Daily range vs the coin's normal | 3.8x | 1.7x | 1.4x | 1.2x | 1.0-1.2x |
| Volume vs normal | 8.9x | 2.8x | 1.9x | 1.1-1.4x | about 1.0x |
| Close vs blast peak | -17% | -18% | -20% | -21% to -22% | -22% to -23% |
| On a "top movers" screen (abs 24h change ≥10%) | 60% | 33% | 20% | 15-18% | 14-19% |
| A new +30% rally that day | 35% | 21% | 11% | 7-10% | 7-12% |

- **The blast is mostly over by the close.** The coin closes the blast day 17% under its peak and keeps bleeding to about -23% over two weeks, but stays about 10% above where it started.
- **Ping-pong is real but short.** The range is elevated for about 6 days, volume for about 3. 8% swings over 14 days: median 10 before the blast, 16 after. 4% hourly candles: 5.7% of post-blast hours vs 1.4% normally.
- **Movers lists are flooded with these coins.** Coins 1-14 days after a blast fill 42% of the hourly top-10 abs-24h-change slots while being 11% of coin-hours. Over the next 24h they reach +15% 34% of the time and -15% 30%: wilder both ways than other movers (23% / 16%), with no direction.
- **The chop cannot be faded naively.** Shorting after +8% in 4h and buying after -8%, held 4h: -0.33% per trade after 0.15% cost, 51% win (n=5888). The swings keep going about as often as they snap back.
- **Second legs are front-loaded.** A new +30% rally comes on the blast day itself 35% of the time and on day +1 21%. From day +3 it is 7-12% a day, still about 3x a quiet coin (2.9%).

## 12. When blasts happen (`chop.py timing`)

The same blasts, by the IST hour of the biggest hourly gain (Binance 1h bars start at :30 IST). Lift is the share vs a flat 1/24. Table: [`blast_hours_ist.csv`](../data/blast_hours_ist.csv).

- **Hot windows:** 13:30-15:30 IST (x1.7-1.8, Europe open and the 08:00 UTC funding) and 19:30-21:30 IST (x1.3-2.0, US pre-market and open, the 16:00 UTC funding).
- **Dead zone:** 00:30-09:30 IST (x0.4-0.85). Quietest: 04:30.
- **Peaks** (top of the blast) land later: 15:30 (x1.7) and 18:30 (x1.8).
- **Chop swings** (4% hourly candles after a blast) follow the same clock: busy 07:30-21:30, quiet 01:30-05:30. Normal coins have one spike at 20:30 (x2.2, US data and open).
- **Weekdays:** Friday highest (x1.2), Wednesday lowest (x0.7). Weekends are not special.
- About 17 blasts per hour bucket are expected, so a x1.8 bucket is about 3 standard deviations: real, but use it as a prior, not a rule.

## 13. The pre-blast checklist (`chop.py checklist`, live: `chop.py now`)

For every feature, the decile with the highest +15%-in-4h rate on the first 110 days becomes a rule. Near-duplicates are dropped and the top 8 kept ([`checklist_rules.csv`](../data/checklist_rules.csv)). Coin-hours every 2h; test = last 60 days, never seen when picking thresholds.

| # | Condition | Plain words | Train lift |
|---|---|---|---|
| 1 | `hrs_since_rally` < 36 | blasted in the last 1.5 days | x12.4 |
| 2 | `rng24` ≥ 16.7% | 24h high/low range already wide | x7.3 |
| 3 | `oi_turnover` < 0.14 | open interest small vs volume: no leveraged crowd yet | x7.0 |
| 4 | `vpin24` < 0.068 | buy and sell flow balanced over 24h | x6.7 |
| 5 | `n_rally90` ≥ 7 | serial blaster (7+ rallies in 90 days) | x5.6 |
| 6 | `absorption` in [-0.10, 0.05) | the move is not explained by one-sided flow | x5.6 |
| 7 | `vpin4` < 0.050 | flow balanced over the last 4h too | x5.4 |
| 8 | `jumps24` ≥ 2 | 2+ hourly candles of 3% or more in 24h | x5.3 |

Out of sample ([`checklist_test.csv`](../data/checklist_test.csv)):

| Lit | Coin-hours | +15% in 4h | -15% in 4h |
|---|---|---|---|
| 0-2 | 129,135 | 0.1-0.6% | 0.0-0.2% |
| 4 | 2,567 | 2.5% | 0.9% |
| 6 | 1,898 | 6.9% | 2.8% |
| 7 | 1,960 | 11.2% | 6.0% |
| 8 | 1,399 | 17.2% | 16.1% |

- **All 8 lit = a coin flip on direction.** Those coins are in post-blast ping-pong: they explode, but up and down about equally.
- **Just lit beats long lit:** 6+ conditions that were 3 or fewer 12h earlier gave +15% 14.0% vs -15% 6.0% (n=695). Lit for 12h+: 10.8% vs 7.8%.
- **The first blast is the clean signal** ([`checklist_first_blast.csv`](../data/checklist_first_blast.csv)). Coins with no +30% rally in 7 days, counting only the 6 non-history conditions:

| Lit (of 6) | Coin-hours | +15% in 4h | -15% in 4h |
|---|---|---|---|
| 0 | 95,169 | 0.10% | 0.04% |
| 3 | 2,753 | 0.87% | 0.22% |
| 4 | 1,189 | 1.85% | 0.34% |
| 5 | 521 | **5.18%** | **0.38%** |
| 6 | 169 | **8.28%** | **0.00%** |

The shape: price already stretching (wide range, 2+ jumps) while order flow stays balanced and open interest stays small vs volume. Someone is moving it before the leveraged crowd arrives, and when it goes, it goes up. Caveat: 5 and 6 lit are only about 27 and 14 positive coin-hours, a few dozen real events at most. Treat it as a strong lead to verify live, not a proven edge.

- **Lead time:** 75% of test blasts had 4+ conditions lit somewhere in the 24h before the 4h window, usually the whole 24h, because most blasts are second legs of coins already in ping-pong.

## 14. More data, a stronger model, and the test that mattered (`lab.py`)

Everything above used 180 days and often judged rules on 30-60 days. This study rebuilt the pipeline to find out what survives a full year.

- **Data:** 730 days of hourly bars, open interest, funding and cross-venue volume for all 522 Binance USDT perps (`hist.py 730 --all`), plus Delta Exchange's own hourly candles for its 199 coins (`delta_hist.py`).
- **Rows:** 3.66 million coin-hours, 67 features, about 23,000 pump examples (the 180-day set had about 2,900).
- **Model:** gradient-boosted trees (xgboost), one model each for pump +15%/4h, dump -15%/4h, pump +30%/24h, dump -20%/24h, and "+30% before -10%".
- **Test:** 12 thirty-day folds. Each fold is predicted by a model trained only on data that ended 72 hours earlier. Signal thresholds come from the previous fold.
- **Trades are simulated on Delta's own candles**, only when the coin had at least $150k of Delta volume in the last 24h, with 0.32% cost per trade (taker fee both ways, 18% GST, 0.2% slippage) and funding on shorts.

**What works: finding where the move will be** (liquid Delta coins, 11 unseen months)

| State | Moved 15%+ within 24h | Reached +15% | Reached -15% |
|---|---|---|---|
| HOT (top 10% of pump + dump odds) | **57.8%** | 33.2% | 31.2% |
| HOT, top 1% | **90.8%** | 55.2% | 59.0% |
| Not hot | 8.0% | 5.5% | 2.7% |
| Chop (blast in the last 14 days, not hot) | 15.4% | 10.6% | 5.2% |
| Quiet | 5.1% | 3.4% | 1.7% |

The HOT rate was between 46% and 76% in every one of the 11 months. AUC: 0.92 (pump 4h), 0.94 (dump 4h), 0.88 (pump 24h), 0.90 (dump 24h).

**What does not work: direction**

- The model's lean is a weak tilt. PUMP lean: +15% 29% vs -15% 21%. DUMP lean: 34% vs 39%.
- **Buying the top 0.2% by edge score:** +0.21% per trade with +30/-10 (6 of 11 months), -0.27% with a trailing exit (4 of 11). 263 of 293 of those signals were coins that had blasted in the last 48 hours, and their next day was a coin flip.
- **The checklist from study 13:** -0.03% per trade over 854 trades, positive in 4 of 11 months. The "+70% in 9 weeks" follow-up came from October and November 2026 only.
- **Quiet coins only:** +0.03% per trade (n=213).
- **Shorting when dump odds lead:** +0.26% per trade with funding (n=1008, 6 of 11 months); a random short made -0.24%. It turns negative if stop-outs fill 2% worse or costs rise 0.5%.
- **On all 522 Binance coins** at Binance prices and 0.15% cost, the top 0.05% by pump odds made +1.05% per trade (9 of 11 months). The edge is small and does not carry to Delta's thinner, costlier subset.

All rows: [`v3_results.csv`](../data/v3_results.csv).

## 15. Does the 5-minute tape give the direction? (`m5.py`, `trigger.py`)

A year of 5-minute bars for the 165 coins that are ever liquid on Delta. Trigger: close beyond the prior 24h high (long) or low (short), 2% in 15 minutes, 15-minute volume 3x normal, takers on the same side. 10,462 triggers. Each is traded with and without the hourly model as a gate.

| Rule (stop 4%, target 12%, 4h) | Trades | Per trade | Months positive |
|---|---|---|---|
| Long every breakout | 3,742 | -0.49% | 1 of 11 |
| Long breakouts on HOT coins | 1,247 | -0.43% | 1 of 11 |
| Long breakouts on coins that are not hot | 2,576 | -0.52% | 1 of 11 |
| Short breakdowns on HOT coins | 427 | -0.41% | 4 of 11 |

Four other exits (wider stops, trailing, up to 48h) were all negative too. **Study 1's "+0.7% per trade on watchlist coins" came from 30 days; it does not hold over a year.** A warning about small samples from this very study: on the first 20 coins downloaded, the HOT gate showed +0.40% per trade and 9 of 11 months. With all 165 coins it was -0.43%.

## 16. Delta Exchange liquidity

Median Delta coin: about $28,000 of volume a day. Coins above $150k a day: 52 of 199. Above $1M: 22. A blast on a coin you cannot get filled on is not a trade, so the tracker flags those as thin and every test above skips them.

## 17. Does the order book or trader positioning give the direction? (`book_hist.py`, `direction.py`)

Binance's public archive has a year of order-book depth (USD within 1% to 5% of the price, every 30 seconds) and trader positioning (top-trader long/short by accounts and by positions, all-account long/short, taker buy/sell ratio, every 5 minutes). Downloaded for the 7,971 coin-days around every hot signal: 42,794 hot coin-hours, 194 coins. Question: within 24h, does +15% or -15% come first?

- **One feature at a time, the tilts are small.** Up came first 56% of the time overall. Top traders most long: 60% vs 51% when least long. Takers buying over 4h: 61% vs 53%. More bids than asks within 5%: 59% vs 53%.
- **As a model, the new data adds almost nothing.** Walk-forward over 8 months, a direction model on what we already had scores AUC 0.560. Adding all 26 book and positioning features: 0.566. A coin flip is 0.50.
- **Trading the calls at Delta prices** (0.32% cost, funding on): buying the 15% most "up" loses 0.2% to 0.6% per trade (3 of 7 months at best). Shorting the 15% most "down" makes 0.2% to 0.55% per trade (4-5 of 7 months).

So direction is slightly predictable, not tradeably so on the long side, and the same faint short lean from study 14 shows up a third time. Limits of this test: the archive's finest depth band is 1%, and it has no liquidations. [`recorder.py`](../radar/recorder.py) captures both at finer grain going forward, but this result is a reason to expect little from them.

## 18. Direction ideas from the research literature (`factors.py`, `unlocks.py`, `lag.py`)

Ideas with published support, each tested here. Trades are at Delta prices on Delta-liquid coins, 0.32% cost, funding included, over 2 years (25 thirty-day blocks) unless noted.

| Idea (source) | Rule | Per trade | Months positive |
|---|---|---|---|
| Daily reversal ([Up or down?](https://ideas.repec.org/a/eee/finana/v78y2021ics1057521921002349.html), [CERGE-EI WP 730](https://www.cerge-ei.cz/pdf/wp/Wp730.pdf)) | buy the day's worst 10%, hold 24h | -0.75% | 8 of 25 |
| | short the day's best 10%, hold 24h | -0.09% | 13 of 25 |
| Momentum | buy the day's best 10% | -0.49% | 6 of 25 |
| Negative funding means a squeeze | buy when funding ≤ -0.1% | -0.97% | 4 of 25 |
| Positive funding means crowded longs | short when funding ≥ +0.1% | +0.39% (n=289) | 12 of 20 |
| Fade the blast | short coins up 40%+ in 24h, 10% stop | +1.14% (n=788, t=2.0) | 17 of 25 |

- **The fade does not hold up.** On all 522 Binance coins the same rule makes +0.07% (n=3,326, 12 of 25 months). Checking every hour instead of every 4 hours cuts the Delta result to +0.42%. Stop-outs filling 2% worse take it to zero.
- **Negative funding is a bearish sign here, not a squeeze signal.** Buying it lost about 1% per trade in 21 of 25 months.
- **Token unlocks** ([Keyrock's 16,000-event study](https://keyrock.com/from-locked-to-liquidity-what-16000-token-unlocks-teach-us/) reports about 90% are negative). 262 cliff unlocks on 57 of our coins: coins fell 10.4% over the 30 days before, but the median coin fell about as much (+1.2% vs market, t=1.0). Unlocks of 5%+ of supply: 2.8% worse than the market over the prior 14-30 days, down in 62-68% of cases, n=58, t about -1.0. A lean, not a signal.
- **Does Delta lag Binance?** ([Binance leads Hyperliquid by about 700 ms](https://arrakis.finance/blog/crypto-price-discovery).) 12 minutes of live best bid/ask on Delta's 20 busiest coins: on 24 Binance jumps of 0.25%+ within a second, Delta's mid took a median 0.97 s to cover half the jump, and in 38% of cases had not after 10 s. But buying Delta's quote at the jump and marking it at Binance's new price left -0.04% after fees (median; positive in 42%). The direction is known a second early; Delta's spread and fees are wider than the gap. 24 jumps is a small sample, and Delta's public feed sent 100x fewer updates than Binance's, so part of the lag may be the feed.

- **Doing the opposite of the losing rules does not win either.** Flipped, they land near zero: short the day's worst 10% +0.02%, short when funding is ≤ -0.1% +0.05%, fade 5-minute range breaks -0.08% to -0.20% (all 10 trigger and exit combinations). A rule that loses about what it costs to trade has no information in it, so its mirror pays the same costs for the same nothing. Before costs the 5-minute fade is slightly positive (+0.1% to +0.25% per trade, n about 4,000), which is smaller than Delta's 0.32% taker cost.

## What this means

1. The radar is an **attention tool**: it tells you which few coins will move hard in the next day and which "top movers" are dead chop. That part is real and stable month to month.
2. **No mechanical rule tested here makes money on Delta after costs**: not buying signals, not the checklist, not shorting, not following breakouts, not order-book or positioning signals. Rules that looked good did so on 30-60 days.
3. If you trade these coins, the direction call is yours, costs and stop fills decide the outcome, and size should assume that.

## Not done yet

- **Liquidations and fine-grained depth.** Study 17 tested the archived order book (1% bands) and positioning: almost no direction in them. Liquidations have no archive, and neither does depth closer than 1% or Delta's own book, so [`radar/recorder.py`](../radar/recorder.py) records those going forward (started 3 Dec 2026). It needs 2-3 months before a test means anything.

- Trade-level P&L of PRIMED alerts (only blast odds measured so far). Given studies 14-15, expect it to need a year of order-book data before it can be trusted
- Holder concentration and on-chain wallet flows
- A live track record: run `scorecard.py` daily
- A live track record of first-blast setups (`chop.py now`): the 5-6 tier rests on a few dozen events
- A dump model, to give the ping-pong coins a direction
