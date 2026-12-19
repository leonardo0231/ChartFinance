#Requires -Version 5.1
param([switch]$Prompt)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$keyFile = Join-Path $root '.chartfinance-gateway-key'
$existing = $env:CF_LLM_API_KEY
$secure = if ($Prompt -or [string]::IsNullOrWhiteSpace($existing)) {
    Read-Host 'Local gateway API key' -AsSecureString
} else {
    ConvertTo-SecureString $existing.Trim() -AsPlainText -Force
}
if ($secure.Length -eq 0) { throw 'Enter a gateway API key to save it.' }

$temporary = "$keyFile.$([guid]::NewGuid().ToString('N')).tmp"
try {
    [IO.File]::WriteAllText($temporary, (ConvertFrom-SecureString -SecureString $secure))
    if ([IO.File]::Exists($keyFile)) {
        [IO.File]::Replace($temporary, $keyFile, [NullString]::Value)
    } else {
        [IO.File]::Move($temporary, $keyFile)
    }
} finally {
    $secure.Dispose()
    [IO.File]::Delete($temporary)
}
Write-Host 'Gateway key saved for this project and Windows account. Restart a running ChartFinance service once to load it.'
