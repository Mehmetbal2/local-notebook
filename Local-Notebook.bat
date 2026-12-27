@echo off
title Local-Notebook
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Local-Notebook.ps1"
if errorlevel 1 pause
