# ChartFinance MT5

ChartFinance is a Windows desktop browser workspace for market charts, Python indicators, deterministic Replay and backtests, and MetaTrader 5 execution. The Python service, browser bundle, script workers and SQLite database run on the same computer. Fixture mode works without MT5 or a network connection after dependency setup. MT5 mode uses the installed terminal and its broker connection.

## Project files

See the [roadmap](docs/roadmap.md), [market brief model guide](docs/market-brief-model-guide.md), [verification notes](docs/verification.md), and [issue notes](docs/problems.md).

Local archives go under `artifacts/archives/`. For local fine-tuning and tokenization, see the [dataset guide](models/Qwen3-0.6B/fine_tuning/DATASET.md). The model weights can be downloaded from [Qwen/Qwen3-0.6B](https://huggingface.co/Qwen/Qwen3-0.6B) into `models/Qwen3-0.6B/`.

## Start locally

Install Windows x64 Python 3.12, Node.js 24 and uv. Run setup once from the project root in PowerShell, then use the second command to start ChartFinance. Each command applies `RemoteSigned` to the PowerShell process it starts.

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\setup.ps1
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\start.ps1
```

The launcher opens a local browser tab with a short-lived session ticket. It uses port 8765 by default and tries 18766 and 18767 if the default port is reserved or in use. Set `CF_PORT` to require a specific port. Run the launcher again with the same source settings after session expiry. Without a local Live configuration, start defaults to **Research** with a synthetic feed and execution disarmed. Use `.\scripts\stop.ps1` to shut the service down for the current data directory. To work on source, run `.\scripts\dev.ps1`. It opens the Vite frontend on port 5173 and a separate fixture workspace on port 8766.

`%LOCALAPPDATA%\ChartFinanceMT5` is the default data and log directory. Set `CF_HOME` to use another local directory. [config.example.ps1](scripts/config.example.ps1) contains conservative example settings. The backend stores no broker password. The terminal supplies the active account.

## Chart, code and research workflow

1. Select an instrument and timeframe on the chart. Use **Layout** for 1, 2 or 4 charts and link the time range, crosshair or symbol as needed. Scroll left for earlier pages. Use the drawing rail to add price levels or trendlines. The chart settings menu lets you edit, lock or remove drawings, use a log scale or compare indexed symbol returns. Workspace changes are saved locally.
2. Open **Indicators** on the chart to search and add a saved indicator. Open the separate **Editor** page to edit and validate scripts, run drafts, view previews on the chart, and save revisions with custom settings.
3. Open **Replay** to freeze recent closed bars and play, step, reset, or scrub them on a dedicated chart. The replay uses the originating chart's indicators and lets you add indicators for the session. Indicators and markers follow the playhead.
4. Open **Backtests**, choose a saved strategy revision and freeze or select a dataset. Run different parameters against the same snapshot and assumptions to compare equity and drawdown. Use **Parameter sweep** to run a bounded two-axis grid and open any result from the return heatmap. The trade table can open an entry on its source chart. Download CSV trades or JSON configuration and metrics. Set a split date for independent in-sample and out-of-sample runs. Tick mode applies strict Bid/Ask coverage checks.

**Smart Zones**, **SR Strategy**, and **Price Action Signals** show an entry label while its signal is active. When the signal resolves, the chart removes the entry label and keeps the outcome on the exit candle. Smart Zones and SR Strategy clear the signal's stop and target guides and use the stop if a candle touches both levels.

The examples under [examples](examples) include SMA, EMA, RSI, MACD and an EMA crossover strategy. The Python SDK exposes causal bar history, parameters, portfolio state, plots, markers and proposed signals. Execute source you wrote or reviewed. The worker uses a limited queue, timeouts, bounded output and a Windows process resource limit. Python runs with the local user's filesystem and network permissions.

Open **Markov Trend Channel** in the Editor on an M5 EUR/USD or XAU/USD chart to preview or attach the bundled indicator. It includes an M15 probability pane, structural channel and simulated trade levels. The [indicator reference](examples/markov-trend-channel.md) specifies the research rules, settings and JSON export.

Add **Markov Support & Resistance** from **Indicators** on any chart timeframe. The shaded zones show estimated bounce and break probabilities with historical touch counts. Open **Zone probabilities** for the full breakdown and sample sizes. [Zone rules and settings](examples/markov-zones.md)

The OHLC simulator models market entries at the next eligible open and resolves simultaneous stop and target touches conservatively. The report includes the price basis and cost assumptions. Tick execution uses ordered bid and ask quotes, and rejects intervals with inadequate executable coverage. Synthetic fixture ticks exercise the ordering and model paths. A research job accepts up to 20,000 bars including warmup and 100,000 ticks. The backtest timeout is 20 seconds.

For **XAUUSD M15 Price Action Confluence**, start a two-hour alert session under **Signals**. In **Backtests**, compare **Combined** and **Price Action Signals alone** on identical ordered Bid/Ask quotes. Combined V3 waits for a trend-aligned impulse, a test of a level inside a 23.6%–78.6% retracement band and a closed candle showing recovery. It rejects deep, fast or structurally broken pullbacks. The preferred depth ranks tested levels. The actual limit sits 0.10 ATR back from the recovery close by default. Each impulse gets one attempt. The first retest, trend loss, invalidation or expiry ends a pending setup. The default lifetime is 12 M15 intervals from submission, including gaps. Research moves the stop to entry at 1R by default. See the [three-version tick comparison](backtests/confluence-v3/report.md) for results, drawdown and limitations.

To compare V4, select the latest bundled revision in **Backtests**, keep **Strategy variant** on **Combined** and set **Combined entry version** to **V4**. V4 requires a stronger recovery body and lets the retest occur on the preceding candle. V3 remains the default because the V4 improvement reversed in the July 2026 restart. See the [V3 and V4 comparison](backtests/confluence-v4/report.md) for the monthly results and reproduction steps.

## Generate a market brief

Use **Model** to choose a route from the local gateway's catalog. **Auto** tries the two routes in the model guide. A manual selection uses that model alone, with any provider error shown in the dialog.

Open **Filter models** to narrow the catalog by provider, utility, recent availability, and published token limits. Availability and rate-limit results reflect this ChartFinance service's gateway attempts in the last 15 minutes. The gateway does not publish per-account quotas.

Open **Analysis** from the main navigation and select **Capture analysis** to freeze up to 120 completed candles. The chart marks the snapshot close and the prior range boundaries. Select an annotation below the chart to read its note on the chart. The written analysis uses the same candle cutoff. If the model cannot respond, the page still shows the chart and a chart-derived brief.

Open **Market brief** on a chart and select **Generate brief**. The report is available in English and Persian. **Market state** compares the chart's recent price action with the next supported higher timeframe, when available. **Evidence** summarizes the chart observations that best explain the state. **What to watch** gives the exact completed-bar confirmation conditions and relevant data gaps. A later closed candle or a correction to the reference candle can make the displayed brief stale. Select **Refresh brief** to analyze the updated chart.

ChartFinance calculates the snapshot from completed candles and includes eligible evidence from attached bundled Markov indicators. The report shows its cutoff in UTC and identifies synthetic fixture data when applicable. **Market brief** is available in the chart workspace. Replay continues to use its separate frozen dataset.

Start the chat completions gateway at `http://localhost:20128/v1`. Save its key once from the project directory:

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\save-gateway-key.ps1
```

The command uses `CF_LLM_API_KEY` from your current shell if set. Otherwise, it prompts for the key with hidden input. Add `-Prompt` to enter a replacement key interactively. The key is encrypted for your Windows account in the Git-ignored `.chartfinance-gateway-key` project file. The launcher loads it automatically. An explicit `CF_LLM_API_KEY` in the launch environment takes precedence. If ChartFinance is running, stop and restart it once after saving or changing the key.

Generating a brief sends the compact market snapshot through the gateway to an external model. See the [Market Brief Model Guide](docs/market-brief-model-guide.md) for the configured model routes.

## Monitor the backend

Open a live terminal view of the running ChartFinance service from the project directory:

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\logs.ps1
```

Use `-Once` to display recent entries and exit, or add `-Watch` to the normal `start.ps1` command to open the browser and watch the backend in the same terminal. Ctrl+C closes the log view while ChartFinance continues running.

The terminal shows UTC timestamps, severity, feed connection changes, API status and duration, and Market Brief snapshot preparation and model attempts. Match the request ID in a Market Brief error to its terminal entries. The launcher reports whether the running service loaded a gateway key. A successful model response confirms that the gateway accepted it. Log files rotate under `CF_HOME/logs`.

## Connect an MT5 Demo terminal

Open the Windows terminal in the current user session and log in to your expected Demo account. Find the exact instrument in Market Watch. Run the read-only check first and compare its 20 closed UTC M1 bars with your terminal's export:

```powershell
.\scripts\mt5-check.ps1 -Terminal 'C:/Program Files/MetaTrader 5/terminal64.exe' -Symbol 'EURUSD'
```

Select the broker data source after closing any existing service on that data directory and port:

```powershell
.\scripts\stop.ps1
.\scripts\start.ps1 -Source mt5 -Terminal 'C:/Program Files/MetaTrader 5' -ReadOnly
```

Select the current execution mode in the header to switch between **Research**, **Paper**, **Demo**, and **Live** while the service is running. The dialog shows which modes are available for the current feed and account. Use **Orders → New order** or the chart sidebar's **Order ticket** to preview a market order. Paper simulates buys, sells, and position closes. For a Demo submission, start the service without `-ReadOnly`, allow the terminal's external Python trading API, make sure `CF_DISABLE_BROKER_ORDERS` is unset, and confirm the full expected login when switching to Demo. Orders record the quote, result, and available broker identifiers. Market charts show open position levels, pending broker orders, and recent fills for the displayed symbol.

For MT5 installations that report server time in their timestamps, set `CF_MT5_UTC_OFFSET_SECONDS` before startup to the server's current offset from UTC. For example, use `7200` for UTC+02:00. ChartFinance uses the offset to identify closed candles, check quote freshness and reconcile broker history.

Selecting **Demo** automatically runs XAUUSD M15 Confluence limits only. Saved chart attachments cannot trigger automatic market orders in this session. The separate chart execution API requires explicit authorization and exclusive control of the symbol. The revised strategy uses broker-timed pending orders with a fixed SL and final TP. A broker without timed expiration support will reject the plan. Signals shows order type, source, last evaluated candle, broker result and blocked entries. A pending order can remain at the broker until execution, cancellation or expiry even if the service stops. Demo pauses on disconnection and resumes after reconciliation with the same account. A restart starts in Research mode. The bundled upgrade keeps the prior revision available for backtests and preserves edited drafts.

Use **Disarm** or **Emergency stop** to return to Research and cancel queued sends. Orders already sent can still complete. Review the Orders panel for open positions and unresolved broker outcomes. The Live gate additionally requires the startup setting `CF_ALLOW_LIVE=1`, an active Live account and explicit account confirmation. See [verification](docs/verification.md) for the broker checks still to be performed.

An optional `.chartfinance-live.ps1` in the project root configures `CF_MT5_EXE` and, if needed, `CF_MT5_UTC_OFFSET_SECONDS` for the default MT5 launch. Run `.\scripts\start.ps1` after signing in to your preferred account in MT5. On a Demo account, the launcher opens the workspace and you can select **Demo** from the header. On a Live account, the saved profile enables Live eligibility and the launcher prompts for the full login and `ENABLE LIVE` before switching modes. Strategy deployments have their own authorization.

In **Orders**, use **Edit SL/TP** on a Demo or Live position to set or clear its stop loss and take profit. Use **Edit** or **Cancel order** under **Pending MT5 orders** to amend an existing order or request its cancellation. Review the exact ticket and proposed values before confirming. ChartFinance checks the selected trade again before sending the request and requires a fresh review if the trade changed meanwhile. Accepted changes appear as **Applied** in the order history.

## Show deployed strategy signals in MT5

1. In MT5, open **File → Open Data Folder**. Copy [ChartFinanceLiveSignals.mq5](mt5/ChartFinanceLiveSignals.mq5) to `MQL5/Indicators` and compile it in MetaEditor with **F7**.
2. Refresh **Navigator → Indicators**, then attach **ChartFinanceLiveSignals** to the same broker symbol and timeframe as the deployment. Each chart can also run the web analysis mirror.
3. Start ChartFinance with the MT5 source and arm the strategy. The indicator reads deployed signals for the connected account as the service records them and checks for updates every 25 ms. It displays up to the most recent 500 signals across the account's deployments, filtered to the chart. Hover over a marker for the reason and any proposed prices, stops, targets, or volume.

The deployed signal indicator works with the browser closed. Display and alert policies still control signal-only deployments, and broker execution still requires the appropriate mode and authorization.

## Mirror a live web chart to MT5

1. In MT5, open **File → Open Data Folder**. Copy [ChartFinanceMirror.mq5](mt5/ChartFinanceMirror.mq5) into `MQL5/Experts` and [ChartFinanceMirrorPane.mq5](mt5/ChartFinanceMirrorPane.mq5) into `MQL5/Indicators`. Open and compile each file in MetaEditor with **F7**.
2. In ChartFinance, open a market chart and click **Mirror to MT5** (the monitor icon on the chart toolbar). In MT5, add the displayed server address to **Tools → Options → Expert Advisors → Allow WebRequest for listed URL**.
3. Open the exact same broker symbol and timeframe in MT5. Attach **ChartFinanceMirror** from **Navigator → Expert Advisors**. Set `ServerPort` to the number in the web chart's server address and paste the web chart's pairing code into `PairingCode`.
4. Keep the ChartFinance browser tab open. Click **Mirror to MT5** again to clear the mirrored objects and panes. Re-enabling generates a new pairing code.

To reconnect an already attached advisor, turn mirroring on in the web chart, paste the advisor's existing pairing code into the web chart's **Pairing code** field, and press Enter.

The mirror displays the web chart's analysis plots, indicator panes, signals, and drawings using native MT5 graphics. It refreshes as new bar revisions arrive, including during an open candle. Scripts that explicitly skip provisional bars, such as Markov Trend Channel, still publish their calculated values at bar close. For matching candles and price scales, run ChartFinance with the connected MT5 terminal as the data source.

The bridge only reads the paired chart feed and draws on the attached chart. Algo Trading can stay off.

## Backup and restore

Create a backup while the service is running. The SQLite backup API copies a consistent database snapshot.

```powershell
.\scripts\backup.ps1 -Path 'D:/Backups/chartfinance.sqlite3'
```

For a restore, choose a fresh local data directory and start it in fixture or Research mode to inspect the data. The restore command rejects existing databases. Reconcile broker history before using the restored ledger for execution.

```powershell
$env:CF_HOME = 'D:/ChartFinanceRestored'
.\scripts\backup.ps1 -Path 'D:/Backups/chartfinance.sqlite3' -Restore
.\scripts\start.ps1 -Source fixture
```

## Verify

Run `.\scripts\check.ps1 -Browser` to execute the Python suite, build the local frontend and run the fixture workflows in installed Microsoft Edge. The browser suite uses an isolated data directory, port 18765 and fixture prices.

TradingView Lightweight Charts™. Copyright © 2025 TradingView, Inc. [TradingView](https://www.tradingview.com/)
