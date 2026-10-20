@echo off
setlocal
cd /d "%~dp0"
title osu!Taiko Replay Analyzer

:: -- osu!Taiko Replay Analyzer launcher ---------------------------------------
:: Double-click to start, or drag a .osr replay onto this file.
:: The first launch creates a private Python environment in .venv and installs
:: pygame-ce into it (needs internet once). Later launches start straight away.
:: Any arguments are passed on to main.py, e.g.  run.bat --profile
:: -----------------------------------------------------------------------------

set "VENV=.venv"
set "PY=%VENV%\Scripts\python.exe"

if exist "%PY%" (
    "%PY%" -c "import pygame" >nul 2>&1 && goto run
    echo The previous setup did not finish. Setting up again...
    rmdir /s /q "%VENV%"
)

echo First-time setup. This takes a minute and only happens once.
echo.

:: Find Python 3.11 or newer: the "py" launcher first, then "python"
set "BASE="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "BASE=py -3"
if not defined BASE python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && set "BASE=python"
if not defined BASE (
    echo ERROR: Python 3.11 or newer was not found.
    echo.
    echo  1. Go to https://www.python.org/downloads/ and click the yellow Download button.
    echo  2. Run the installer. If it shows a box "Add python.exe to PATH", tick it.
    echo  3. Close this window and double-click run.bat again.
    echo.
    pause
    exit /b 1
)

echo Creating the Python environment...
%BASE% -m venv "%VENV%"
if errorlevel 1 (
    echo ERROR: could not create the Python environment in "%CD%\%VENV%".
    echo Try moving this folder somewhere simple, like C:\taiko-replay-analyzer
    pause
    exit /b 1
)

echo Installing pygame-ce...
"%PY%" -m pip install --disable-pip-version-check --quiet -r requirements.txt
if errorlevel 1 (
    echo ERROR: installing pygame-ce failed. Check your internet connection and try again.
    rmdir /s /q "%VENV%"
    pause
    exit /b 1
)
echo Setup complete.
echo.

:run
"%PY%" main.py %*
if errorlevel 1 (
    echo.
    echo The analyzer stopped with an error. The message above says why.
    pause
)
