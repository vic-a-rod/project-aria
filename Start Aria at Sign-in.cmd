@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\enable-aria-startup.ps1"
if errorlevel 1 pause
