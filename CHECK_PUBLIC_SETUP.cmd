@echo off
setlocal EnableExtensions
title Shiva Algo Trading - Public Setup Check
cd /d "%~dp0"

echo Checking cloudflared installation...
where cloudflared >nul 2>nul
if %ERRORLEVEL%==0 (
  echo.
  echo OK: cloudflared found.
  cloudflared --version
  echo.
  echo You can now run: RUN_PUBLIC_INTERNET.cmd
  goto :end
)
if exist "%~dp0tools\cloudflared.exe" (
  echo.
  echo OK: portable cloudflared found at tools\cloudflared.exe
  "%~dp0tools\cloudflared.exe" --version
  echo.
  echo You can now run: RUN_PUBLIC_INTERNET.cmd
  goto :end
)

echo.
echo cloudflared is NOT installed or not in PATH.
echo.
echo Download and install from:
echo https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/
echo.
echo After install, close and reopen terminal, then run:
echo CHECK_PUBLIC_SETUP.cmd
echo RUN_PUBLIC_INTERNET.cmd

:end
echo.
pause
endlocal

