# XAUUSD M15 Confluence · paired tick replay

**Execution is more precise. Predictive improvement remains unproven.** The original combined strategy produced no orders. The revision produced 22 plans, eight fills, four moves to 1R and one final target under the default research exit policy. Its two independent runs lost a total of $179.50 at 0.10 lots. The original's win rate and entry accuracy are undefined.

## What changed

- Automatic Demo execution accepts only Confluence pending limits. A chart attachment alone cannot place a market order. Separately authorized Price Action market signals retain the reference entry and zone and reject resolved signals, out-of-zone quotes and adverse deviations over ten points.
- A continuation must agree with the EMA trend. The entry is the closest cent to the preferred 70.5% depth within the 61.8%–78.6% retracement band and a valid support or resistance area. Eligible areas are the confirmed broken swing ±0.15 ATR and, with a same-direction LuxAlgo break within eight bars, a matching Smart Zone. A swing retest can qualify independently of LuxAlgo. The combined variant measures the origin across every post-pivot candle. The standalone variant retains its prior logic.
- The strategy selects a limit once at the break close, caps the target against opposing structure and checks the existing risk and estimated cost bounds. It does not chase subsequent extensions. An earlier fill, first retest, expiry, superseding break, invalidation or open position ends the setup. A timed limit already reached at the first submission quote is skipped. The broker receives an explicit expiration of 12 M15 intervals after submission by default.
- Demo checks reconciled positions during evaluation and again before submission. The prior bundled revision stays available. Upgrading preserves edited drafts and leaves custom saved revisions alone. The existing deployment remains pinned while it has a working limit.

## Data and method

The [original](baseline.py) and [revision](../../examples/xauusd-m15-strategy.py) used identical, ordered MetaQuotes Demo XAUUSD Bid/Ask history and default combined parameters in the [project simulator](../../backend/chartfinance/research/simulator.py). Both start flat with $10,000, 0.10 lots, a contract size of 100 and 600 warmup bars. Each period starts independently. Dates use the stored MT5 clock. The primary model includes the observed spread, zero added slippage, commission and swap, and the research stop move to entry at 1R. Here 1R means the initial distance from fill to stop. Price improvement can change that distance and the simulated target.

| Period | Closed M15 bars | Ordered quotes | Original plans / fills | Revised plans / fills | Revised net | Max equity drawdown |
|---|---:|---:|---:|---:|---:|---:|
| Jun 2 – Dec 31, 2025 | 13,844 | 24,585,799 | 0 / 0 | 5 / 1 | −$0.70 | 0.70% |
| Jan 2 – Dec 15, 2026 | 21,909 | 141,088,202 | 0 / 0 | 17 / 7 | −$178.80 | 4.11% |
| Oct 1 – Dec 15, 2026, independent restart | Subset | Subset | 0 / 0 | 3 / 2 | −$199.00 | 2.60% |

The October restart overlaps the second row and is excluded from totals. The design used observations from 2026. The earlier 2025 period provided a separate check with the same rules, but only one order filled. The terminal had no quotes for the requested opening week of January 2025, so the earlier replay begins in June, the first available complete month. No parameters were optimized against these results.

Every native bar had executable quotes. The replay kept 95,087 additional quotes across 25 intervals without corresponding native candles. They could affect resting orders and exits but did not create artificial strategy closes in the primary run. Two native bars differed from reconstructed Bid OHLC. Repeating both periods with tick-derived candles and tick counts after warmup gave identical trade and P&L outcomes. Flat periods without a position or pending order skip redundant simulator calls. Both scripts have only a bar handler.

## Entry accuracy and outcomes

| Measure across the two primary periods | Original | Revised |
|---|---:|---:|
| Filled plans | — | 8 / 22 (36.4%) |
| Fills at limit or better | — | 8 / 8 |
| Actual fills inside the exact overlap | — | 3 / 8 |
| Favorable executable price after one hour | — | 4 / 8 |
| Reached 1R before the original stop | — | 4 / 8 |
| Final target / stop after 1R / original stop | — | 1 / 3 / 4 |
| Positive realized P&L | — | 1 / 8 (12.5%) |
| Net P&L, sum of independent runs | $0.00 | −$179.50 |

