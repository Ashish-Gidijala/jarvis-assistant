@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" fix_helper.py %*
echo.
pause
