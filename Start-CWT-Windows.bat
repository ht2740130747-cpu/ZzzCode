@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  echo Python 3 was not found. Install Python from https://www.python.org/downloads/windows/
  pause
  exit /b 1
)
py -3 "%~dp0codex_scheduler.py"
if errorlevel 1 (
  echo CWT failed to start. Check the error above.
  pause
)
