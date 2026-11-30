@echo off
powershell -NoProfile -Command "Remove-Item ([Environment]::GetFolderPath('Startup') + '\JARVIS.lnk') -ErrorAction SilentlyContinue"
echo J.A.R.V.I.S. will no longer start automatically.
pause
