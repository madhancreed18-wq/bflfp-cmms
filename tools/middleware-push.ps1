# ============================================================================
#  BFL Smart Factory - packing bin push from the MIDDLEWARE server
#  Runs ON THE MIDDLEWARE SERVER (SQL Server Express with dbo.pk_bin_log).
#  Every few seconds it reads pk_bin_log and sends to Smart Factory over HTTPS
#  (same push and token as autoroute-push.ps1):
#    rows  - the FILLED buffer bins PK01-PK06 (the "packing bins now" card)
#    bins  - all 30 bins BG23-BG46 + PK01-PK06 with status / product / lot /
#            weight / since (b698 Executive view), plus yesterday's storage kg
#  The SQL login needs SELECT on dbo.pk_bin_log AND dbo.pk_bins.
#
#  pk_bin_log -> what Smart Factory shows:
#    bin_code PK0n -> bin PK0n         status FILLED -> running, else idle
#    product_name  -> product          lot_no        -> production no
#    product_code  -> formula code     start         -> first row of this lot in the bin
#
#  Nothing to install: plain Windows PowerShell 5.1 + .NET. Read only.
#
#  Test once :  powershell -ExecutionPolicy Bypass -File middleware-push.ps1 -Once
#  Service   :  install-bfl-smart-pack.ps1 -Script middleware-push.ps1
# ============================================================================
param([switch]$Once)

# ---------- settings ---------------------------------------------------------
$SmartFactoryUrl = "https://CMMS.bflgroup.workers.dev"   # your Smart Factory public link
$Token           = "PASTE-TOKEN-FROM-data\autoroute.json"
$SqlServer       = "localhost\SQLEXPRESS"                 # SQL Server Express on this PC
$SqlDatabase     = "PASTE-DATABASE-NAME"                  # the database that has dbo.pk_bin_log
$SqlUser         = "sf_reader"                            # login with SELECT on dbo.pk_bin_log
$SqlPassword     = "PASTE-SQL-PASSWORD"
$PollSeconds     = 5
$LogFile         = Join-Path $PSScriptRoot "middleware-push.log"
# ------------------------------------------------------------------------------

