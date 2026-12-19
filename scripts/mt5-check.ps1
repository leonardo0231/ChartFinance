#Requires -Version 5.1
param([Parameter(Mandatory=$true)][string]$Terminal, [Parameter(Mandatory=$true)][string]$Symbol)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH = Join-Path $root 'backend'
& (Join-Path $root '.venv/Scripts/python.exe') -m chartfinance.mt5_check (Resolve-Path -LiteralPath $Terminal).Path $Symbol
if ($LASTEXITCODE -ne 0) { throw 'Demo connection check did not pass.' }

