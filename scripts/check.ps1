#Requires -Version 5.1
param([switch]$Browser)
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
$python = '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw 'Run scripts/setup.ps1 first.' }
& $python -m pytest -q
if ($LASTEXITCODE -ne 0) { throw 'Python tests failed.' }
npm.cmd --prefix web run build
if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed.' }
if ($Browser) {
    npm.cmd --prefix web test
    if ($LASTEXITCODE -ne 0) { throw 'Browser tests failed.' }
}

