@echo off
setlocal EnableExtensions
title Shiva Algo Trading - One Click Software
cd /d "%~dp0"

REM 1) Stop old instance (ignore errors)
python "%~dp0run_my_quant_software.py" stop >nul 2>nul

REM 2) Start backend mode minimized
if exist "%~dp0.venv\Scripts\python.exe" (
  start "ShivaAlgoBackend" /min "%~dp0.venv\Scripts\python.exe" "%~dp0run_my_quant_software.py" backend
) else (
  start "ShivaAlgoBackend" /min python "%~dp0run_my_quant_software.py" backend
)

REM 3) Wait briefly, then open browser automatically
timeout /t 3 >nul
start "" "http://localhost:8501"

echo.
echo Shiva Algo Trading started in background.
echo Browser opened automatically.
echo.
echo To stop software:
echo   STOP_MY_QUANT_SOFTWARE.cmd
echo.
pause
endlocal

