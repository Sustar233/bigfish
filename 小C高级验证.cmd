@echo off
pwsh -NoProfile -File "%~dp0.private\smallc-web\verify.ps1"
if errorlevel 1 pause
