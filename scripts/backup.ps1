#Requires -Version 5.1
param([Parameter(Mandatory=$true)][string]$Path, [switch]$Restore)
$ErrorActionPreference = 'Stop'
$destination = [IO.Path]::GetFullPath($ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path))
$root = Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH = Join-Path $root 'backend'
$command = if ($Restore) { 'restore' } else { 'backup' }
& (Join-Path $root '.venv/Scripts/python.exe') -m chartfinance.cli $command $destination
if ($LASTEXITCODE -ne 0) { throw "ChartFinance $command failed." }

