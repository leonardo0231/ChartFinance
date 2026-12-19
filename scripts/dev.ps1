#Requires -Version 5.1
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
if (-not (Test-Path -LiteralPath 'web/node_modules')) { throw 'Run scripts/setup.ps1 first.' }
$prior = @{}
foreach ($name in 'CF_HOME','CF_SOURCE','CF_PORT','CF_DEV','CF_DISABLE_BROKER_ORDERS','CF_ALLOW_LIVE','PYTHONPATH') {
    $prior[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}
$node = $null
$started = $false
try {
    $env:CF_HOME = Join-Path $env:LOCALAPPDATA 'ChartFinanceMT5/dev'
    $env:CF_SOURCE = 'fixture'
    $env:CF_DISABLE_BROKER_ORDERS = '1'
    $env:CF_ALLOW_LIVE = '0'
    try { $existing = Invoke-RestMethod 'http://127.0.0.1:8766/api/health' -TimeoutSec 1 -ErrorAction Stop } catch { $existing = $null }
    & "$PSScriptRoot/start.ps1" -Dev -NoBrowser
    $started = -not $existing
    $node = Start-Process -FilePath (Get-Command node.exe).Source -ArgumentList 'node_modules/vite/bin/vite.js','--host','127.0.0.1' -WorkingDirectory (Join-Path (Get-Location) 'web') -WindowStyle Hidden -PassThru
    $deadline = [DateTime]::UtcNow.AddSeconds(20)
    do {
        Start-Sleep -Milliseconds 250
        try { $ready = (Invoke-WebRequest 'http://127.0.0.1:5173' -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200 }
        catch { $ready = $false }
        $node.Refresh()
        if ($node.HasExited) { throw 'Vite exited before startup.' }
    } while (-not $ready -and [DateTime]::UtcNow -lt $deadline)
    if (-not $ready) { throw 'Vite did not respond on the local development port.' }
    & "$PSScriptRoot/start.ps1" -Dev
    Write-Host 'Development UI is running at http://127.0.0.1:5173. Press Ctrl+C to stop it.'
    Wait-Process -Id $node.Id
} finally {
    if ($node -and -not $node.HasExited) { Stop-Process -Id $node.Id }
    if ($started) { & "$PSScriptRoot/stop.ps1" }
    foreach ($name in $prior.Keys) {
        if ($null -eq $prior[$name]) { Remove-Item -LiteralPath ('Env:' + $name) -ErrorAction SilentlyContinue }
        else { [Environment]::SetEnvironmentVariable($name, $prior[$name], 'Process') }
    }
}

