@echo off
setlocal EnableExtensions
title Open India screener
cd /d "%~dp0"

set "WORKER=%~dp0RUN_STREAMLIT_SERVER.bat"
set "URL=http://localhost:8501"

if not exist "%WORKER%" (
  echo ERROR: Missing RUN_STREAMLIT_SERVER.bat next to this file.
  pause
  exit /b 1
)

echo.
echo [1] Starting server in a NEW window...
echo     %WORKER%
start "Streamlit server" cmd /k "%WORKER%"

echo [2] Waiting 15 seconds for Streamlit to start...
timeout /t 15 /nobreak >nul

echo [3] Opening browser...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process '%URL%'" 2>nul
if errorlevel 1 (
  echo     PowerShell open failed; trying rundll32...
  rundll32 url.dll,FileProtocolHandler "%URL%" 2>nul
)
if errorlevel 1 (
  echo     Trying cmd start...
  start "" "%URL%"
)

echo.
echo If nothing opened: paste this into Chrome or Edge:
echo   %URL%
echo.
echo Keep the **Streamlit server** window open. Read it for errors if the page is blank.
pause
endlocal
