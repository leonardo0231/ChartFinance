#Requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateSet('fixture','mt5')][string]$Source,
    [string]$Terminal,
    [switch]$ReadOnly,
    [switch]$Dev,
    [switch]$NoBrowser,
    [switch]$Watch
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$python = Join-Path $root '.venv/Scripts/python.exe'
$liveConfig = Join-Path $root '.chartfinance-live.ps1'
$useSavedMt5Profile = -not ($Source -or $Terminal -or $ReadOnly -or $Dev) -and (Test-Path -LiteralPath $liveConfig -PathType Leaf)
if (-not (Test-Path -LiteralPath $python)) { throw 'Run scripts/setup.ps1 first.' }
if (-not $Dev -and -not (Test-Path -LiteralPath (Join-Path $root 'web/dist/index.html'))) {
    throw 'Build the frontend with scripts/setup.ps1.'
}
$prior = @{}
foreach ($name in 'CF_SOURCE','CF_PORT','CF_DEV','CF_MT5_EXE','CF_MT5_UTC_OFFSET_SECONDS','CF_DISABLE_BROKER_ORDERS','CF_ALLOW_LIVE','CF_LLM_API_KEY','PYTHONPATH') {
    $prior[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}
try {
    $env:PYTHONPATH = Join-Path $root 'backend'
    if ($useSavedMt5Profile) {
        . $liveConfig
        $Source = 'mt5'
        $Terminal = $env:CF_MT5_EXE
        $env:CF_ALLOW_LIVE = '1'
        Remove-Item -LiteralPath Env:CF_DISABLE_BROKER_ORDERS -ErrorAction SilentlyContinue
    }
    $keyFile = Join-Path $root '.chartfinance-gateway-key'
    if ([string]::IsNullOrWhiteSpace($env:CF_LLM_API_KEY) -and (Test-Path -LiteralPath $keyFile -PathType Leaf)) {
        try {
            $secure = ConvertTo-SecureString -String ([IO.File]::ReadAllText($keyFile))
            try {
                $env:CF_LLM_API_KEY = [System.Net.NetworkCredential]::new('', $secure).Password
            } finally {
                $secure.Dispose()
            }
        } catch {
            Write-Warning 'Could not decrypt the saved gateway key for this Windows account. Run scripts/save-gateway-key.ps1 again.'
        }
    }
    if ($Source) { $env:CF_SOURCE = $Source }
    if ($Terminal) {
        $targetTerminal = Get-Item -LiteralPath $Terminal
        $executable = if ($targetTerminal.PSIsContainer) { Join-Path $targetTerminal.FullName 'terminal64.exe' } else { $targetTerminal.FullName }
        if (-not (Test-Path -LiteralPath $executable -PathType Leaf)) { throw 'The MT5 installation must contain terminal64.exe.' }
        $env:CF_MT5_EXE = $executable
    }
    if ($ReadOnly) {
        $env:CF_DISABLE_BROKER_ORDERS = '1'
        $env:CF_ALLOW_LIVE = '0'
    }
    if ($Dev) {
        $env:CF_DEV = '1'
        $env:CF_PORT = '8766'
    } else { $env:CF_DEV = '0' }
    $ports = if ($env:CF_PORT) { ,([int]$env:CF_PORT) } else { 8765, 18766, 18767 }
    if ($ports[0] -lt 1024 -or $ports[0] -gt 65535) { throw 'Use a localhost port between 1024 and 65535.' }
    $env:CF_PORT = [string]$ports[0]
    $identity = & $python -m chartfinance.cli identity
    if ($LASTEXITCODE -ne 0) { throw 'Could not read the service configuration.' }

    function Read-LocalHealth([int]$LocalPort) {
        try { Invoke-RestMethod -Uri "http://127.0.0.1:$LocalPort/api/health" -TimeoutSec 2 -ErrorAction Stop }
        catch { $null }
    }

    function Test-LocalPort([int]$LocalPort) {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $LocalPort)
        try {
            $listener.ExclusiveAddressUse = $true
            $listener.Start()
            return $true
        } catch [System.Net.Sockets.SocketException] {
            return $false
        } finally {
            $listener.Stop()
        }
    }

    $port = $null
    $health = $null
    foreach ($candidate in $ports) {
        if (Test-LocalPort $candidate) {
            if ($null -eq $port) { $port = $candidate }
            continue
        }
        $candidateHealth = Read-LocalHealth $candidate
        if ($candidateHealth -and $candidateHealth.instance -eq $identity) {
            $port = $candidate
            $health = $candidateHealth
            break
        }
    }
    if ($null -eq $port) {
        throw "ChartFinance cannot bind to localhost on port(s) $($ports -join ', '). The ports are reserved by Windows or already in use."
    }
    $env:CF_PORT = [string]$port
    $address = "http://127.0.0.1:$port"
    $target = if ($Dev) { 'http://127.0.0.1:5173' } else { $address }

    $service = $null
    if (-not $health) {
        $service = Start-Process -FilePath $python -ArgumentList '-m','chartfinance.cli','serve' -WorkingDirectory $root -WindowStyle Hidden -PassThru
        $deadline = [DateTime]::UtcNow.AddSeconds(35)
        do {
            Start-Sleep -Milliseconds 300
            $health = Read-LocalHealth $port
            $service.Refresh()
            if ($service.HasExited -and -not $health) { break }
        } while (-not $health -and [DateTime]::UtcNow -lt $deadline)
        if (-not $health -or $health.instance -ne $identity) {
            if (-not $service.HasExited) { Stop-Process -Id $service.Id }
            $dataDirectory = if ($env:CF_HOME) { $env:CF_HOME } else { Join-Path $env:LOCALAPPDATA 'ChartFinanceMT5' }
            $log = Join-Path $dataDirectory 'logs/chartfinance.log'
            throw "ChartFinance did not start on port $port. Service log: $log"
        }
    }
    if ($useSavedMt5Profile) {
        $mt5Ready = $false
        try {
            $ticket = & $python -m chartfinance.cli ticket
            if ($LASTEXITCODE -ne 0) { throw 'Could not issue a local session ticket.' }
            $headers = @{ Origin = $address }
            $session = Invoke-RestMethod -Uri "$address/api/v1/session" -Method Post -Headers $headers `
                -ContentType 'application/json' -Body (@{ ticket = $ticket } | ConvertTo-Json -Compress) `
                -SessionVariable mt5Session -TimeoutSec 5
            $deadline = [DateTime]::UtcNow.AddSeconds(15)
            do {
                $status = Invoke-RestMethod -Uri "$address/api/v1/status" -WebSession $mt5Session -TimeoutSec 5
                if ($status.connected) { break }
                Start-Sleep -Milliseconds 500
            } while ([DateTime]::UtcNow -lt $deadline)
            if (-not $status.connected) { throw 'Connect to an account in MetaTrader 5 and run the launcher again.' }
            if ($status.account_type -eq 'Live' -and $status.trading.mode -ne 'Live') {
                $account = Read-Host "Enter the full MT5 Live login ($($status.account))"
                $confirmation = Read-Host 'Type ENABLE LIVE to activate Live trading'
                if ($confirmation -cne 'ENABLE LIVE') { throw 'Live trading was not confirmed.' }
                $headers['X-CSRF-Token'] = $session.csrf
                $body = @{ mode = 'Live'; account = $account; confirmation = $confirmation } | ConvertTo-Json -Compress
                $trading = Invoke-RestMethod -Uri "$address/api/v1/trade/mode" -Method Post -Headers $headers `
                    -WebSession $mt5Session -ContentType 'application/json' -Body $body -TimeoutSec 30
                if ($trading.mode -ne 'Live') { throw 'ChartFinance did not enter Live mode.' }
            }
            $mt5Ready = $true
        } finally {
            if (-not $mt5Ready -and $service -and -not $service.HasExited) {
                & $python -m chartfinance.cli stop
                if ($LASTEXITCODE -ne 0) { Write-Warning 'Could not stop the service after MT5 startup failed.' }
            }
        }
    }
    if ($NoBrowser) { Write-Output $address }
    else {
        if ($health.market_brief_configured -eq $true) {
            Write-Host 'Market Brief gateway key: loaded by the server.'
        } elseif ($health.market_brief_configured -eq $false) {
            Write-Warning 'Market Brief gateway key: missing in the running server. Save the key with scripts/save-gateway-key.ps1, then restart ChartFinance.'
        } elseif ($env:CF_LLM_API_KEY) {
            Write-Warning 'The running server does not report gateway key status. Restart it to load the current configuration.'
        }
        $ticket = & $python -m chartfinance.cli ticket
        if ($LASTEXITCODE -ne 0) { throw 'Could not issue a local session ticket.' }
        Start-Process "$target/#ticket=$ticket"
    }
    if ($Watch) { & "$PSScriptRoot/logs.ps1" }
} finally {
    foreach ($name in $prior.Keys) {
        if ($null -eq $prior[$name]) { Remove-Item -LiteralPath ('Env:' + $name) -ErrorAction SilentlyContinue }
        else { [Environment]::SetEnvironmentVariable($name, $prior[$name], 'Process') }
    }
}
