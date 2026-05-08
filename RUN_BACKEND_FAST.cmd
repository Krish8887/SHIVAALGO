@echo off
setlocal EnableExtensions
title Shiva Algo Trading - Backend Fast Mode
cd /d "%~dp0"

echo Starting Shiva Algo Trading in backend fast mode...
echo (headless + no auto-browser + runOnSave disabled)
echo.

if exist "%~dp0.venv\Scripts\python.exe" (
  start "ShivaAlgoBackend" /min "%~dp0.venv\Scripts\python.exe" "%~dp0run_my_quant_software.py" backend
  goto :done
)
start "ShivaAlgoBackend" /min python "%~dp0run_my_quant_software.py" backend

:done
timeout /t 2 >nul
python "%~dp0run_my_quant_software.py" status
echo.
echo Open app: http://localhost:8501
pause
endlocal

