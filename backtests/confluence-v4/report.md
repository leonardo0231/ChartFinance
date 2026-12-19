# XAUUSD M15 Confluence · V4 against V3

**Keep V3 as the default.** V4 retained 97.0% of trades and improved all four headline measures across the two historical runs. The improvement was concentrated in development. From July 1 through December 15, 2026, V4 had fewer profitable months, a lower 1R hit rate and deeper drawdown at the same trade count. V4 is available for research under **Backtests → XAUUSD M15 Price Action Confluence → Combined → Combined entry version → V4**. No account settings or broker orders were changed.

## Full comparison

| Default research exits | V3 | V4 |
|---|---:|---:|
| Limit plans / fills | 497 / 460 | 486 / 446 |
| Reached 1R before the original stop | 230 (50.00%) | 240 (53.81%) |
| Favorable after one hour | 232/444 (52.25%) | 228/427 (53.40%) |
| Final targets / profitable trades | 95 (20.65%) | 110 (24.66%) |
| Net USD | +4,901.20 | +13,253.90 |
| Profit factor | 1.203 | 1.514 |
| Mean net per trade | $10.65 / 0.0187R | $29.72 / 0.1265R |
| Largest within-run equity drawdown | 22.38% / $3,361.10 | 14.78% / $3,063.70 |
| Profitable exit months | 10/19 | 12/19 |
| Median month | +$10.00 | +$398.20 |
| Worst month | −$1,318.40 | −$1,335.20 |
| Net excluding each version's two strongest months | −$1,585.50 | +$2,629.20 |

The frequency requirement was interpreted before testing as at least 414 fills, or 90% of V3. A 1R move equals the actual fill-to-stop distance. Research moves the stop to entry after 1R, so reaching 1R can still end in a small loss. V4 had 206 original stops, 130 exits after the stop moved and 110 final targets. The one-hour check marks the executable exit side against entry even if the position already closed. It excludes 16 V3 and 19 V4 trades without a quote in the final ten seconds.

![Paired monthly results](monthly.svg)

[Monthly data](monthly.csv) · [Period and side breakdown](groups.csv) · [Matched entries](matched.csv) · [All scenarios](summary.csv)

## Why the July check matters

| Period | V3 fills / net USD | V4 fills / net USD | V3 / V4 drawdown | V3 / V4 profitable months |
|---|---:|---:|---:|---:|
| Jun 2 – Dec 31, 2025 | 157 / +1,696.80 | 157 / +3,555.70 | 11.25% / 7.20% | 4 / 5 |
| Jan 2 – Dec 15, 2026 | 303 / +3,204.40 | 289 / +9,698.20 | 22.38% / 14.78% | 6 / 7 |
| Fresh start Jul 1 – Dec 15, 2026 | 130 / −865.60 | 130 / −1,951.40 | 18.25% / 28.05% | 3 / 2 |

The restart overlaps 2026 and is excluded from pooled totals. It reproduces the same fills, exits and dollar outcomes as the corresponding portion of each full replay. A new $10,000 starting balance exposes the size of V4's late decline. Its $3,063.70 peak-to-trough loss looks much smaller as a percentage after the large early gains. January and March 2026 alone contributed $10,624.70, about 80% of the full V4 net.

- **Development through June 2026.** V4 reached 1R on 175/316 trades (55.38%) versus 162/330 (49.09%). Profitable months rose from 7 to 10 of 13. V4 earned $15,205.30 against V3's $5,766.80.
- **July restart.** V4 reached 1R on 65/130 trades (50.00%) versus 68/130 (52.31%). One-hour direction improved from 61/125 to 64/124. Profit factor fell from 0.886 to 0.800. V4's median month was −$480.35 versus −$133.55 for V3.
- **Which trades changed?** Matching on signal bar, side and limit, both versions lost $350.80 on the 72 shared restart trades. V4's 58 unique trades lost $1,600.60 against $514.80 lost on V3's 58 unique trades. September alone went from +$45.60 to −$1,335.20. Differences include later opportunities displaced while a position was open.
- **Uncertainty.** Resampling 19 paired exit months with replacement 20,000 times gave 2.5th–97.5th percentile differences of −0.60 to +8.58 percentage points for 1R and −2.29 to +4.36 points for one-hour direction. Both include zero. This descriptive check preserves dependence within each month, ignores dependence between months and does not correct for strategy selection. [Resampling output](paired_month_intervals.json)

## What changed

[V3 snapshot](../confluence-v3/strategy.py) · [Selectable strategy](../../examples/xauusd-m15-strategy.py)

