@echo off
rem BFL Smart Factory - stop the server, its auto-reload worker and the Cloudflare tunnel together.
rem Only processes started from THIS folder are stopped (other apps on the PC are left alone).
cd /d "%~dp0"
echo Stopping BFL CMMS...
powershell -NoProfile -Command "$here=(Get-Location).Path; $p=Get-CimInstance Win32_Process | Where-Object { (($_.ExecutablePath -and $_.ExecutablePath.StartsWith($here,'OrdinalIgnoreCase')) -or ($_.CommandLine -and $_.CommandLine.IndexOf($here,[StringComparison]::OrdinalIgnoreCase) -ge 0)) -and $_.ProcessId -ne $PID -and $_.Name -notmatch 'powershell|cmd' }; if(-not $p){Write-Host 'Not running.'}; foreach($x in $p){ Write-Host ('  stop ' + $x.ProcessId + '  ' + $x.Name); taskkill /F /T /PID $x.ProcessId 2>$null | Out-Null }"
timeout /t 2 >nul
powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) { Write-Host 'Port 8000 is STILL in use - right-click this file and Run as administrator.' } else { Write-Host 'Stopped. Port 8000 is free.' }"
timeout /t 5 >nul
