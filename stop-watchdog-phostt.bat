@echo off
rem Stops the watchdog and the STT server it runs.

powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "%~dp0stop-watchdog-phostt.ps1"
set "EXIT_CODE=%errorlevel%"
timeout /t 5 >nul 2>nul
exit /b %EXIT_CODE%
