# ============================================================================
#  Install the Windows service "BFL Smart Pack" on the Auto Route PC (BLUEFALO2)
#  It runs autoroute-push.ps1 in the background, starts automatically when
#  Windows starts (also after a power cut / restart, no one needs to log in),
#  and restarts the script if it ever stops.
#
#  Nothing is downloaded: the small service program is built here with the C#
#  compiler that is already part of Windows (.NET Framework 4).
#
#  1. Put this file and the push script in the same folder, e.g. C:\SmartFactory
#     (Auto Route PC: autoroute-push.ps1 - Middleware server: middleware-push.ps1)
#  2. Fill in the settings at the top of autoroute-push.ps1 and test it with -Once
#  3. Right-click PowerShell > Run as administrator, then:
#       powershell -ExecutionPolicy Bypass -File C:\SmartFactory\install-bfl-smart-pack.ps1
#     on the middleware server add:  -Script middleware-push.ps1
#  To remove:  ... install-bfl-smart-pack.ps1 -Uninstall
# ============================================================================
param([switch]$Uninstall, [string]$Script = "autoroute-push.ps1")   # -Script middleware-push.ps1 on the middleware server

$ErrorActionPreference = "Stop"
$Name    = "BFLSmartPack"          # service name (sc / net start)
$Display = "BFL Smart Pack"        # name shown in Services
$Dir     = $PSScriptRoot
$Exe     = Join-Path $Dir "BFLSmartPack.exe"
$ScriptName = $Script
$Script  = Join-Path $Dir $ScriptName

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
          [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { Write-Host "Run PowerShell as Administrator." -ForegroundColor Red; exit 1 }

function Remove-Svc {
    $s = Get-Service -Name $Name -ErrorAction SilentlyContinue
    if ($s) {
        if ($s.Status -ne "Stopped") { Stop-Service -Name $Name -Force; Start-Sleep -Seconds 2 }
        & sc.exe delete $Name | Out-Null
        Start-Sleep -Seconds 2
        Write-Host "Service '$Display' removed."
    }
}

if ($Uninstall) { Remove-Svc; exit 0 }

# ---- checks ---------------------------------------------------------------
if (-not (Test-Path $Script)) { Write-Host "$ScriptName not found in $Dir" -ForegroundColor Red; exit 1 }
$txt = Get-Content $Script -Raw
if ($txt -match 'PASTE-TOKEN' -or $txt -match 'PASTE-SQL-PASSWORD' -or $txt -match 'PASTE-DATABASE-NAME') {
    Write-Host "Fill in the settings at the top of $ScriptName first (and test with -Once)." -ForegroundColor Red; exit 1
}

# ---- build the service program -------------------------------------------
$cs = @'
using System;
using System.Diagnostics;
using System.IO;
using System.ServiceProcess;
using System.Threading;

public class BflSmartPack : ServiceBase
{
    private Process proc;
    private Thread worker;
    private volatile bool stopping;
    private string dir;

    public BflSmartPack()
    {
        ServiceName = "BFLSmartPack";
        CanStop = true;
        CanShutdown = true;
        AutoLog = true;
    }

    public static void Main()
    {
        ServiceBase.Run(new BflSmartPack());
    }

    protected override void OnStart(string[] args)
    {
        dir = AppDomain.CurrentDomain.BaseDirectory;
        stopping = false;
        worker = new Thread(Loop);
        worker.IsBackground = true;
        worker.Start();
        Log("service started");
    }

    private void Log(string m)
    {
        try
        {
            string f = Path.Combine(dir, "bfl-smart-pack-service.log");
            FileInfo fi = new FileInfo(f);
            if (fi.Exists && fi.Length > 1048576) { File.Delete(f + ".old"); File.Move(f, f + ".old"); }
            File.AppendAllText(f, DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "  " + m + Environment.NewLine);
        }
        catch { }
    }

    private void Loop()
    {
        string name = "autoroute-push.ps1";
        try
        {
            string cfg = Path.Combine(dir, "bfl-smart-pack.script");
            if (File.Exists(cfg)) { string t = File.ReadAllText(cfg).Trim(); if (t.Length > 0) name = t; }
        }
        catch { }
        string script = Path.Combine(dir, name);
        string ps = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe");
        while (!stopping)
        {
            try
            {
                ProcessStartInfo psi = new ProcessStartInfo(ps,
                    "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"" + script + "\"");
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                psi.WorkingDirectory = dir;
                proc = Process.Start(psi);
                Log("push script running (pid " + proc.Id + ")");
                proc.WaitForExit();
                if (!stopping) Log("push script stopped (exit code " + proc.ExitCode + ") - restarting in 10 s");
            }
            catch (Exception e)
            {
                Log("could not start the push script: " + e.Message);
            }
            for (int i = 0; i < 10 && !stopping; i++) Thread.Sleep(1000);
        }
    }

    protected override void OnStop()
    {
        stopping = true;
        try { if (proc != null && !proc.HasExited) proc.Kill(); } catch { }
        Log("service stopped");
    }

    protected override void OnShutdown()
    {
        OnStop();
    }
}
'@

$csc = Join-Path $env:windir "Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path $csc)) { $csc = Join-Path $env:windir "Microsoft.NET\Framework\v4.0.30319\csc.exe" }
if (-not (Test-Path $csc)) { Write-Host "C# compiler (.NET Framework 4) not found." -ForegroundColor Red; exit 1 }

Remove-Svc                                   # an older copy holds the exe open
Set-Content -Path (Join-Path $Dir "bfl-smart-pack.script") -Value $ScriptName -Encoding ASCII   # which script the service runs
$src = Join-Path $env:TEMP "BFLSmartPack.cs"
Set-Content -Path $src -Value $cs -Encoding UTF8
$out = & $csc /nologo /target:exe /optimize+ "/out:$Exe" /reference:System.ServiceProcess.dll $src 2>&1
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $Exe)) {
    Write-Host "Build failed:" -ForegroundColor Red; $out | Write-Host; exit 1
}
Remove-Item $src -ErrorAction SilentlyContinue
Write-Host "Built $Exe"

# ---- install ----------------------------------------------------------------
New-Service -Name $Name -DisplayName $Display -BinaryPathName "`"$Exe`"" -StartupType Automatic `
    -Description "BFL Smart Factory: sends packing bins PK01-PK06 to the Packing dashboard ($ScriptName)." | Out-Null
& sc.exe config $Name start= delayed-auto | Out-Null                       # start after the network is up
& sc.exe failure $Name reset= 86400 actions= restart/10000/restart/10000/restart/30000 | Out-Null
Start-Service -Name $Name
Start-Sleep -Seconds 3
Get-Service -Name $Name | Format-Table Name, DisplayName, Status, StartType -AutoSize
Write-Host ("Runs: {0}   Logs: {1}  and  {2}" -f $ScriptName, (Join-Path $Dir ([IO.Path]::ChangeExtension($ScriptName, ".log"))), (Join-Path $Dir "bfl-smart-pack-service.log")) -ForegroundColor Green
