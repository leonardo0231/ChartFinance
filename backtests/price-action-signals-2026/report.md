# Price Action Signals backtest

The standalone Price Action Signals strategy gained **$4,965.80 (+49.66%)** in the native MT5 Strategy Tester through December 1, 2026. A separate replay of MT5 broker quotes through **December 2, 2026 at 22:20:54 Tehran time** gained **$4,674.10 (+46.74%)**.

| Metric | MT5 Strategy Tester through Dec 1 | MT5 tick replay through Dec 2 |
|---|---:|---:|
| Initial balance | $10,000.00 | $10,000.00 |
| Ending equity | $14,965.80 | $14,674.10 |
| Net profit | $4,965.80 | $4,674.10 |
| Return | 49.66% | 46.74% |
| Closed trades | 666 | 662 |
| Winning trades | 142 (21.32%) | 121 (18.28%) |
| Profit factor | 1.12 | 1.11 |
| Maximum relative equity drawdown | 33.00% | 32.73% |
| Ticks processed | 138,708,923 | 139,004,715 |

## Settings and coverage

- **Instrument and strategy.** MetaQuotes-Demo XAUUSD, M15, 0.10 lots per trade, with the project’s “Price Action Signals alone” variant and confluence disabled. Both runs used 600 warmup candles, a 3-bar pivot, 70.5% retracement, a 0.2 ATR stop buffer, a 0.5–4.0 ATR risk window, a 12-bar setup expiry, a 3R target, and a stop move to entry at 1R.
- **Native MT5 run.** The date range began January 1, with the first market tick on January 2. MT5 reported 99% history quality. The model was “Every tick based on real ticks,” with 1:100 leverage, zero simulated execution delay, and broker symbol and account settings. The last tick was December 1 at 22:59:59 broker time. MT5 excluded the current broker date. [MT5 Strategy Testing documentation](https://www.metatrader5.com/en/terminal/help/algotrading/testing)
- **Intraday replay.** ChartFinance replayed the original Python strategy from January 1 through December 2 at 20:50:54.036 broker time. It used the recorded Bid/Ask spread and zero added commission, swap, and slippage. All 21,108 completed M15 candles had executable quotes. It finished with no open position.
- **Execution differences.** The native EA uses MT5 orders and rounds prices to the broker tick size. MT5 declined 8,257 requests while the market was closed, including 8,183 position-modification attempts, and declined two stop changes after gapped fills. It also returned “No changes” for 99 order amendments. ChartFinance uses its own fill and exit rules, so the change between columns includes execution differences and the extra December 2 data.

## Replay by month

| Month | Closed trades | Realized P&L |
|---|---:|---:|
| January | 62 | +$1,649.20 |
| February | 54 | +$2,221.20 |
| March | 58 | −$444.20 |
| April | 59 | −$401.60 |
| May | 63 | +$96.90 |
| June | 66 | −$93.10 |
| July | 58 | +$707.20 |
| August | 54 | −$200.10 |
| September | 46 | −$152.40 |
| October | 86 | −$1,474.70 |
| November | 51 | +$2,677.80 |
| December through cutoff | 5 | +$87.90 |

## Verification

The EA compiled with zero errors and zero warnings. The 21,044 native trace candles after warmup matched the original Python strategy’s order and cancellation decisions, including the entry, stop, and target levels, when both received the same portfolio state. The replay also matched the existing simulator tick for tick over a 261-candle sample with 11 closed trades.