1. Require the recovery body to travel at least 0.35 ATR in the trend direction. A high close produced mainly by a wick can pass V3. V4 also requires a close beyond EMA21 and the tested level, at least 55% through the candle in the favorable direction.
2. Accept a level test on the recovery candle or immediately preceding M15 candle after the impulse peak. Each candle must intersect the qualifying price band separately. Gaps between price ranges cannot manufacture a test. The level is evaluated at the recovery close.
3. Use an eight-bar breakout range and a minimum 0.15 ATR gap between EMA21 and EMA55. V3 uses 12 bars and 0.25 ATR. These changes recover opportunities lost to the stronger body requirement. Both versions retain the 12-bar impulse origin and reversal checks.

The 0.10 ATR resting limit, stop buffer, risk bounds, 1R protection, capped 3R target, cost allowance, one attempt per impulse and 12-interval expiry are unchanged. Standalone Price Action ignores the version selector. Both versions use completed candles and can fill before a later reversal becomes visible.

Candidate exploration used June 2025 through June 2026. It included body strength, close location, one- and two-bar tests, breakout length, test band, EMA separation, volatility filters, entry offsets, stop buffer and target alternatives. Requiring a 0.30 ATR body alone cut development fills from 330 to 234. In two-bar prototypes, changing the EMA separation from 0.15 to 0.10 or 0.20 ATR gave 325 or 310 fills and 10 or 9 profitable months. Prototype thresholds were selected on these data. The final rules were fixed before the July–December V4 check. V3 results for that period were already known. These are retrospective simulations and the late check is only six months including a partial December.

## Execution checks

| Scenario | V3 trades / net USD | V4 trades / net USD | V3 / V4 deepest drawdown |
|---|---:|---:|---:|
| Historical spread, research exits | 460 / +4,901.20 | 446 / +13,253.90 | 22.38% / 14.78% |
| Add $3.50 per lot per side and five points of modeled slippage | 458 / +4,154.80 | 442 / +12,708.10 | 24.28% / 14.84% |
| Fixed cent-rounded SL and final TP, no move to entry | 426 / +4,429.50 | 412 / +8,664.80 | 29.00% / 25.55% |
| M15 bars rebuilt from Bid quotes | 458 / +5,018.70 | 445 / +13,076.20 | 22.53% / 14.78% |

The fixed-exit scenario approximates Demo order protection. V4's 2026 fixed-exit drawdown was **$4,828.00** versus $4,322.90 for V3 despite the lower percentage. Its largest fixed-exit loss was $1,319.50. Research and Demo exit behavior differ materially.

- MetaQuotes Demo XAUUSD, 165,674,001 ordered Bid/Ask quotes, 35,753 native M15 bars, 25 additional quote intervals. The replay checked archive fingerprints against V3. All native intervals had quotes. Buy limits use Ask and sells use Bid. Exits use the opposite side.
- Each year starts flat at $10,000 with 600 warmup bars, fixed 0.10 lots, contract size 100 and tick size 0.01. Net dollars are summed across independent runs. Drawdowns use tick equity within each run. There is no compounding across years. Monthly figures use exit timestamps on the stored clock.
- The base run uses historical spreads with no added commission, slippage or swap. It assumes immediate eligibility after bar close and full fills. It omits queueing, network delay, margin checks, broker restrictions and account caps.
- The simulation reproduced all four archived V3 scenarios and the new default matched the original V3 signals and trades. Independent scans verified first eligible touches, stop changes, exits and cash for all 906 primary trades. Rolling 602-bar evaluation reproduced 457/460 V3 and 444/446 V4 filled signals at the same limit. The two V4 differences occurred on June 24, 2025 and September 1, 2026. This check cannot count extra signals that rolling history might generate.

## Reproduction

Use the existing local V2 quote archives from the project root. These scripts read files without connecting to the terminal. Each year's results include source and history hashes, trade ledgers, fill checks and scenario metrics.

```powershell
foreach ($year in 2025, 2026) {
    $env:CF_REPLAY_YEAR = "$year"
    .venv/Scripts/python.exe backtests/confluence-v4/compare_v4.py
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
Remove-Item Env:CF_REPLAY_YEAR
.venv/Scripts/python.exe backtests/confluence-v4/analysis.py
.venv/Scripts/python.exe backtests/confluence-v4/chart.py
```

[2025 results](2025/results.json) · [2026 results](2026/results.json) · [V3 July ledger](2026/v3_july.csv) · [V4 July ledger](2026/v4_july.csv) · [Replay](compare_v4.py) · [Analysis](analysis.py)
