#Requires -Version 5.1
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw 'Install uv and ensure it is on PATH.' }
if (-not (Get-Command node.exe -ErrorAction SilentlyContinue)) { throw 'Install Node.js 24 x64 and ensure it is on PATH.' }
uv sync --locked --python 3.12
if ($LASTEXITCODE -ne 0) { throw 'Python dependency installation failed.' }
npm.cmd --prefix web ci --no-audit --no-fund
if ($LASTEXITCODE -ne 0) { throw 'Frontend dependency installation failed.' }
npm.cmd --prefix web run build
if ($LASTEXITCODE -ne 0) { throw 'Frontend compilation failed.' }

