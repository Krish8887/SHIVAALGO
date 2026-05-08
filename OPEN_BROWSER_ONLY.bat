@echo off
REM Use this ONLY if Streamlit is already running — opens the app URL in your default browser.
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process 'http://localhost:8501'"
timeout /t 3 >nul
