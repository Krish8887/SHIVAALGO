@echo off
setlocal EnableExtensions
title Shiva Algo Trading - Public Mobile Mode
cd /d "%~dp0"

if exist "%~dp0.venv\Scripts\python.exe" (
  "%~dp0.venv\Scripts\python.exe" -m streamlit run app.py --server.address 0.0.0.0 --server.port 8501
  goto :end
)
python -m streamlit run app.py --server.address 0.0.0.0 --server.port 8501

:end
echo.
echo Open from mobile (same Wi-Fi): http://YOUR_PC_IP:8501
pause
endlocal

