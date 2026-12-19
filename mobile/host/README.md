# Windows host and Android pairing

ChartFinance for Android connects to the existing Windows ChartFinance service through this gateway. The Windows service owns the workspace, Python scripts, backtests, MT5 connection, authorization, execution, and ledger. Start a single ChartFinance service for the account you want to use. MT5 passwords stay in the Windows terminal.

## Run with synthetic prices

Run the commands from the repository root. Build the Android workspace bundle as described in the Android app README before starting the gateway.

In the first PowerShell window, start a separate fixture service.

```powershell
$env:PYTHONPATH = 'backend'
$env:CF_HOME = Join-Path $env:LOCALAPPDATA 'ChartFinanceMT5-MobileFixture'
$env:CF_PORT = '18768'
$env:CF_SOURCE = 'fixture'
$env:CF_ALLOW_LIVE = '0'
$env:CF_DISABLE_BROKER_ORDERS = '1'
Remove-Item Env:CF_LLM_API_KEY -ErrorAction SilentlyContinue
.\.venv\Scripts\python.exe -m chartfinance.cli serve
```

In a second PowerShell window, start the gateway.

```powershell
.\.venv\Scripts\python.exe .\mobile\host\gateway.py --backend-port 18768
```

Check the Windows endpoint and forward the same TCP port to a USB-debugging Android device or emulator with Android Debug Bridge.

```powershell
Invoke-RestMethod 'http://127.0.0.1:8767/mobile/health'
adb reverse tcp:8767 tcp:8767
```

Issue a fresh ticket in a third PowerShell window. Set `CF_HOME` to the same value used by the service.

```powershell
$env:PYTHONPATH = 'backend'
$env:CF_HOME = Join-Path $env:LOCALAPPDATA 'ChartFinanceMT5-MobileFixture'
.\.venv\Scripts\python.exe -m chartfinance.cli ticket
```

In the Android app, enter `http://127.0.0.1:8767` and paste the ticket into the pairing form within 90 seconds. Each ticket can be exchanged once. Issue a separate ticket for Android if the desktop browser already consumed its launch ticket. Pair again after the session expires or the Windows service restarts.

Select **Paper** to try a simulated order on fixture data. Stop either console with **Ctrl+C** when finished. Remove the USB port mapping with `adb reverse --remove tcp:8767` if you no longer need it.

## Connect over a private network

Provide a hostname that resolves on Android, a TLS certificate chain trusted by Android’s system certificate store for that hostname, and the certificate’s private key. Bind the gateway to the host’s private network address and allow inbound traffic to the gateway port from the device’s network.

```powershell
.\.venv\Scripts\python.exe .\mobile\host\gateway.py --backend-port 18768 `
  --bind 192.168.1.50 --port 8767 --origin 'https://charts.example.com:8767' `
  --cert 'C:\TLS\fullchain.pem' --key 'C:\TLS\privkey.pem'
```

Enter the exact HTTPS origin in Android. The public origin and certificate must match. Issue tickets only to people and devices authorized to use the host workspace and the account it controls. These sessions can access the workspace’s trading and Python scripting features. Keep the existing ChartFinance service bound to Windows loopback.

## Link an MT5 account and run automation

1. Sign in to the intended account in MetaTrader 5 on Windows. Start ChartFinance with the MT5 source using the procedure in the [desktop README](../../README.md#connect-an-mt5-demo-terminal). Use the port printed by the launcher as the gateway’s `--backend-port`. Start the gateway and pair Android with a ticket issued for that service’s `CF_HOME`.
2. Confirm the reported account in the workspace. For Demo execution, allow the terminal’s external Python trading API, use a service started with broker orders enabled, and enter the account login when selecting **Demo**. The host verifies the active terminal and the account.
3. For the bundled XAUUSD M15 flow, save a chart with **Price Action Signals** or **Smart Zones** and their entry signals enabled. In **Signals**, open **MT5 Demo chart execution**. Review the attached chart and configured limits, enter the Demo account login, and confirm **ARM DEMO**. New qualifying entries can submit orders while the Windows service and terminal are running, including while Android is closed.
4. Use **Disarm** or **Emergency stop** to stop future submissions and review the order ledger for any result still pending. Armed chart execution expires after two hours or on a host restart. Check the current authorization before closing the app.

For a saved strategy revision that permits execution, open the strategy deployments section under **Signals**. Select the revision, symbol, timeframe, and **Execute** policy. Set the deployment’s risk limits and authorization duration. On a Live terminal, the Windows service must allow Live execution and the active login must be confirmed with **ENABLE LIVE** before arming the deployment with the active login and **ARM LIVE**. The bundled XAUUSD chart-signal workflow uses **ARM DEMO** with a Demo account.

## Verify the gateway

```powershell
.\.venv\Scripts\python.exe -m pytest mobile/host/test_gateway.py -q
```

The tests start a temporary fixture service and cover pairing, cookie isolation, origin checks, the protected WebSocket, the excluded LLM API, and an idempotent Paper order. They use simulated prices and credentials created for the test.
