# Run from this folder:  powershell -ExecutionPolicy Bypass -File .\STREAMLIT_OPEN.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$worker = Join-Path $PSScriptRoot "RUN_STREAMLIT_SERVER.bat"
if (-not (Test-Path -LiteralPath $worker)) { throw "Missing RUN_STREAMLIT_SERVER.bat" }

Write-Host "Starting Streamlit in a new window..."
Start-Process -FilePath $worker -WorkingDirectory $PSScriptRoot -WindowStyle Normal

Start-Sleep -Seconds 12
Write-Host "Opening http://localhost:8501 ..."
Start-Process "http://localhost:8501"

Write-Host "Done. Keep the Streamlit server window open."
