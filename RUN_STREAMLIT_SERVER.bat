@echo off
setlocal EnableExtensions
REM Streamlit server — keep this window open while you use the app.
title Streamlit — India screener
cd /d "%~dp0"

set "APP=%~dp0app.py"
if not exist "%APP%" (
  echo ERROR: app.py not found:
  echo   %APP%
  pause
  exit /b 1
)

echo Working dir: %CD%
echo App file:    %APP%
echo.

set "PYEXE="

REM 1) Project venv
if exist "%~dp0.venv\Scripts\python.exe" set "PYEXE=%~dp0.venv\Scripts\python.exe"

REM 2) Windows "py" launcher (often works when Explorer PATH has no python)
if not defined PYEXE (
  for /f "delims=" %%I in ('py -3 -c "import sys; print(sys.executable)" 2^>nul') do (
    set "PYEXE=%%I"
    goto :py_done
  )
)

REM 3) Typical python.org installs under LocalAppData
if not defined PYEXE if exist "%LocalAppData%\Programs\Python\Python313\python.exe" set "PYEXE=%LocalAppData%\Programs\Python\Python313\python.exe"
if not defined PYEXE if exist "%LocalAppData%\Programs\Python\Python312\python.exe" set "PYEXE=%LocalAppData%\Programs\Python\Python312\python.exe"
if not defined PYEXE if exist "%LocalAppData%\Programs\Python\Python311\python.exe" set "PYEXE=%LocalAppData%\Programs\Python\Python311\python.exe"
if not defined PYEXE if exist "%LocalAppData%\Programs\Python\Python310\python.exe" set "PYEXE=%LocalAppData%\Programs\Python\Python310\python.exe"

REM 4) Whatever "python" is on PATH (may be Windows Store stub on some PCs)
if not defined PYEXE (
  where python >nul 2>nul && set "PYEXE=python"
)

:py_done
if not defined PYEXE (
  echo ERROR: Could not find Python.
  echo.
  echo Fix one of these:
  echo   - Install Python 3.11+ from python.org and tick "Add python.exe to PATH"
  echo   - Or in this folder run:  py -3 -m venv .venv
  echo   - Then:  .venv\Scripts\pip install -r requirements.txt
  pause
  exit /b 1
)

echo Using Python:
echo   "%PYEXE%"
"%PYEXE%" --version
echo.

echo Starting Streamlit (browser may open automatically)...
echo.
"%PYEXE%" -m streamlit run "%APP%"

echo.
echo Streamlit exited. Code: %ERRORLEVEL%
pause
endlocal
