@echo off
setlocal EnableExtensions
title Shiva Algo Trading - Restart Backend Fast
cd /d "%~dp0"

python "%~dp0run_my_quant_software.py" stop
timeout /t 1 >nul
call "%~dp0RUN_BACKEND_FAST.cmd"
endlocal

