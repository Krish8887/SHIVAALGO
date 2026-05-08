@echo off
setlocal EnableExtensions
title Quant paper automation loop
cd /d "%~dp0"

if exist "%~dp0.venv\Scripts\python.exe" (
  "%~dp0.venv\Scripts\python.exe" -m quant_platform.paper_executor
  goto :end
)
if exist "%LocalAppData%\Programs\Python\Python311\python.exe" (
  "%LocalAppData%\Programs\Python\Python311\python.exe" -m quant_platform.paper_executor
  goto :end
)
python -m quant_platform.paper_executor

:end
echo.
echo Exit code: %ERRORLEVEL%
pause
endlocal

