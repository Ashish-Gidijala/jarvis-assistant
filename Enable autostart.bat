@echo off
rem Starts J.A.R.V.I.S. (dashboard, no console window) every time you log in to Windows.
cd /d "%~dp0"
powershell -NoProfile -Command ^
  "$s = (New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup') + '\JARVIS.lnk');" ^
  "$s.TargetPath = '%~dp0.venv\Scripts\pythonw.exe';" ^
  "$s.Arguments = '\"%~dp0main.py\"';" ^
  "$s.WorkingDirectory = '%~dp0';" ^
  "$s.Description = 'J.A.R.V.I.S. personal assistant';" ^
  "$s.Save()"
echo J.A.R.V.I.S. will now start automatically when you log in.
echo (Run "Disable autostart.bat" to undo.)
pause
