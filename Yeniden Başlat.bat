@echo off
rem Local-Notebook servislerini (backend, arayuz, SearXNG) yeniden baslatir.
title Local-Notebook - yeniden baslatma
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" restart
echo.
pause