[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$ErrorActionPreference = "Stop"

$Query = @"
WITH last AS (
    SELECT bin_code, status, product_code, product_name, lot_no, weight_kg, updated_at,
           ROW_NUMBER() OVER (PARTITION BY bin_code ORDER BY updated_at DESC, id DESC) AS rn
    FROM dbo.pk_bin_log
    WHERE bin_code IN ('PK01','PK02','PK03','PK04','PK05','PK06')
)
SELECT 'RUNNING'         AS c_status,
       l.bin_code        AS c_location_end,
       l.product_name    AS c_temp2,
       l.product_code    AS c_formula_code,
       l.lot_no          AS c_production_no,
       l.weight_kg       AS n_batchwt_act,
       CONVERT(char(8), s.since, 112) + ' ' + REPLACE(CONVERT(char(8), s.since, 108), ':', '')       AS c_starttime_act,
       CONVERT(char(8), l.updated_at, 112) + ' ' + REPLACE(CONVERT(char(8), l.updated_at, 108), ':', '') AS c_lastupdate
FROM last l
OUTER APPLY (       -- when this lot went into the bin = first row after the last different row
    SELECT MIN(x.updated_at) AS since
    FROM dbo.pk_bin_log x
    WHERE x.bin_code = l.bin_code
      AND x.updated_at > ISNULL((SELECT MAX(y.updated_at) FROM dbo.pk_bin_log y
                                 WHERE y.bin_code = l.bin_code
                                   AND (y.status <> 'FILLED'
                                        OR ISNULL(y.lot_no, N'')       <> ISNULL(l.lot_no, N'')
                                        OR ISNULL(y.product_code, N'') <> ISNULL(l.product_code, N''))),
                                '19000101')
) s
WHERE l.rn = 1 AND l.status = 'FILLED'
"@

# b698: every bin, its latest row, and since when it is in that state
$BinQuery = @"
SELECT b.bin_code, b.area, b.set_no, b.bin_no, b.capacity_kg,
       ISNULL(l.status, 'EMPTY') AS status, l.product_code, l.product_name, l.lot_no, l.weight_kg, l.note,
       CONVERT(varchar(19), l.updated_at, 120) AS updated_at,
       CONVERT(varchar(19), s.since, 120)      AS since
FROM dbo.pk_bins b
OUTER APPLY (SELECT TOP (1) x.status, x.product_code, x.product_name, x.lot_no, x.weight_kg, x.note, x.updated_at
             FROM dbo.pk_bin_log x WHERE x.bin_code = b.bin_code
             ORDER BY x.updated_at DESC, x.id DESC) l
OUTER APPLY (SELECT MIN(z.updated_at) AS since FROM dbo.pk_bin_log z
             WHERE z.bin_code = b.bin_code
               AND z.updated_at > ISNULL((SELECT MAX(y.updated_at) FROM dbo.pk_bin_log y
                                          WHERE y.bin_code = b.bin_code
                                            AND (y.status <> l.status
                                                 OR ISNULL(y.lot_no, N'')       <> ISNULL(l.lot_no, N'')
                                                 OR ISNULL(y.product_code, N'') <> ISNULL(l.product_code, N''))),
                                         '19000101')) s
WHERE b.active = 1
ORDER BY b.area DESC, b.bin_code
"@

# b698: storage-tank kg 24 h ago (latest row of each storage bin at that moment); n = 0 -> no history yet
$YesterdayQuery = @"
SELECT CAST(ISNULL(SUM(CASE WHEN l.status = 'FILLED' THEN l.weight_kg END), 0) AS decimal(12,1)) AS kg,
       COUNT(l.status) AS n
FROM dbo.pk_bins b
OUTER APPLY (SELECT TOP (1) x.status, x.weight_kg FROM dbo.pk_bin_log x
             WHERE x.bin_code = b.bin_code AND x.updated_at <= DATEADD(DAY, -1, SYSDATETIME())
             ORDER BY x.updated_at DESC, x.id DESC) l
WHERE b.active = 1 AND b.area = 'STORAGE'
"@

$ConnStr = "Server=$SqlServer;Database=$SqlDatabase;User ID=$SqlUser;Password=$SqlPassword;Connect Timeout=8;Application Name=SmartFactoryMiddlewarePush"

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

function Read-Rows($sql) {
    $cn = New-Object System.Data.SqlClient.SqlConnection $ConnStr
    try {
        $cn.Open()
        $cmd = $cn.CreateCommand()
        $cmd.CommandText = $sql
        $cmd.CommandTimeout = 10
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

function Send-Rows($rows, $bins, $yKg, $err) {
    $payload = @{ host = $env:COMPUTERNAME; rows = @($rows); error = $err }
    if ($null -ne $bins) { $payload.bins = @($bins); $payload.yesterday_storage_kg = $yKg }
    $body = $payload | ConvertTo-Json -Depth 4 -Compress
    $bytes = [Text.Encoding]::UTF8.GetBytes($body)        # Thai product names stay correct
    Invoke-RestMethod -Uri "$SmartFactoryUrl/api/autoroute/push" -Method Post -Body $bytes `
        -ContentType "application/json; charset=utf-8" -Headers @{ "X-Autoroute-Token" = $Token } -TimeoutSec 15
}

Write-Log "Middleware push started ($SqlDatabase.dbo.pk_bin_log) -> $SmartFactoryUrl every $PollSeconds s"
$lastErr = ""
$lastKey = ""
while ($true) {
    $err = ""
    $rows = @(); $bins = $null; $yKg = $null
    try {
        $rows = Read-Rows $Query
        $bins = Read-Rows $BinQuery
        $y = Read-Rows $YesterdayQuery
        if ($y.Count -gt 0 -and $y[0].n -gt 0) { $yKg = $y[0].kg }
    } catch { $err = "SQL: " + $_.Exception.Message }
    try {
        $res = Send-Rows $rows $bins $yKg $err
        $key = ($res.bins -join ",")
        if ($Once) {
            Write-Log ("OK - {0} running row(s), bins: {1}" -f $rows.Count, ($(if ($key) { $key } else { "none" })))
            $rows | Format-Table c_location_end, c_production_no, c_temp2, c_starttime_act, c_lastupdate -AutoSize | Out-String | Write-Host
            if ($null -ne $bins) {
                $f = @($bins | Where-Object { $_.status -eq 'FILLED' -and $_.area -eq 'STORAGE' })
                $kg = ($f | Measure-Object -Property weight_kg -Sum).Sum
                Write-Log ("Executive view: {0} bins sent, storage {1}/24 filled, {2:N0} kg (24 h ago: {3})" -f $bins.Count, $f.Count, $kg, ($(if ($null -ne $yKg) { "{0:N0} kg" -f $yKg } else { "no history yet" })))
            }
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
