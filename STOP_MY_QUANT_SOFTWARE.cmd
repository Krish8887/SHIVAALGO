@echo off
title My Quant Studio - stop
cd /d "%~dp0"
where py >nul 2>nul && (py -3 "%~dp0run_my_quant_software.py" stop %* & goto :end)
python "%~dp0run_my_quant_software.py" stop %*
:end
echo.
pause

