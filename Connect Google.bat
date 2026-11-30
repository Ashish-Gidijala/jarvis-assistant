@echo off
title Connect Google
cd /d "%~dp0"
".venv\Scripts\python.exe" setup_google.py
pause
