# Pine Script Preview

This local viewer reads the three Pine files in the parent directory. It runs independently of ChartFinance and uses the existing project Python environment for market data.

From the repository root in PowerShell:

```powershell
npm --prefix examples/pine-preview ci --registry https://registry.npmjs.org
npm --prefix examples/pine-preview run dev
```

Open [Pine Script Preview](http://127.0.0.1:18769/). Select **MetaTrader 5** to use the connected terminal or **Demo data** to use ChartFinance's synthetic feed. Enter the exact broker symbol, including any suffix. **Load chart** refreshes the closed-candle snapshot. Use **Script** to switch between the three overlays. **Apply settings** reruns the script. **Reset defaults** restores the Pine defaults. Settings are kept per script for the current page session.

The two Smart Zones scripts each have 45 inputs. The LuxAlgo script has four. SR Strategy also exposes the runtime's strategy properties. For color settings, use `#RRGGBB` or `#RRGGBBAA` with alpha. Higher timeframes use the same feed as the chart. The absolute session times use UTC in the preview.

The viewer uses [Vela and PineTS](https://github.com/LuxAlgo/Vela-pinets), which implements Pine independently of TradingView. Strategy orders execute in the local simulator. TradingView alerts and webhook delivery require a TradingView session. The original Pine files retain their existing licenses. The preview converts the LuxAlgo v4 syntax to v5 in memory and uses the Smart Zones indicator's final, volume-filtered definitions for its duplicate signal declarations.

Run the preview tests with `npm --prefix examples/pine-preview test`.
