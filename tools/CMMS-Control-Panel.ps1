<#  BFL Smart Factory - Server Control Panel (b608)
    A small Windows app to start / stop / restart the CMMS without VS Code.
    - Status: running / stopped, version, process, uptime, memory, port, public tunnel
    - Start / Stop / Restart, open the CMMS (this PC or public link), folders
    - Live server log (the server runs hidden; its output goes to data\logs\server-console.log)
    - Tray icon: closing the window keeps it in the tray; right-click for Start / Stop / Restart / Exit
    - Options: start the server when the panel opens, restart it if it stops by itself,
      start with Windows (at log-on, in the tray)
    No install needed: Windows PowerShell 5.1 + .NET WinForms, already on every Windows 10/11.
    Launch with "CMMS Control Panel.bat" in the CMMS folder.
#>
param([switch]$Tray, [switch]$AutoStart)

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

# ---------- one panel only ----------
$created = $false
$mutex = New-Object System.Threading.Mutex($true, "Local\BFL_CMMS_ControlPanel", [ref]$created)
$showEvt = New-Object System.Threading.EventWaitHandle($false, "AutoReset", "Local\BFL_CMMS_ControlPanel_Show")
if (-not $created) { [void]$showEvt.Set(); exit }      # already open: bring that one to the front

# ---------- paths and settings ----------
$Root    = Split-Path -Parent $PSScriptRoot           # the CMMS folder (this file is in tools\)
$Py      = Join-Path $Root ".venv\Scripts\python.exe"
$LogDir  = Join-Path $Root "data\logs"
$ConLog  = Join-Path $LogDir "server-console.log"
$PanLog  = Join-Path $LogDir "control-panel.log"
$SetFile = Join-Path $Root "data\control-panel.json"
$Port    = 8000
$TaskName = "BFL CMMS Control Panel"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Get-PublicUrl {
    $u = $env:CF_WORKER_URL
    $f = Join-Path $Root "deploy\secrets.env"
    if (-not $u -and (Test-Path $f)) {
        foreach ($l in Get-Content $f -Encoding UTF8) {
            if ($l.Trim().StartsWith("CF_WORKER_URL") -and $l.Contains("=")) { $u = $l.Split("=", 2)[1].Trim().Trim('"').Trim("'"); break }
        }
    }
    if (-not $u) { $u = "https://cmms.bflgroup.workers.dev" }
    return $u
}
$PublicUrl = Get-PublicUrl

$S = @{ autoStart = $true; watchdog = $true; closeToTray = $true }
if (Test-Path $SetFile) {
    try { $j = Get-Content $SetFile -Raw -Encoding UTF8 | ConvertFrom-Json
          foreach ($k in @("autoStart","watchdog","closeToTray")) { if ($j.PSObject.Properties.Name -contains $k) { $S[$k] = [bool]$j.$k } } } catch {}
}
function Save-Settings { try { ($S | ConvertTo-Json) | Set-Content -Path $SetFile -Encoding UTF8 } catch {} }

function Write-PanelLog([string]$msg) {
    $line = (Get-Date -Format "yyyy-MM-dd HH:mm:ss") + "  " + $msg
    try { Add-Content -Path $PanLog -Value $line -Encoding UTF8 } catch {}
    if ($script:lblBar) { $script:lblBar.Text = $msg }
}

# ---------- the server ----------
function Get-CmmsProcs {
    # every process started from the CMMS folder: run.py (supervisor), the reload worker, the tunnel
    Get-CimInstance Win32_Process | Where-Object {
        $_.ProcessId -ne $PID -and $_.Name -notmatch '^(powershell|pwsh|cmd|conhost)\.exe$' -and (
            ($_.ExecutablePath -and $_.ExecutablePath.StartsWith($Root, [StringComparison]::OrdinalIgnoreCase)) -or
            ($_.CommandLine -and $_.CommandLine.IndexOf($Root, [StringComparison]::OrdinalIgnoreCase) -ge 0))
    }
}
function Test-PortUp { [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) }

$script:userStopped = $true
$script:startedAt = $null

