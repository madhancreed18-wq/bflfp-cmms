@echo off
rem BFL Smart Factory - stop, then start again.
cd /d "%~dp0"
call "%~dp0Stop CMMS.bat"
call "%~dp0Start CMMS.bat"
