# Local verification

18 November 2026 · Windows 10 Pro · Intel Core i3‑9100F · Python 3.12.10 x64 · Node.js 24.20.0 · Microsoft Edge · 16 GiB installed RAM

| Check | Evidence |
|---|---|
| Locked setup | `scripts/setup.ps1` completed with the uv lock and a fresh npm dependency install. TypeScript checking and the Vite production build passed. The editor and its worker load on demand. |
| Python | 25 tests cover UTC history and pagination, market reconnect and corrections, ordered ticks, script diagnostics and resource limits, deterministic research, parameter sweeps, Paper and simulated native trading, local access controls and SQLite restore. |
| Windows runner | An isolated fixture instance started and reused its port through the launcher. A backup taken during service operation restored to a fresh directory and restarted in Research with execution disarmed. Shutdown released the port. The Vite development proxy also passed local session and history requests. |
| UI | Five Edge Playwright workflows passed. They exercised the local session, chart history and restored layout, Monaco diagnostics and one saved revision attached to two charts, Replay, Paper fills and emergency stop, shared-snapshot comparison with export and trade focus, and sweep recovery after reload. Inspected the workspace at 1440 × 900 and 390 × 844. |
| Four-chart fixture workload | Four H1 charts, 1 s shared polling per channel and two simultaneous 8,000-bar backtests on the same snapshot. Measured 32 history requests of 600 bars each while backtests were active. The final run recorded 152.4 ms p95 and 13.5 MiB browser JavaScript heap. All eight request batches started while jobs were active. Results describe this machine and synthetic workload. |

## MT5 Demo acceptance

`C:/Program Files/MetaTrader 5/terminal64.exe` was present with file and product version `5.0.0.6316`. The project environment installed MetaTrader5 Python binding `5.0.6231`. During verification with the supplied installation, ChartFinance connected to MetaQuotes Demo on terminal build 6316. The application ran in Research with broker orders disabled.

| Scenario | Observed state |
|---|---|
| Compare closed bars by UTC time and OHLC against the terminal | All 20 closed XAUUSD M15 bars matched a separate direct terminal read, including tick volume. Edge received 600 bars over WebSocket and previewed SMA without a browser error. |
| Market buy, sell and close with order, deal and position reconciliation | Paper and simulated native paths passed. Broker tickets, filling policy, fees, quote age and latency remain pending on the real Demo account. |
| Closed-bar strategy sends one order across repeated events and restart | Simulated native test passed. The broker signal-to-fill trace remains pending. |
| Account change, closed market, partial fill and ambiguous result | Covered by simulated native responses, including reconciliation of an older deal without resubmitting. |
| Worst-case MT5 IPC hang and recovery | Watchdog behavior passed with a simulated native stall. Actual terminal failure behavior remains pending. |

Chart execution beyond the simulated workflows is subject to the connected broker's data coverage and instrument rules. See [README.md](../README.md) for launch, read-only Demo preflight, order review, disarm and restore commands.

## Deployed signals and trade changes · 29 November 2026

| Check | Observed result |
|---|---|
| Deployed signal reaches native MT5 without a browser | MetaQuotes Demo build 6361 displayed BUY and SELL from an isolated, armed alert strategy. The test replayed two closed XAUUSD M15 candles read from the broker through the service's closed-bar listener. The indicator's 25 ms timer checks the terminal-local file for changes. A fresh market close and exact render latency remain unmeasured. |
| Indicator compile and cleanup | MetaEditor compiled `ChartFinanceLiveSignals.mq5` with zero errors and warnings. MT5 cleared both acceptance markers when the test rows were withdrawn. |
| Native broker request validation | Demo `order_check` accepted the pending-order amendment and cancellation requests constructed by ChartFinance. The existing order was used only for validation. |
| Broker execution | ChartFinance rejected the market preview because the quote was stale. MetaTrader rejected creation of the temporary Demo pending order with `10018 Market closed`. No acceptance order was created. Broker-confirmed open, SL/TP edit, pending amendment, cancellation, and close still require an open Demo session. |
| Automated checks | 93 Python tests and three targeted Edge tests passed. Coverage includes signal payload and restart recovery, stale trade review, stop removal, pending amendment and cancellation, ambiguous response reconciliation, and explicit confirmation in the browser. The web build passed. |
