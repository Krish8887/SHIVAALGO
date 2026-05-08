@echo off
setlocal EnableExtensions
REM Dhan option-chain historical logger starter.
REM Edit SYMBOL / SEGMENT / EXPIRY / INTERVAL for your underlying.
REM Optional override at runtime:
REM   RUN_AUTO_CHAIN_LOGGER.bat NIFTY IDX_I auto-nearest 20

cd /d "%~dp0"

set "SYMBOL=%~1"
if "%SYMBOL%"=="" set "SYMBOL=NIFTY"
set "SEGMENT=%~2"
if "%SEGMENT%"=="" set "SEGMENT=IDX_I"
set "EXPIRY=%~3"
if "%EXPIRY%"=="" set "EXPIRY=auto-nearest"
set "INTERVAL=%~4"
if "%INTERVAL%"=="" set "INTERVAL=20"

echo Starting auto_chain_logger.py ...
echo symbol=%SYMBOL% segment=%SEGMENT% expiry=%EXPIRY% interval=%INTERVAL%s
echo.

where py >nul 2>nul
if not errorlevel 1 (
  py -3 "%~dp0auto_chain_logger.py" --symbol %SYMBOL% --segment %SEGMENT% --expiry %EXPIRY% --interval %INTERVAL%
  goto :done
)

where python >nul 2>nul
if errorlevel 1 (
  echo ERROR: Python not found. Install Python 3.11+ or create .venv.
  goto :done
)

python "%~dp0auto_chain_logger.py" --symbol %SYMBOL% --segment %SEGMENT% --expiry %EXPIRY% --interval %INTERVAL%

:done
echo.
echo Logger exited with code %ERRORLEVEL%
pause
endlocal
