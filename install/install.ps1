# Install Rose for your user on Windows. Run from PowerShell:
#   powershell -ExecutionPolicy Bypass -File install\install.ps1
# It never asks for or touches your Gemini key: run `rose key` yourself afterwards.
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $PSScriptRoot
$venv = Join-Path $env:LOCALAPPDATA "Rose\venv"
$py = Get-Command py -ErrorAction SilentlyContinue
if ($py) { & py -3 -m venv $venv } else { & python -m venv $venv }
& "$venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
& "$venv\Scripts\python.exe" -m pip install --quiet $here
Write-Host "Rose is installed: $venv\Scripts\rose.exe"
Write-Host "Next: rose key, then rose check, then rose mic-test, then rose"
