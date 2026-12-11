# ============================================================================
#  BFL Smart Factory - Auto Route push (b642)
#  Runs ON THE AUTO ROUTE PC (BLUEFALO2, SQL Server 2014, BFLPC).
#  Reads the RUNNING rows of auto_route.thaisia.openbin_running every few seconds
#  and sends them to Smart Factory over HTTPS. Smart Factory shows PK01-PK06 on
#  the Packing dashboard.
#
#  Nothing to install: plain Windows PowerShell 5.1 + .NET (already on the PC).
#  Outbound only - no firewall change. Read only - nothing is written to SQL.
#
#  Test once :  powershell -ExecutionPolicy Bypass -File autoroute-push.ps1 -Once
#  Run       :  powershell -ExecutionPolicy Bypass -File autoroute-push.ps1
#  (Task Scheduler: see the setup notes; runs at start-up, restarts itself)
# ============================================================================
param([switch]$Once)

# ---------- settings ---------------------------------------------------------
$SmartFactoryUrl = "https://CMMS.bflgroup.workers.dev"   # your Smart Factory public link
$Token           = "PASTE-TOKEN-FROM-data\autoroute.json"
$SqlServer       = "localhost"                            # SQL runs on this PC (or 192.168.101.1)
$SqlUser         = "sf_reader"
$SqlPassword     = "PASTE-SQL-PASSWORD"
$PollSeconds     = 5
$DaysBack        = 31                                     # only jobs started in the last 31 days (old stuck RUNNING rows ignored)
$LogFile         = Join-Path $PSScriptRoot "autoroute-push.log"
# ------------------------------------------------------------------------------

[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ErrorActionPreference = "Stop"

$Query = @"
SELECT c_status, c_production_no, c_formula_code, c_formula_name, c_formula_type, c_temp2,
       c_source_bin, c_dest_bin, c_location_start, c_location_end,
       c_starttime_act, c_lastupdate, n_batchwt_act, n_batch_count, n_totalbatch,
       c_operator, c_shift_code
FROM [auto_route].[thaisia].[openbin_running] WITH (NOLOCK)
WHERE UPPER(LTRIM(c_status)) LIKE 'RUNNING%'      -- RUNNING01, RUNNING02 ...
  AND c_starttime_act >= @since
"@

$ConnStr = "Server=$SqlServer;Database=auto_route;User ID=$SqlUser;Password=$SqlPassword;Connect Timeout=8;Application Name=SmartFactoryPush"

function Write-Log($msg) {
    $line = "{0}  {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $msg
    Write-Host $line
    try {
        if ((Test-Path $LogFile) -and ((Get-Item $LogFile).Length -gt 2MB)) {
            Move-Item $LogFile "$LogFile.old" -Force
        }
        Add-Content -Path $LogFile -Value $line -Encoding UTF8
    } catch {}
}

function Read-Running {
    $cn = New-Object System.Data.SqlClient.SqlConnection $ConnStr
    try {
        $cn.Open()
        $cmd = $cn.CreateCommand()
        $cmd.CommandText = $Query
        $cmd.CommandTimeout = 10
        # c_starttime_act is text 'yyyyMMdd HHmmss' -> text compare with 'yyyyMMdd' works
        [void]$cmd.Parameters.AddWithValue("@since", (Get-Date).AddDays(-$DaysBack).ToString("yyyyMMdd"))
        $rd = $cmd.ExecuteReader()
        $rows = @()
        while ($rd.Read()) {
            $r = [ordered]@{}
            for ($i = 0; $i -lt $rd.FieldCount; $i++) {
                $v = $rd.GetValue($i)
                if ($v -is [DBNull]) { $v = $null }
                elseif ($v -is [string]) { $v = $v.Trim() }
                elseif ($v -is [datetime]) { $v = $v.ToString("yyyyMMdd HHmmss") }
                $r[$rd.GetName($i)] = $v
            }
            $rows += [pscustomobject]$r
        }
        $rd.Close()
        return ,$rows
    } finally { $cn.Close() }
}

function Send-Rows($rows, $err) {
    $body = @{ host = $env:COMPUTERNAME; rows = @($rows); error = $err } | ConvertTo-Json -Depth 4 -Compress
    $bytes = [Text.Encoding]::UTF8.GetBytes($body)        # Thai product names stay correct
    Invoke-RestMethod -Uri "$SmartFactoryUrl/api/autoroute/push" -Method Post -Body $bytes `
        -ContentType "application/json; charset=utf-8" -Headers @{ "X-Autoroute-Token" = $Token } -TimeoutSec 15
}

Write-Log "Auto Route push started -> $SmartFactoryUrl every $PollSeconds s (jobs started in the last $DaysBack days)"
$lastErr = ""
$lastKey = ""
while ($true) {
    $err = ""
    $rows = @()
    try { $rows = Read-Running } catch { $err = "SQL: " + $_.Exception.Message }
    try {
        $res = Send-Rows $rows $err
        $key = ($res.bins -join ",")
        if ($Once) {
            Write-Log ("OK - {0} running row(s), bins: {1}" -f $rows.Count, ($(if ($key) { $key } else { "none" })))
            $rows | Format-Table c_location_end, c_production_no, c_temp2, c_starttime_act -AutoSize | Out-String | Write-Host
        } elseif ($key -ne $lastKey) {
            Write-Log ("bins running: {0}" -f ($(if ($key) { $key } else { "none" })))
            $lastKey = $key
        }
        if ($err -and $err -ne $lastErr) { Write-Log $err }
        if (-not $err -and $lastErr) { Write-Log "recovered" }
        $lastErr = $err
    } catch {
        $m = "SEND: " + $_.Exception.Message
        if ($m -ne $lastErr) { Write-Log $m }
        $lastErr = $m
    }
    if ($Once) { break }
    Start-Sleep -Seconds $PollSeconds
}