$script:procs = $null
function Start-Cmms {
    if (Test-PortUp) { Write-PanelLog "Already running on port $Port."; return }
    if (-not (Test-Path $Py)) { Write-PanelLog "Python not found: $Py"; [System.Windows.Forms.MessageBox]::Show("Python not found:`n$Py", "BFL CMMS") | Out-Null; return }
    try { if ((Test-Path $ConLog) -and ((Get-Item $ConLog).Length -gt 20MB)) { Move-Item $ConLog ($ConLog + ".old") -Force } } catch {}
    Add-Content -Path $ConLog -Value ("`r`n===== started " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss") + " from the Control Panel =====") -Encoding UTF8
    $env:PYTHONUNBUFFERED = "1"; $env:PYTHONIOENCODING = "utf-8"
    $cmd = '/c ""' + $Py + '" run.py >> "' + $ConLog + '" 2>&1"'
    Start-Process -FilePath "cmd.exe" -ArgumentList $cmd -WorkingDirectory $Root -WindowStyle Hidden | Out-Null
    $script:userStopped = $false
    $script:startedAt = Get-Date
    $script:procs = $null
    Write-PanelLog "Starting the server..."
}

function Stop-Cmms {
    $script:userStopped = $true
    $p = @(Get-CmmsProcs)
    foreach ($x in $p) { & taskkill.exe /F /T /PID $x.ProcessId 2>$null | Out-Null }
    Start-Sleep -Milliseconds 800
    if (Test-PortUp) { Write-PanelLog "Port $Port is still in use - run the panel as Administrator." }
    else { Write-PanelLog ("Stopped (" + $p.Count + " process(es)).") }
    $script:procs = $null
    Add-Content -Path $ConLog -Value ("===== stopped " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss") + " from the Control Panel =====") -Encoding UTF8
}

function Restart-Cmms { Stop-Cmms; Start-Sleep -Seconds 1; Start-Cmms }

# ---------- start with Windows ----------
function Test-StartWithWindows { & schtasks.exe /Query /TN $TaskName 2>$null | Out-Null; return ($LASTEXITCODE -eq 0) }
function Set-StartWithWindows([bool]$on) {
    if ($on) {
        $ps1 = Join-Path $Root "tools\CMMS-Control-Panel.ps1"
        $tr = 'powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $ps1 + '" -Tray -AutoStart'
        & schtasks.exe /Create /TN $TaskName /TR $tr /SC ONLOGON /F 2>&1 | Out-Null
        if ($LASTEXITCODE -ne 0) { Write-PanelLog "Could not add the start-with-Windows task (try Run as administrator)."; return $false }
        Write-PanelLog "Will start with Windows (at log-on, in the tray)."
    } else {
        & schtasks.exe /Delete /TN $TaskName /F 2>&1 | Out-Null
        Write-PanelLog "Will no longer start with Windows."
    }
    return $true
}

# ---------- the window ----------
$navy  = [System.Drawing.Color]::FromArgb(15, 61, 110)
$bg    = [System.Drawing.Color]::FromArgb(243, 246, 250)
$fUi   = New-Object System.Drawing.Font("Segoe UI", 9.5)
$fBig  = New-Object System.Drawing.Font("Segoe UI Semibold", 15)
$fHead = New-Object System.Drawing.Font("Segoe UI Semibold", 13)
$fMono = New-Object System.Drawing.Font("Consolas", 9)

$form = New-Object System.Windows.Forms.Form
$form.Text = "BFL Smart Factory - Server Control Panel"
$form.Size = New-Object System.Drawing.Size(980, 680)
$form.MinimumSize = New-Object System.Drawing.Size(820, 560)
$form.StartPosition = "CenterScreen"
$form.BackColor = $bg
$form.Font = $fUi
$icoPath = Join-Path $Root "static\favicon.ico"
$appIcon = $null
try { if (Test-Path $icoPath) { $appIcon = New-Object System.Drawing.Icon($icoPath); $form.Icon = $appIcon } } catch {}
if (-not $appIcon) { $appIcon = [System.Drawing.SystemIcons]::Application }

# header
$hdr = New-Object System.Windows.Forms.Panel
$hdr.Dock = "Top"; $hdr.Height = 64; $hdr.BackColor = $navy
$t1 = New-Object System.Windows.Forms.Label
$t1.Text = "BFL Smart Factory  -  Server"; $t1.ForeColor = "White"; $t1.Font = $fHead
$t1.AutoSize = $true; $t1.Location = New-Object System.Drawing.Point(20, 10)
$t2 = New-Object System.Windows.Forms.Label
$t2.Text = $Root + "    |    http://localhost:" + $Port + "    |    " + $PublicUrl
$t2.ForeColor = [System.Drawing.Color]::FromArgb(157, 187, 217); $t2.AutoSize = $true
$t2.Location = New-Object System.Drawing.Point(22, 38)
$hdr.Controls.AddRange(@($t1, $t2))

# status card
$card = New-Object System.Windows.Forms.Panel
$card.Location = New-Object System.Drawing.Point(16, 80); $card.Size = New-Object System.Drawing.Size(932, 110)
$card.Anchor = "Top,Left,Right"; $card.BackColor = "White"
$dot = New-Object System.Windows.Forms.Panel
$dot.Size = New-Object System.Drawing.Size(18, 18); $dot.Location = New-Object System.Drawing.Point(18, 22)
$dot.BackColor = [System.Drawing.Color]::Gray
$gp = New-Object System.Drawing.Drawing2D.GraphicsPath; $gp.AddEllipse(0, 0, 18, 18); $dot.Region = New-Object System.Drawing.Region($gp)
$lblState = New-Object System.Windows.Forms.Label
$lblState.Font = $fBig; $lblState.AutoSize = $true; $lblState.Location = New-Object System.Drawing.Point(44, 14); $lblState.Text = "Checking..."
$lblInfo = New-Object System.Windows.Forms.Label
$lblInfo.AutoSize = $false; $lblInfo.Location = New-Object System.Drawing.Point(20, 52); $lblInfo.Size = New-Object System.Drawing.Size(900, 50)
$lblInfo.Anchor = "Top,Left,Right"; $lblInfo.ForeColor = [System.Drawing.Color]::FromArgb(71, 85, 105)
$card.Controls.AddRange(@($dot, $lblState, $lblInfo))

# buttons
function New-Btn([string]$text, [int]$x, [System.Drawing.Color]$back, [System.Drawing.Color]$fore, [int]$w = 112) {
    $b = New-Object System.Windows.Forms.Button
    $b.Text = $text; $b.Location = New-Object System.Drawing.Point($x, 204); $b.Size = New-Object System.Drawing.Size($w, 36)
    $b.FlatStyle = "Flat"; $b.FlatAppearance.BorderSize = 1
    $b.FlatAppearance.BorderColor = [System.Drawing.Color]::FromArgb(203, 213, 225)
    $b.BackColor = $back; $b.ForeColor = $fore; $b.Cursor = [System.Windows.Forms.Cursors]::Hand
    return $b
}
$white = [System.Drawing.Color]::White; $dark = [System.Drawing.Color]::FromArgb(30, 41, 59)
$bStart   = New-Btn "Start"   16  ([System.Drawing.Color]::FromArgb(22, 163, 74)) $white
$bStop    = New-Btn "Stop"    134 ([System.Drawing.Color]::FromArgb(220, 38, 38)) $white
$bRestart = New-Btn "Restart" 252 ([System.Drawing.Color]::FromArgb(37, 99, 235)) $white
$bOpen    = New-Btn "Open CMMS" 386 $white $dark 120
$bPublic  = New-Btn "Public link" 512 $white $dark 110
$bFolder  = New-Btn "CMMS folder" 628 $white $dark 110
$bLogs    = New-Btn "Logs folder" 744 $white $dark 110
$bStart.Add_Click({ Start-Cmms; Update-Status })
$bStop.Add_Click({
    if ([System.Windows.Forms.MessageBox]::Show("Stop the CMMS? Everyone using it will be disconnected until it is started again.",
        "BFL CMMS", "YesNo", "Warning") -eq "Yes") { Stop-Cmms; Update-Status } })
$bRestart.Add_Click({ Restart-Cmms; Update-Status })
$bOpen.Add_Click({ Start-Process ("http://localhost:" + $Port) })
$bPublic.Add_Click({ Start-Process $PublicUrl })
$bFolder.Add_Click({ Start-Process explorer.exe $Root })
$bLogs.Add_Click({ Start-Process explorer.exe $LogDir })

# options
function New-Chk([string]$text, [int]$x, [int]$w) {
    $c = New-Object System.Windows.Forms.CheckBox
    $c.Text = $text; $c.Location = New-Object System.Drawing.Point($x, 250); $c.Size = New-Object System.Drawing.Size($w, 24)
    return $c
}
$cAuto  = New-Chk "Start the server when this panel opens" 18 270
$cWatch = New-Chk "Restart it if it stops by itself" 296 230
$cWin   = New-Chk "Start with Windows (in the tray)" 534 230
$cTray  = New-Chk "Close = keep in tray" 772 170
$cAuto.Checked = $S.autoStart; $cWatch.Checked = $S.watchdog; $cTray.Checked = $S.closeToTray
$cWin.Checked = Test-StartWithWindows
$cAuto.Add_CheckedChanged({ $S.autoStart = $cAuto.Checked; Save-Settings })
$cWatch.Add_CheckedChanged({ $S.watchdog = $cWatch.Checked; Save-Settings })
$cTray.Add_CheckedChanged({ $S.closeToTray = $cTray.Checked; Save-Settings })
$cWin.Add_Click({ $ok = Set-StartWithWindows $cWin.Checked; if (-not $ok) { $cWin.Checked = -not $cWin.Checked } })

# log
$cErr = New-Object System.Windows.Forms.CheckBox
$cErr.Text = "Errors only"; $cErr.Checked = $true; $cErr.Location = New-Object System.Drawing.Point(330, 281); $cErr.Size = New-Object System.Drawing.Size(110, 22)
$bClear = New-Object System.Windows.Forms.Button
$bClear.Text = "Clear"; $bClear.Location = New-Object System.Drawing.Point(446, 280); $bClear.Size = New-Object System.Drawing.Size(64, 24); $bClear.FlatStyle = "Flat"
$bClear.Add_Click({ $log.Clear() })
$lblLog = New-Object System.Windows.Forms.Label
$lblLog.Text = "Server log  (data\logs\server-console.log)"; $lblLog.AutoSize = $true
$lblLog.Location = New-Object System.Drawing.Point(16, 284); $lblLog.ForeColor = [System.Drawing.Color]::FromArgb(71, 85, 105)
$log = New-Object System.Windows.Forms.RichTextBox
$log.Location = New-Object System.Drawing.Point(16, 304); $log.Size = New-Object System.Drawing.Size(932, 300)
$log.Anchor = "Top,Bottom,Left,Right"; $log.ReadOnly = $true; $log.Font = $fMono; $log.WordWrap = $false
$log.BackColor = [System.Drawing.Color]::FromArgb(15, 23, 42); $log.ForeColor = [System.Drawing.Color]::FromArgb(203, 213, 225)
$log.BorderStyle = "None"

# status bar
$bar = New-Object System.Windows.Forms.StatusStrip
$script:lblBar = New-Object System.Windows.Forms.ToolStripStatusLabel
$script:lblBar.Text = "Ready"
$bar.Items.Add($script:lblBar) | Out-Null

$form.Controls.AddRange(@($card, $bStart, $bStop, $bRestart, $bOpen, $bPublic, $bFolder, $bLogs,
    $cAuto, $cWatch, $cWin, $cTray, $cErr, $bClear, $lblLog, $log, $bar, $hdr))

# ---------- tray ----------
$tray = New-Object System.Windows.Forms.NotifyIcon
$tray.Icon = $appIcon; $tray.Text = "BFL CMMS"; $tray.Visible = $true
$menu = New-Object System.Windows.Forms.ContextMenuStrip
$miShow = $menu.Items.Add("Open Control Panel")
$miOpen = $menu.Items.Add("Open CMMS")
$menu.Items.Add("-") | Out-Null
$miStart = $menu.Items.Add("Start")
$miStop = $menu.Items.Add("Stop")
$miRestart = $menu.Items.Add("Restart")
$menu.Items.Add("-") | Out-Null
$miExit = $menu.Items.Add("Exit panel (server keeps running)")
$tray.ContextMenuStrip = $menu
function Show-Panel { $form.Show(); $form.WindowState = "Normal"; $form.Activate() }
$tray.Add_DoubleClick({ Show-Panel })
$miShow.Add_Click({ Show-Panel })
$miOpen.Add_Click({ Start-Process ("http://localhost:" + $Port) })
$miStart.Add_Click({ Start-Cmms; Update-Status })
$miStop.Add_Click({ Stop-Cmms; Update-Status })
$miRestart.Add_Click({ Restart-Cmms; Update-Status })
$script:reallyExit = $false
$miExit.Add_Click({ $script:reallyExit = $true; $form.Close() })
$form.Add_FormClosing({
    param($sender, $e)
    if (-not $script:reallyExit -and $cTray.Checked -and $e.CloseReason -eq "UserClosing") {
        $e.Cancel = $true; $form.Hide()
        $tray.ShowBalloonTip(2500, "BFL CMMS", "Still here in the tray. The server keeps running.", "Info")
    }
})
$form.Add_FormClosed({ $tray.Visible = $false; $tray.Dispose() })

# ---------- live status + log ----------
$script:logPos = 0L
$script:inTb = $false
function Reset-LogView { $log.Clear(); $script:logPos = 0L; if (Test-Path $ConLog) { $script:logPos = [Math]::Max(0L, (Get-Item $ConLog).Length - 200000L) }; Read-NewLog }
if (Test-Path $ConLog) { $script:logPos = [Math]::Max(0L, (Get-Item $ConLog).Length - 200000L) }
$cErr.Add_CheckedChanged({ Reset-LogView })
function Read-NewLog {
    if (-not (Test-Path $ConLog)) { return }
    try {
        $fs = [System.IO.File]::Open($ConLog, "Open", "Read", "ReadWrite")
        if ($fs.Length -lt $script:logPos) { $script:logPos = 0L }
        $fs.Position = $script:logPos
        $sr = New-Object System.IO.StreamReader($fs, [System.Text.Encoding]::UTF8)
        $txt = $sr.ReadToEnd(); $script:logPos = $fs.Position
        $sr.Close(); $fs.Close()
        if ($txt.Length -gt 0) {
            foreach ($line in ($txt -split "`r?`n")) {
                if ($line -eq "") { continue }
                # Errors only: an error / traceback line, the indented lines of a traceback,
                # and the panel's own start / stop marks. Normal request lines are skipped.
                $isErr = $line -match 'ERROR|Traceback|Exception|Error:|failed|NOT running|CRITICAL'
                if ($line -match '^Traceback') { $script:inTb = $true }
                elseif ($script:inTb -and $line -notmatch '^\s') { $script:inTb = $false; $isErr = $true }
                if ($cErr.Checked -and -not ($isErr -or $script:inTb -or $line -match '=====')) { continue }
                $c = [System.Drawing.Color]::FromArgb(203, 213, 225)
                if ($line -match 'ERROR|Traceback|Exception|failed|NOT running') { $c = [System.Drawing.Color]::FromArgb(248, 113, 113) }
                elseif ($line -match 'WARNING|WARN') { $c = [System.Drawing.Color]::FromArgb(251, 191, 36) }
                elseif ($line -match '=====|startup complete|running:') { $c = [System.Drawing.Color]::FromArgb(74, 222, 128) }
                $log.SelectionStart = $log.TextLength; $log.SelectionLength = 0
                $log.SelectionColor = $c; $log.AppendText($line + "`n")
            }
            if ($log.Lines.Length -gt 1500) { $log.Select(0, $log.GetFirstCharIndexFromLine($log.Lines.Length - 1200)); $log.SelectedText = "" }
            $log.SelectionStart = $log.TextLength; $log.ScrollToCaret()
        }
    } catch {}
}

$script:wasUp = $null
$script:tick = 0
function Update-Status {
    $up = Test-PortUp
    $script:tick++
    if ($null -eq $script:procs -or ($script:tick % 3 -eq 0) -or ($up -ne $script:wasUp)) { $script:procs = @(Get-CmmsProcs) }
    $procs = $script:procs
    $ver = ""
    if ($up) {
        try { $r = Invoke-RestMethod -Uri ("http://127.0.0.1:" + $Port + "/api/health") -TimeoutSec 2; if ($r.version) { $ver = "v" + $r.version } } catch {}
    }
    $tun = @($procs | Where-Object { $_.CommandLine -match 'start_tunnel|cloudflared' -or $_.Name -match 'cloudflared' }).Count -gt 0
    $mem = 0; foreach ($p in $procs) { if ($p.Name -match 'python') { $mem += [int64]$p.WorkingSetSize } }
    if ($up) {
        $dot.BackColor = [System.Drawing.Color]::FromArgb(22, 163, 74); $lblState.Text = "Running"; $lblState.ForeColor = [System.Drawing.Color]::FromArgb(21, 128, 61)
        $main = $procs | Where-Object { $_.CommandLine -match 'run\.py' } | Select-Object -First 1
        $upt = ""
        if ($main) { $st = $main.CreationDate; if ($st) { $d = (Get-Date) - $st; $upt = "{0}d {1}h {2}m" -f $d.Days, $d.Hours, $d.Minutes } }
        $lblInfo.Text = ("Version " + $ver + "     Port " + $Port + "     Up " + $upt + "     Memory " + [Math]::Round($mem / 1MB) + " MB     Processes " + $procs.Count +
            "`nPublic tunnel: " + ($(if ($tun) { "running  -  " + $PublicUrl } else { "NOT running (phones outside the plant cannot reach it)" })))
        $tray.Text = "BFL CMMS - running"
    } else {
        $dot.BackColor = [System.Drawing.Color]::FromArgb(220, 38, 38)
        if ($procs.Count -gt 0 -and -not $script:userStopped) { $lblState.Text = "Starting..."; $lblState.ForeColor = [System.Drawing.Color]::FromArgb(180, 83, 9); $dot.BackColor = [System.Drawing.Color]::FromArgb(245, 158, 11) }
        else { $lblState.Text = "Stopped"; $lblState.ForeColor = [System.Drawing.Color]::FromArgb(185, 28, 28) }
        $lblInfo.Text = "Nobody can use the CMMS while it is stopped.  Press Start."
        $tray.Text = "BFL CMMS - stopped"
    }
    $bStart.Enabled = -not $up; $bStop.Enabled = $up -or ($procs.Count -gt 0); $bOpen.Enabled = $up; $bPublic.Enabled = $up
    # stopped by itself?
    if ($script:wasUp -eq $true -and -not $up -and -not $script:userStopped) {
        Write-PanelLog "The server stopped by itself."
        $tray.ShowBalloonTip(4000, "BFL CMMS stopped", "The server stopped by itself." + $(if ($cWatch.Checked) { " Restarting..." } else { "" }), "Warning")
        if ($cWatch.Checked) { Start-Cmms }
    }
    $script:wasUp = $up
}

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 2000
$timer.Add_Tick({ if ($showEvt.WaitOne(0)) { Show-Panel }; Update-Status; Read-NewLog })

$form.Add_Shown({
    Read-NewLog
    if ($AutoStart -or $cAuto.Checked) { if (-not (Test-PortUp)) { Start-Cmms } else { $script:userStopped = $false } }
    elseif (Test-PortUp) { $script:userStopped = $false }
    Update-Status
    $timer.Start()
    if ($Tray) { $form.Hide() }
})
# a "BFL Smart Factory" icon on the desktop that opens this panel (made once)
try {
    $lnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "BFL Smart Factory.lnk"
    if (-not (Test-Path $lnk)) {
        $ws = New-Object -ComObject WScript.Shell
        $sc = $ws.CreateShortcut($lnk)
        $sc.TargetPath = "powershell.exe"
        $sc.Arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + (Join-Path $Root "tools\CMMS-Control-Panel.ps1") + '"'
        $sc.WorkingDirectory = $Root
        if (Test-Path $icoPath) { $sc.IconLocation = $icoPath }
        $sc.Description = "BFL Smart Factory - Server Control Panel"
        $sc.WindowStyle = 7
        $sc.Save()
    }
} catch {}
Write-PanelLog "Control Panel opened."
[System.Windows.Forms.Application]::Run($form)
$mutex.ReleaseMutex()
