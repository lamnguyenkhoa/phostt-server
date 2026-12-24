@echo off
rem Starts the STT server in the background and restarts it whenever it stops.
rem The first run installs everything and downloads the models, in this window.
rem Safe to run twice: the second watchdog exits. Stop with stop-watchdog-phostt.bat.
rem Don't also run run-phostt-server.bat: both would use the same port.

rem The offline bundle has its own Python and models, so it has nothing to set up.
if not exist "%~dp0python\python.exe" (
    call "%~dp0run-phostt-server.bat" setup
    if errorlevel 1 exit /b 1
)

start "phostt STT watchdog" /min powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0watchdog-phostt.ps1"

echo.
echo The watchdog is starting the server in the background. You can close this window.
echo Progress: watchdog.log and server.log. To stop: stop-watchdog-phostt.bat.
timeout /t 5 >nul 2>nul
exit /b 0
