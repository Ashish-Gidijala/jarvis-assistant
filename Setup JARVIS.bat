@echo off
setlocal EnableDelayedExpansion
title J.A.R.V.I.S. setup
cd /d "%~dp0"
echo.
echo   J.A.R.V.I.S. one-click setup
echo   ----------------------------
echo   This installs everything JARVIS needs into this folder. It takes 15-45 minutes the first
echo   time, depending on your internet (2-4 GB of downloads). You can run it again at any time to repair or update.
echo.

rem ---- 1. Find Python 3.11 (the version JARVIS is tested on), install it if missing ----------
set "PY="
py -3.11 -c "import sys" >nul 2>&1 && set "PY=py -3.11"
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" set "PY="%LOCALAPPDATA%\Programs\Python\Python311\python.exe""
if not defined PY (
    echo   Python 3.11 was not found. Installing it with winget...
    winget install -e --id Python.Python.3.11 --scope user --silent --accept-package-agreements --accept-source-agreements
    if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" set "PY="%LOCALAPPDATA%\Programs\Python\Python311\python.exe""
)
if not defined PY (
    echo.
    echo   Could not install Python automatically.
    echo   Please install Python 3.11 from https://www.python.org/downloads/release/python-3119/
    echo   then run this file again.
    start "" "https://www.python.org/downloads/release/python-3119/"
    pause
    exit /b 1
)
echo   Using Python: %PY%

rem ---- 2. Private environment for JARVIS ------------------------------------------------------
if not exist ".venv\Scripts\python.exe" (
    echo   Creating the JARVIS environment...
    %PY% -m venv .venv || goto :failed
)
set "VPY=.venv\Scripts\python.exe"

rem ---- 3. Packages ------------------------------------------------------------------------------
echo.
echo   Installing packages (this is the slow part)...
"%VPY%" -m pip install --upgrade pip --quiet --disable-pip-version-check
"%VPY%" -m pip install -r requirements.txt --disable-pip-version-check || goto :failed

where nvidia-smi >nul 2>&1
if !errorlevel! == 0 (
    echo   NVIDIA graphics card found: installing GPU speech recognition libraries...
    "%VPY%" -m pip install -r requirements-gpu.txt --disable-pip-version-check || echo   GPU libraries failed - JARVIS will use the CPU instead.
) else (
    echo   No NVIDIA graphics card found: speech recognition will run on the CPU.
    findstr /b "JARVIS_WHISPER_MODEL=" .env >nul 2>&1 || (echo.& echo JARVIS_WHISPER_MODEL=base)>> .env
)

echo.
echo   Installing the browser JARVIS controls...
"%VPY%" -m playwright install chromium || echo   Browser install failed - browser control may not work. Run setup again later.

rem ---- 4. Your name, keys, models, shortcut ------------------------------------------------------
"%VPY%" setup_wizard.py
echo.
pause
exit /b 0

:failed
echo.
echo   Something went wrong (see the messages above). Check your internet connection and run this
echo   file again - finished steps are skipped. If it keeps failing, open an issue on GitHub with
echo   a screenshot of this window.
pause
exit /b 1
