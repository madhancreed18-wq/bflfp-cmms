@echo off
rem BFL Smart Factory - start the server in its own minimized window (no VS Code needed).
rem Double-click to start. If it is already running, it says so and does nothing.
cd /d "%~dp0"
set "PY=%~dp0.venv\Scripts\python.exe"
powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) { exit 1 } else { exit 0 }"
if errorlevel 1 (
  echo BFL CMMS is already running on port 8000.
  echo Use "Restart CMMS.bat" to restart it, or "Stop CMMS.bat" to stop it.
  timeout /t 6 >nul
  exit /b
)
echo Starting BFL CMMS in a minimized window titled "BFL CMMS server"...
start "BFL CMMS server" /min "%PY%" run.py
timeout /t 4 >nul
echo Started. Open http://localhost:8000
timeout /t 3 >nul
