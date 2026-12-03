# Data

Every CSV here is produced by a script in [`radar/`](../radar). Times are IST (UTC+5:30). Returns are fractions (0.05 = +5%).

| File | Rows | What it is | Made by |
|---|---|---|---|
| [`results_summary.csv`](results_summary.csv) | 41 | Every headline number in one table, with the test halves side by side | hand-collected from the studies |
| [`scorecard_2026-12-02_blasts.csv`](scorecard_2026-12-02_blasts.csv) | 13 | Each blast on 2 Dec 2026 and whether the watchlist had it beforehand | `python radar/scorecard.py` |
| [`scorecard_2026-12-02_watchlist.csv`](scorecard_2026-12-02_watchlist.csv) | 16 | The top-20 list every hour that day and how many blasted within 4h | `python radar/scorecard.py` |
| [`watchlist_latest.csv`](watchlist_latest.csv) | 60 | Latest top-20 for short / day / long blasts with model probability and key features | `python radar/export.py --live` |
| [`backtest_alerts_30d.csv`](backtest_alerts_30d.csv) | 1063 | Every 5m detector alert over 30 days with trade result and cross-venue context | `python radar/backtest.py --days 30 --xv --csv ...` |
| [`backtest_rises_30d.csv`](backtest_rises_30d.csv) | 161 | Every +30%-in-12h rise in those 30 days: caught early, late or missed | same |
| [`orderflow_samples.csv`](orderflow_samples.csv) | 11,619 | Coin-hours with order-book depth, drain and imbalance, and whether a blast followed | `python radar/orderflow.py 60`, then `export.py` |
| [`upbit_listings.csv`](upbit_listings.csv) | 120 | Upbit new-listing announcements with the price path on Binance futures | `python radar/listings.py fetch`, then `export.py` |
| [`waves_trades.csv`](waves_trades.csv) | 6,565 | Ride-the-blast and fade-the-dump trades over 180 days | `python radar/waves.py`, then `export.py` |
| [`delta_binance_gaps_7d.csv`](delta_binance_gaps_7d.csv) | 199 | Per coin: how far Delta's price strays from Binance | `python radar/gaps.py` |
| [`aftermath_by_day.csv`](aftermath_by_day.csv) | 16 | The day before, the blast day and 14 days after 310 blasts: range, volume, drift, movers-list share, second legs | `python radar/chop.py aftermath` |
| [`blast_hours_ist.csv`](blast_hours_ist.csv) | 24 | Blast bursts, blast peaks and chop swings by IST hour, with lift vs a flat 1/24 | `python radar/chop.py timing` |
| [`checklist_rules.csv`](checklist_rules.csv) | 8 | The 8 pre-blast conditions and their thresholds (learned on the first 110 days) | `python radar/chop.py checklist` |
| [`checklist_test.csv`](checklist_test.csv) | 9 | Pump and dump rates by number of conditions lit, last 60 days (out of sample) | same |
| [`v3_results.csv`](v3_results.csv) | 25 | The year-long v3 test: what the HOT state means, every trading rule at Delta prices, Delta liquidity | `python radar/lab.py report` / `exits`, `python radar/trigger.py` |
| [`checklist_first_blast.csv`](checklist_first_blast.csv) | 7 | Same, only for coins with no +30% rally in the last 7 days | same |

## Column notes

**Scorecard blasts**: `onset_ist` is the hour close the move is measured from. `called` = on the top-20 at any hour in the 12h before the onset. `lead_hours` 12 means 12 or more.

**Backtest alerts**: long at the next bar's open, +15% target, -7% stop, 4h max, 0.15% cost. `max_favourable_excursion` = best price reached. `fut_heavy` = futures volume at least 10x spot. `oi30_*` = open interest change over 30 minutes per venue.

**Order flow**: `depth_vol` = USD resting within ±1% of mid divided by the last hour's volume (under 0.083 = thin). `ask_change_vs_6h` / `bid_change_vs_6h` = last hour's depth vs the previous 6 hours (under 0.9 = draining). `blast_next_4h` = +15% within 4 hours.

**Upbit listings**: moves are relative to the close of the minute before the announcement.

**Aftermath**: `range_x_normal` and `volume_x_normal` compare that day with the median day of the 14 days before the blast. `efficiency` = abs(net move) / sum of abs(hourly moves); 1 is a straight line, normal coins sit near 0.15. `pct_on_movers_list` = share of blasts whose abs 24h change was ≥10% at that day's close.

**Checklist**: a coin-hour "lights" a condition when the feature falls in the range in `checklist_rules.csv`. `pump_15pct_4h` / `dump_15pct_4h` = share that reached +15% / -15% within the next 4 hours.

## Recorded data (`rec/`, not in git)

`python radar/recorder.py` writes one CSV per UTC day per stream and gzips finished days. Missing minutes mean the recorder was not running; nothing is filled in.

| Stream | One row is | Columns |
|---|---|---|
| `liquidations` | one forced liquidation on Binance futures (all coins) | `ts_ms`, `symbol`, `liquidated` (long or short), `price`, `qty`, `usd` |
| `book_binance`, `book_delta` | one coin, once a minute | `mid`, `spread`, `bid_X` / `ask_X` = USD resting within X of the mid (0.001 = 0.1%), `bid_reach` / `ask_reach` = how far the fetched levels go (a band wider than the reach is a lower bound), best bid/ask size in USD |
| `delta_tickers` | one Delta perp, once a minute | `mark`, best bid/ask and sizes, `oi_usd`, `turnover_usd`, `funding` |
| `oi_binance` | one coin, every 5 minutes | `open_interest` in coins |
