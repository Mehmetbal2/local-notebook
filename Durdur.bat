@echo off
rem Local-Notebook servislerinin hepsini durdurur.
title Local-Notebook - durdurma
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" down
echo.
pause
