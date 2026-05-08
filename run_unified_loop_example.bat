@echo off
REM Example: re-run headless screener every 5 minutes (300 seconds).
REM Edit paths to match your machine. Stop with Ctrl+C.

cd /d "%~dp0"

:loop
python run_unified_headless.py --out unified_last.csv --max 50 --delay 0.12
if errorlevel 1 echo Run failed.
timeout /t 300 /nobreak >nul
goto loop
