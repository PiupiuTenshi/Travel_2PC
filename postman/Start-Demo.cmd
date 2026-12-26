@echo off
cd /d "%~dp0..\student3_client_chaos"
if not exist ".venv\Scripts\python.exe" (
  echo Run scripts\Setup-Integrated.ps1 first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -u "..\postman\demo.py"
pause
