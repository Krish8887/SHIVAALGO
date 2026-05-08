@echo off
setlocal EnableExtensions
title Shiva Algo Trading - Public Internet Link
cd /d "%~dp0"

echo Starting public internet mode...
echo This will create a temporary public URL using Cloudflare tunnel.
echo.
where cloudflared >nul 2>nul
if %ERRORLEVEL%==0 goto :run_it
if exist "%~dp0tools\cloudflared.exe" goto :run_it
if not %ERRORLEVEL%==0 (
  echo cloudflared not found. Run CHECK_PUBLIC_SETUP.cmd first.
  echo.
  pause
  exit /b 1
)

:run_it

if exist "%~dp0.venv\Scripts\python.exe" (
  "%~dp0.venv\Scripts\python.exe" "%~dp0run_public_internet.py"
  goto :end
)
python "%~dp0run_public_internet.py"

:end
echo.
pause
endlocal

