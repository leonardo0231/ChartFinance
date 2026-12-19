# XAUUSD M15 entry review

**The combined strategy produced no limit signals in the available sample.** The five filled Demo orders associated with its deployment came from an independent chart indicator. Three filled outside that indicator’s entry zone. The first correction should be to separate execution sources so that a Confluence-only session cannot trade a standalone signal.

## 1. Why the recorded entries differ from the chart

The saved deployment has `combined=true`. In Demo, [arming](../../backend/chartfinance/trading/__init__.py#L965) also looks up indicators on a saved chart. [Closed-bar processing](../../backend/chartfinance/trading/__init__.py#L1126) records those signals independently before running the limit strategy. Only [the demo-limit source](../../backend/chartfinance/trading/__init__.py#L686) sets the broker limit price. The README describes both routes. Their coexistence is intentional, but the combined flag does not restrict chart orders.

[Price Action Signals](../../examples/pa-signals.py#L197) simulates a retracement during a bar. At close, [the chart adapter](../../backend/chartfinance/trading/chart_signals.py#L58) checks for a simulated fill, then passes the direction, stop and target onward without the simulated entry price. [Order preparation](../../backend/chartfinance/trading/broker.py#L244) therefore uses a market order. An intrabar touch and the next executable quote can be far apart. The broker's quote movement check cannot measure the distance from a discarded price. [Chart execution](../../backend/chartfinance/trading/__init__.py#L605) also omits the reviewed quote.

All five stored signals for the combined deployment came from Price Action Signals. All five filled requests used market action codes and lacked a limit. The table uses stored 2026 candle opening times, without converting the broker clock. Quote is the ask for a buy or bid for a sell in the recorded order attempt. Replay uses the matching indicator source, defaults and 600 closed bars. All five stops and targets matched the recorded levels to the cent.

| Bar | Side | Simulated entry | Quote | Demo fill | Inside displayed zone |
|---|---|---:|---:|---:|---|
| Nov 30 08:00 | Sell | 3668.47 | 3668.21 | 3668.25 | Yes |
| Dec 2 15:00 | Buy | 3632.07 | 3635.97 | 3636.25 | No |
| Dec 7 16:30 | Sell | 3764.20 | 3769.96 | 3770.25 | No |
| Dec 7 17:30 | Buy | 3762.00 | 3763.49 | 3763.10 | Yes |
| Dec 7 20:15 | Sell | 3758.92 | 3761.06 | 3761.10 | No |

On Dec 2, the quote had already moved 3.90 above the simulated entry before the fill. Another 0.28 separated quote and fill. With a stop of 3626.76 and target of 3648.03, gross reward divided by stop distance fell from about 3.00 to 1.24. On Dec 7 at 16:30, the higher sell price was favorable in isolation but left only 1.30 to the stop, versus 7.35 in the simulation. The differences run in both directions. These five observations establish a pricing mismatch, not a performance estimate.

### A resolved signal can still reach execution

On Dec 8 at 03:15, replay produced both `short` and `sl_short`. The candle reached 3790.46 against a simulated stop of 3785.91 and closed at 3773.33. The [indicator](../../examples/pa-signals.py#L239) clears the position but retains `entered`, so it [publishes the hidden signal](../../examples/pa-signals.py#L282). The actual chart adapter returned a sell with SL 3785.91 and TP 3751.49 even though the position was closed. No order for this example appears in the ledger. Reject resolved entries before order creation and test both directions.

## 2. Why the combined strategy stayed silent

The [saved annual report](../price-action-signals-2026/report.md) used the standalone variant. The local database contained 14 completed combined runs with source identical to the bundled strategy. Together their reporting windows covered 264 candles and 1,204,731 ticks. They returned zero signals and zero trades.

For a broader test, I replayed 13,017 closed MT5 bars from May 14 06:30 through Dec 8 10:30, with 600 warmup bars and an empty portfolio. The remaining 12,417 bars produced the following counts.

| Stage | Distinct setups |
|---|---:|
| Structure break | 861 |
| Continuation in the prior direction | 450 |
| Same-direction LuxAlgo confirmation within eight bars at the break | 4 |
| Calculated limit inside a same-direction Smart Zone during setup lifetime | 0 |
| Eligible limit plans | 0 |

[Confirmation](../../examples/xauusd-m15-strategy.py#L93) is captured when structure breaks. A later LuxAlgo break cannot confirm that existing setup. The [volume oscillator](../../examples/xauusd-m15-strategy.py#L122) must exceed 20%. The [entry formula](../../examples/xauusd-m15-strategy.py#L167) retraces 70.5% of the evolving price leg. The [location test](../../examples/xauusd-m15-strategy.py#L181) requires that exact price to lie inside a matching zone. A nearby zone does not influence where the strategy puts the limit.

| Bar | Side | Initial limit | Smallest gap to matching zone edge over setup lifetime | Demo-style evaluations |
|---|---|---:|---:|---:|
| Jul 2 15:30 | Buy | 4081.97 | 21.52 | 12 |
| Jul 29 16:45 | Sell | 4017.03 | 27.36 | 12 |
| Aug 28 17:00 | Sell | 4605.22 | 6.48 | 7 |
| Aug 28 18:45 | Sell | 4565.44 | 46.26 | 9 |

All 40 candidate-bar checks also produced zero signals using the 602-bar Demo evaluation window. This cross-check covers the four candidates found in the continuous replay. The longer replay measures plan eligibility only. Tick coverage is too sparse to infer fills or profitability over that period.

**Isolated controls.** Ignoring only the volume condition increased confirmed continuations from 4 to 128, with zero zone matches. Ignoring only the location requirement yielded three distinct setups with 30 messages including revisions and withdrawals. These controls ran in memory. They identify which conditions interact, without establishing that relaxing either improves trading results.

## 3. Fix and verification order

1. **Separate order sources.** Give Demo an explicit Confluence-only mode and show the source and order type per row. Test a saved chart containing both indicators when the combined strategy is silent. Expect no order in that mode.
2. **Protect the entry price.** For limit execution, place the validated pending plan before a touch. Never convert an expired or already resolved simulated fill into a new market entry. For separately enabled market execution, retain the reference price and zone, validate the current quote and resulting stop and target distances, and log a reason when skipping.
3. **Match portfolio handling.** [Demo limit evaluation](../../backend/chartfinance/trading/__init__.py#L1174) supplies prior fill time but omits open positions. [Research](../../backend/chartfinance/research/simulator.py#L36) supplies them, and [the strategy](../../examples/xauusd-m15-strategy.py#L164) uses them to suppress plans. Pass reconciled XAUUSD positions into the current decision and test that existing positions prevent a new limit. Broker exposure checks remain separate. No duplicate Confluence fill was observed.
4. **Evaluate entry rules independently.** Log the break, confirmation age, leg origin, candidate limit, nearest matching zone, first rejection and later revisions. Compare the fixed retracement with a separately versioned rule that requires overlap between a predefined retracement interval and a valid zone. Keep the existing baseline. Use ordered Bid/Ask data on untouched dates and report distinct setups, fills, expired orders, adverse movement after entry and net outcomes after costs. The current data cannot select a superior entry rule.

## Reproduce

From the repository root, run `.venv\Scripts\python.exe backtests\entry-review\review.py`. The [diagnostic](review.py) reads the local workspace in SQLite read-only mode and executes the bundled examples in memory. It requires a single cached MT5 XAUUSD M15 series. Counts may change when the cache or saved results change. It does not connect to MT5 or submit orders.

The existing Python suite passed 97 tests with one dependency deprecation warning. The [strategy tests](../../tests/test_xauusd_m15_strategy.py) seed a matching zone and a breakout. The [Demo limit test](../../tests/test_trading.py#L498) supplies synthetic plans. These tests verify mechanics without establishing how often historical bars qualify. No strategy, saved deployment, trading configuration or broker state was changed.
