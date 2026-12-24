@echo off
setlocal
rem Double-click to install dependencies (first run) and start the server.
rem "run-phostt-server.bat setup" installs and downloads the models, then exits without
rem starting the server; start-watchdog-phostt.bat uses it.
cd /d "%~dp0"
title phostt STT server - %CD%

where uv >nul 2>nul
if errorlevel 1 (
    if exist "%USERPROFILE%\.local\bin\uv.exe" (
        set "PATH=%USERPROFILE%\.local\bin;%PATH%"
    ) else (
        echo Installing uv...
        powershell -NoProfile -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
        set "PATH=%USERPROFILE%\.local\bin;%PATH%"
    )
)

echo Installing dependencies...
uv sync --frozen
if errorlevel 1 goto :error

rem Settings (PORT, NUM_THREADS, ...) come from .env if present; see .env.example.
rem Variables already set in the environment take precedence over .env.
set "ENV_ARGS="
if exist ".env" set "ENV_ARGS=--env-file .env"

if /i "%~1"=="setup" goto :setup

echo Starting server...
uv run --frozen %ENV_ARGS% src/main.py
rem Native crashes (e.g. in onnxruntime) exit with negative codes, which
rem "if errorlevel 1" misses, so compare the exact value.
set "EXIT_CODE=%errorlevel%"
echo.
echo Server stopped (exit code %EXIT_CODE%).
pause
exit /b %EXIT_CODE%

:setup
echo Checking models (the first download is about 75 MB and can take a few minutes)...
uv run --frozen %ENV_ARGS% src/download_model.py
rem 3: only the optional punctuation model is missing; the server runs without it.
if %errorlevel% equ 3 exit /b 0
if %errorlevel% neq 0 goto :error
exit /b 0

:error
echo.
echo Something went wrong. See the messages above.
pause
exit /b 1
