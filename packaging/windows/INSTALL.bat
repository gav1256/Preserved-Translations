@echo off
rem Daflingo setup: double-click once after unzipping. Runs install.ps1 beside it.
chcp 65001 >nul
title Daflingo setup
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
echo.
pause
