@echo off
setlocal EnableExtensions
REM Thin wrapper — real logic is in run_streamlit.py
title Streamlit — external launcher
cd /d "%~dp0"

if exist "%~dp0.venv\Scripts\python.exe" (
  "%~dp0.venv\Scripts\python.exe" "%~dp0run_streamlit.py" %*
  goto :end
)
if exist "%LocalAppData%\Programs\Python\Python313\python.exe" (
  "%LocalAppData%\Programs\Python\Python313\python.exe" "%~dp0run_streamlit.py" %*
  goto :end
)
if exist "%LocalAppData%\Programs\Python\Python312\python.exe" (
  "%LocalAppData%\Programs\Python\Python312\python.exe" "%~dp0run_streamlit.py" %*
  goto :end
)
if exist "%LocalAppData%\Programs\Python\Python311\python.exe" (
  "%LocalAppData%\Programs\Python\Python311\python.exe" "%~dp0run_streamlit.py" %*
  goto :end
)

where python >nul 2>nul && goto :use_python
where py >nul 2>nul && goto :use_py
echo ERROR: Could not locate a working Python executable.
pause
exit /b 1

:use_python
python "%~dp0run_streamlit.py" %*
goto :end

:use_py
py -3 "%~dp0run_streamlit.py" %*
goto :end

:end
echo.
echo Exit code: %ERRORLEVEL%
pause
endlocal
