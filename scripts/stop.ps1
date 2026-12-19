#Requires -Version 5.1
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'Run scripts/setup.ps1 first.' }
$prior = $env:PYTHONPATH
try {
    $env:PYTHONPATH = Join-Path $root 'backend'
    & $python -m chartfinance.cli stop
    if ($LASTEXITCODE -ne 0) { throw 'Could not send the local shutdown request.' }
} finally {
    $env:PYTHONPATH = $prior
}

