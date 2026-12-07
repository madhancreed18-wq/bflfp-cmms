@echo off
rem Builds BFLSmartFactory.exe (the server manager) in the CMMS folder, with the C# compiler
rem that is already part of Windows (.NET Framework 4). No Visual Studio needed.
rem The exe is in use while the panel is open AND while the Windows service runs (the service IS this
rem exe), so it is built as BFLSmartFactory.new.exe first, then swapped in: the service is stopped for
rem a few seconds (the CMMS with it), the file replaced, and the service started again.
setlocal
cd /d "%~dp0"
set "CSC=%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if not exist "%CSC%" set "CSC=%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe"
if not exist "%CSC%" (echo The .NET Framework 4 C# compiler was not found. & pause & exit /b 1)
set "OUT=%~dp0..\..\BFLSmartFactory.exe"
set "NEW=%~dp0..\..\BFLSmartFactory.new.exe"
set "ICO=%~dp0..\..\static\favicon.ico"
"%CSC%" /nologo /target:winexe /optimize+ /out:"%NEW%" /win32icon:"%ICO%" ^
  /r:System.dll /r:System.Core.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll ^
  /r:System.ServiceProcess.dll /r:System.Management.dll /r:Microsoft.CSharp.dll ^
  BFLSmartFactory.cs
if errorlevel 1 (echo. & echo BUILD FAILED - send the lines above to Claude. & pause & exit /b 1)

set "SVC=0"
sc query BFLSmartFactory >nul 2>nul && set "SVC=1"
if "%SVC%"=="1" (
  echo Stopping the BFL Smart Factory service for a few seconds...
  sc stop BFLSmartFactory >nul 2>nul
  for /l %%i in (1,1,30) do (
    sc query BFLSmartFactory | find "STOPPED" >nul && goto stopped
    timeout /t 1 >nul
  )
)
:stopped
rem close the panel too (it is this exe)
taskkill /IM BFLSmartFactory.exe /F >nul 2>nul
timeout /t 2 >nul
move /Y "%NEW%" "%OUT%" >nul
if errorlevel 1 (echo Could not replace %OUT% - close every BFL Smart Factory window and run this again. & pause & exit /b 1)
if "%SVC%"=="1" (
  echo Starting the service again...
  sc start BFLSmartFactory >nul 2>nul
)
echo.
echo Built and installed: %OUT%
start "" "%OUT%"
timeout /t 4 >nul
