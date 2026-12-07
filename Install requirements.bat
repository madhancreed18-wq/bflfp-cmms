@echo off
rem BFL Smart Factory - install / update the Python packages (only after requirements.txt changes).
cd /d "%~dp0"
"%~dp0.venv\Scripts\python.exe" -m pip install -r requirements.txt
pause