All eight submitted limit prices were inside the selected overlaps. Five fills improved past an edge by 0.04–0.36 price units. A resting limit caps the adverse execution price and cannot guarantee a two-sided fill range. The eight filled setups all used the broken-swing rule. The LuxAlgo plus Smart Zone route has no filled sample. Ten plans expired and four were canceled. The three stop moves to entry realized small losses because the executable quote crossed the stop.

[Independent checks](verify_fills.py) reproduced every filled signal using only the last 602 bars, verified the first qualifying Ask for buys or Bid for sells, and measured the executable closing side one hour later regardless of actual exit. The one-hour move measures entry direction independently of the exit rule. It is not realized P&L.

| Signal candle | Side | Limit | Fill | Move after 1h in R | Research exit | Net USD |
|---|---|---:|---:|---:|---|---:|
| 2025-07-07 13:30 | Sell | 3306.77 | 3306.87 | +0.58 | Stop after 1R | −0.70 |
| 2026-04-07 20:30 | Buy | 4665.87 | 4665.83 | +2.22 | Target | +240.10 |
| 2026-04-23 03:00 | Sell | 4722.20 | 4722.36 | −1.34 | Stop | −92.70 |
| 2026-06-17 20:30 | Buy | 4365.16 | 4364.80 | −6.63 | Stop | −121.40 |
| 2026-07-27 03:00 | Buy | 4095.12 | 4095.00 | +0.18 | Stop after 1R | −3.50 |
| 2026-09-14 01:00 | Sell | 4342.24 | 4342.32 | +0.74 | Stop after 1R | −2.30 |
| 2026-10-01 03:15 | Sell | 4152.00 | 4152.08 | −0.74 | Stop | −58.70 |
| 2026-12-07 01:00 | Buy | 3787.77 | 3787.63 | −1.40 | Stop | −140.30 |

## Sensitivity to execution assumptions

| Revised model | 2025 net | 2026 net | Sum | 2026 max drawdown |
|---|---:|---:|---:|---:|
| Research defaults | −$0.70 | −$178.80 | −$179.50 | 4.11% |
| $3.50 commission per lot per side and five points of modeled slippage | −$2.40 | −$190.10 | −$192.50 | 4.20% |
| Demo-style fixed SL and final TP rounded to cents | −$47.60 | +$56.00 | +$8.40 | 4.74% |
| Tick-derived candles | −$0.70 | −$178.80 | −$179.50 | 4.11% |

The original stayed flat in every scenario. The 2026 research profit factor was 0.57. Keeping the fixed stop lifted it to 1.10, largely because the September sell reached its final target later. One changed outcome dominates this difference. The fixed-stop simulation excludes broker latency, disconnections, queueing, order rejections and account-level risk limits. It is an approximation of Demo execution. The five historical chart market orders in the [earlier investigation](../entry-review/report.md) belong to a different signal source and are excluded.

**Conclusion.** The changes correct order routing and make entry timing testable. Eight fills are insufficient to establish an accuracy improvement. The revised rules remain selective, and the default replay lost money. Collect additional forward Demo observations before drawing a performance conclusion.

## Artifacts and reproduction

- [2025 results](2025_results.json) and [2026 results](results.json) include source and history fingerprints, coverage, order counts, costs and drawdowns.
- [2025 primary trades](2025_revised_full.csv), [2026 primary trades](revised_full.csv), [2025 fixed-stop trades](2025_revised_fixed.csv) and [2026 fixed-stop trades](revised_fixed.csv) contain the fill and exit details.
- [History capture](capture.py) uses MT5 history calls only. Files are cached in `%LOCALAPPDATA%\ChartFinanceMT5\confluence-<year>-v2`. Reuse the existing capture for repeatability. Refreshing broker history can change results.

Run from the repository root in PowerShell. Run capture before comparison only if a year's cache is absent.

```powershell
foreach ($year in 2025, 2026) {
    $env:CF_REPLAY_YEAR = "$year"
    # .venv/Scripts/python.exe backtests/confluence-v2/capture.py
    .venv/Scripts/python.exe backtests/confluence-v2/compare.py
    .venv/Scripts/python.exe backtests/confluence-v2/verify_fills.py
}
Remove-Item Env:CF_REPLAY_YEAR
```
