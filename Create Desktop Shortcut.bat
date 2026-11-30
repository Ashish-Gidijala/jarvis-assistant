@echo off
title Create J.A.R.V.I.S. shortcut
cd /d "%~dp0"
".venv\Scripts\python.exe" make_shortcut.py
echo.
echo Done! Look for J.A.R.V.I.S. on your Desktop and in the Start menu.
pause
