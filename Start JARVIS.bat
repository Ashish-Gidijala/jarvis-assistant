@echo off
title J.A.R.V.I.S.
cd /d "%~dp0"
".venv\Scripts\python.exe" main.py %*
pause
