@echo off
rem BFL Smart Factory - open the Server Control Panel (start / stop / restart / log / tray).
start "" powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0tools\CMMS-Control-Panel.ps1"
