@echo off
setlocal
rem Offline bundle: starts the server with the bundled Python. Nothing is downloaded.
cd /d "%~dp0"
title phostt STT server - %CD%

set "PY=%~dp0python\python.exe"
if not exist "%PY%" (
    echo Bundled Python not found: %PY%
    pause
    exit /b 1
)

rem Settings (PORT, NUM_THREADS, ...) come from .env if present; see .env.example.
rem Variables already set in the environment take precedence over .env.
echo Starting server...
if exist ".env" (
    "%PY%" -m dotenv -f .env run --no-override -- "%PY%" src\main.py %*
) else (
    "%PY%" src\main.py %*
)
rem Native crashes (e.g. in onnxruntime) exit with negative codes, which
rem "if errorlevel 1" misses, so compare the exact value.
set "EXIT_CODE=%errorlevel%"
echo.
echo Server stopped (exit code %EXIT_CODE%).
pause
exit /b %EXIT_CODE%
