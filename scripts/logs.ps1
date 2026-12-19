#Requires -Version 5.1
param([switch]$Once)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'Run scripts/setup.ps1 first.' }
$prior = $env:PYTHONPATH
try {
    $env:PYTHONPATH = Join-Path $root 'backend'
    $logArgs = @()
    if ($Once) { $logArgs += '--once' }
    & $python -m chartfinance.cli logs @logArgs
    if ($LASTEXITCODE -ne 0) { throw 'Could not open the service log.' }
} finally {
    $env:PYTHONPATH = $prior
}
