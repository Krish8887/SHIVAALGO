@echo off
REM Stop Streamlit (or whatever is LISTENING on the app port — default from .streamlit/config.toml)
title Streamlit — stop
cd /d "%~dp0"
where py >nul 2>nul && (py -3 "%~dp0run_streamlit.py" stop %* & goto :end)
python "%~dp0run_streamlit.py" stop %*
:end
echo.
pause
