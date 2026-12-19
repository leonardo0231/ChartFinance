# XAUUSD M15 Confluence V3

**V3 increased fills from 8 to 460. The share reaching 1R stayed at 50%.** With 0.10 lots and the research exit rule, V3 earned $4,901.20 across two independent periods. Profit was concentrated in a few months. The 2026 maximum equity drawdown was 22.38%, compared with 4.11% for V2. The sample supports a higher opportunity count. It gives little evidence of improved directional accuracy.

## Matched comparison

| Combined strategy | Plans | Fills | Reached 1R | Final target | Net USD | Profit factor | Largest period drawdown |
|---|---:|---:|---:|---:|---:|---:|---:|
| [V1 · original](../confluence-v2/baseline.py) | 0 | 0 | — | — | 0.00 | — | 0% |
| [V2 · fixed overlap](../confluence-v2/strategy.py) | 22 | 8 | 4 (50.0%) | 1 (12.5%) | −179.50 | 0.57 | 4.11% |
| [V3 · confirmed recovery](strategy.py) | 497 | 460 | 230 (50.0%) | 95 (20.7%) | +4,901.20 | 1.20 | 22.38% |

1R is the initial distance from actual fill to stop. An entry succeeds on the 1R measure when the executable exit side first reaches that distance in the intended direction before hitting the original stop. V3 had 230 original stops, 135 exits after moving the stop to entry, and 95 final targets. Quotes can cross a stop, so an exit after moving the stop to entry can lose money. Of 37 unfilled plans, 26 expired, seven were canceled, three were already marketable at submission and one crossed its protection level before a valid fill.

| Period, stored MT5 clock | V1 net | V2 trades / net | V3 trades / net | V3 profit factor | V3 drawdown |
|---|---:|---:|---:|---:|---:|
| Jun 2 – Dec 31, 2025 | $0 | 1 / −$0.70 | 157 / +$1,696.80 | 1.36 | 11.25% |
| Jan 2 – Dec 15, 2026 | $0 | 7 / −$178.80 | 303 / +$3,204.40 | 1.16 | 22.38% |

![Monthly net results at 0.10 lots](monthly.svg)

**Concentration matters.** March 2026 earned $4,667.10. Subtracting that month leaves **−$1,462.70** for the rest of 2026 and +$234.10 across both periods. Subtracting October 2025 as well leaves −$1,585.50. These are arithmetic sensitivities grouped by exit month. The worst individual primary loss was $563.30. Long and short results changed substantially between years.

## What V3 checks

1. **Find a recent impulse.** A high or low in the preceding eight candles must have broken the prior 12-bar range. Its span must be at least 1.5 ATR. The 21 and 55 EMAs must be aligned with at least 0.25 ATR separation. The close must be on the trend side of the 200 EMA.
2. **Wait for a test.** Look for an intersection between a 23.6%–78.6% retracement, the current candle's traded range and a band of ±0.25 ATR around a prior breakout, swing, EMA, Smart Zone center or recent LuxAlgo level. Preferred depth ranks valid levels. V2 instead placed the limit directly in a narrow band at the initial break.
3. **Reject potential reversals.** Discard stale moves, lost origins, opposing swing breaks after the extreme, retracements deeper than 78.6%, countertrend bodies over 1.25 ATR, or corrective closes more than 0.25 ATR through the slow EMA. A recovery candle must close in the trend direction, beyond the tested level and fast EMA, and in the favorable 40% of its range. All checks use completed bars. This is a decision rule, not a prediction that a reversal cannot occur.
4. **Place one resting limit.** The test qualifies the setup. The entry is separately priced 0.10 ATR back from the recovery close, rounded away from the market to a cent. It can be outside the earlier test band. The stop sits beyond the pullback extreme by 0.20 ATR or at least 0.50 ATR from entry. Skip risk above 4 ATR. Keep the opposing-structure cap, 3R maximum target and 1.5R minimum after the configured 0.30 price-unit allowance.
5. **Track invalidation.** Reject already reached limits at submission. Withdraw unfilled plans after the first retest, expiry, trend loss, an opposing break or a large countertrend candle. A leg seen while a position is open cannot trigger a late entry when that position closes. An intrabar fill can still occur before a reversal is visible at bar close. The default expiration is 12 M15 intervals, including gaps.

## Does confirmation help?

A control disabled the recovery candle, EMA separation and corrective-move checks. It retained the basic trend, impulse, opposite swing veto, price geometry, risk bounds and order management. This comparison evaluates the group of filters together. The paths can take different subsequent trades.

