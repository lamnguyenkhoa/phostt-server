@echo off
rem Starts the STT server in the background and restarts it whenever it stops.
rem Safe to run twice: the second watchdog exits. Stop with stop-watchdog-phostt.bat.
rem Don't also run run-phostt-server.bat: both would use the same port.

start "phostt STT watchdog" /min powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0watchdog-phostt.ps1"

exit /b 0
