@echo off
setlocal EnableExtensions
title Build My Quant Studio EXE
cd /d "%~dp0"
python -m pip install pyinstaller
python "%~dp0build_my_quant_exe.py"
echo.
echo If successful, EXE path: dist\MyQuantStudio.exe
pause
endlocal