| Both periods | Fills | Reached 1R | Average net per trade | Mean net in R | Profit factor | Worst drawdown |
|---|---:|---:|---:|---:|---:|---:|
| Control | 1,144 | 567 (49.6%) | $0.61 | −0.0329 | 1.02 | 34.70% |
| V3 | 460 | 230 (50.0%) | $10.65 | +0.0187 | 1.20 | 22.38% |

The main difference was payout relative to risk. The small change in 1R frequency does not establish reliable reversal detection. One hour after entry, 232 of 444 observable V3 trades (52.3%) had a favorable executable price, compared with 4 of 8 for V2. This measure ignores whether the trade had exited. Sixteen V3 observations lacked a quote within the final ten seconds before the one-hour cutoff.

## Execution sensitivities

| Scenario | V1 net | V2 net | V3 fills | V3 net | V3 worst drawdown |
|---|---:|---:|---:|---:|---:|
| Default research, stop moves to entry at 1R | $0 | −$179.50 | 460 | +$4,901.20 | 22.38% |
| $3.50 per lot per side plus five points modeled slippage | $0 | −$192.50 | 458 | +$4,154.80 | 24.28% |
| Demo-style fixed stop and final target rounded to cents | $0 | +$8.40 | 426 | +$4,429.50 | 29.00% |
| Tick-derived candles after warmup | $0 | −$179.50 | 458 | +$5,018.70 | 22.53% |

**Costs and sizing.** A 0.10 lot position earns or loses $10 per price unit. Net P&L is signed fill-to-exit movement times $10, less modeled fees. The stop distance and hence dollar risk vary. The average of individual net results divided by each trade's initial dollar risk fell from +0.0187R to **−0.0131R** under added costs even though the fixed-lot dollar total remained positive. This is not a constant-risk portfolio simulation. Slippage in the simulator is capped by the limit on entry and applies to stop exits. Different fill prices can change outcomes and later opportunities.

## Test design and limits

- Both periods start flat with $10,000 and 600 closed warmup bars. The net column adds dollar results from the separate runs. Drawdown uses the larger of the two within-period peak-to-trough equity percentages. No compounding between runs.
- MetaQuotes Demo XAUUSD, contract size 100, tick size 0.01. The 35,753 reported native bars and 165,674,001 ordered quotes match the prior history fingerprints. All native bars had usable quotes. The engine processed additional quotes from 25 intervals without corresponding native candles. Rebuilt candles provide a separate sensitivity check.
- The main replay uses historical spread, no additional commission or slippage, zero swap, immediate eligibility after candle close, full fills and no queue or latency model. Buy limits use Ask and sell limits use Bid. Exits use the opposite quote. Broker permissions, margin, outages and account-level caps were not simulated. No orders were sent.
- The initial deep retest, midpoint and shallow recovery entries were explored on 2025, along with EMA strength and shorter lifetime alternatives. The selected thresholds were frozen before the 2026 V3 replay. Both years were already known from the V2 review. A subsequent state-tracking correction followed a comparison with Demo history and both periods were rerun. These are retrospective results, not untouched forward tests.
- Every primary entry and exit was matched independently to the first qualifying quote and the cash ledger was reconciled. The accelerated replay reproduced both prior versions' recorded plan counts, closed trades, net P&L and drawdown. A separate 602-bar replay reproduced 457 of 460 V3 entry signals at the same limit. Three differed on June 24, 2025, April 1 and July 29, 2026. Rolling history and continuous state are not exactly interchangeable. This check only tests filled signals, not additional signals possible under rolling evaluation.

## Files and reproduction

[Summary CSV](summary.csv) · [2025 metrics](2025/results.json) · [2026 metrics](2026/results.json) · [2025 V3 trades](2025/v3_base.csv) · [2026 V3 trades](2026/v3_base.csv) · [2025 checks](2025/v3_checks.csv) · [2026 checks](2026/v3_checks.csv)

Run the following from the repository root with the existing V2 quote archives. The scripts use local files and perform no broker operations. [Replay](replay.py) evaluates all scenarios. [Verification](verify.py) checks order timing and one-hour direction. [Exit audit](audit.py) independently locates exits and writes monthly results. [Summary](summarize.py) regenerates the chart and pooled metrics.

```powershell
foreach ($year in 2025, 2026) {
    $env:CF_REPLAY_YEAR = "$year"
    .venv/Scripts/python.exe backtests/confluence-v3/replay.py
    .venv/Scripts/python.exe backtests/confluence-v3/verify.py
    .venv/Scripts/python.exe backtests/confluence-v3/audit.py
}
.venv/Scripts/python.exe backtests/confluence-v3/summarize.py
Remove-Item Env:CF_REPLAY_YEAR
```
