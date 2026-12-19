# Copy and dot-source your own PowerShell configuration before starting ChartFinance.
# Fixture data works without MetaTrader or internet at runtime.
$env:CF_SOURCE = 'fixture'
# Uncomment to require a specific port instead of using the launcher's fallbacks.
# $env:CF_PORT = '8765'
$env:CF_HOME = Join-Path $env:LOCALAPPDATA 'ChartFinanceMT5'
$env:CF_DISABLE_BROKER_ORDERS = '1'
$env:CF_ALLOW_LIVE = '0'

# For MT5 data, set CF_SOURCE='mt5' and point to the terminal installed for this user.
# $env:CF_MT5_EXE = 'C:/Program Files/MetaTrader 5/terminal64.exe'

# To enable Market Brief, save the key once using scripts/save-gateway-key.ps1.
# CF_LLM_API_KEY in the launch environment overrides the saved project key.
# The local chat completions gateway must be running at http://localhost:20128/v1.

