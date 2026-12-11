# Auto Route → Smart Factory (PK01–PK06) — setup (b642)

The Auto Route PC (**BLUEFALO2**, SQL Server 2014, BFLPC) is on its own network behind a firewall.
Smart Factory cannot connect to it, so the Auto Route PC **sends** the data out:

```
BLUEFALO2                                   internet / public link            Smart Factory server
SQL auto_route.openbin_running  →  autoroute-push.ps1  ──HTTPS POST every 5 s──►  /api/autoroute/push
                                    (PowerShell, no install)                        Packing dashboard: PK01–PK06
```

Outbound HTTPS only (same as UltraViewer). No firewall change. Nothing is written to Auto Route.

## 1. Smart Factory server (once)
1. Copy the b642 files to `D:\bflfp-cmms` and restart the CMMS.
2. Open `D:\bflfp-cmms\data\autoroute.json` (made at start-up) and copy the `"token"` value.
   - `machines` = which packing machine each bin feeds (names as in FG › Lists).
   - `stale_seconds` = after how long without a push the card shows "no data".

## 2. SQL Server on BLUEFALO2 (once, in SSMS as dba)
```sql
USE [master];
CREATE LOGIN [sf_reader] WITH PASSWORD = N'ChangeThis_StrongPwd!', CHECK_POLICY = ON;
GO
USE [auto_route];
CREATE USER [sf_reader] FOR LOGIN [sf_reader];
GRANT SELECT ON [thaisia].[openbin_running] TO [sf_reader];
GO
```
This login can read only that one table.

## 3. The push script on BLUEFALO2
1. Copy `tools\autoroute-push.ps1` to `C:\SmartFactory\autoroute-push.ps1`.
2. Edit the settings at the top: `$SmartFactoryUrl` (your public link), `$Token` (from step 1),
   `$SqlPassword` (from step 2).
3. Test once (PowerShell):
   ```
   powershell -ExecutionPolicy Bypass -File C:\SmartFactory\autoroute-push.ps1 -Once
   ```
   Expected: `OK - 2 running row(s), bins: PK01,PK06` and a small table.
   Then open Smart Factory › FG › Packing dashboard (BFLPC) — the PK card shows **live**.
4. Install it as the Windows service **BFL Smart Pack**: copy `tools\install-bfl-smart-pack.ps1` into the
   same folder, open PowerShell **as administrator** and run:
   ```
   powershell -ExecutionPolicy Bypass -File C:\SmartFactory\install-bfl-smart-pack.ps1
   ```
   It builds `BFLSmartPack.exe` with the C# compiler already in Windows (nothing downloaded) and installs the
   service: **Automatic (Delayed Start)** — starts by itself after every restart or power cut, no login needed;
   if the script stops, the service starts it again after 10 s; if the service itself fails, Windows restarts it.
   - See it in **Services** (`services.msc`) as *BFL Smart Pack*, or `sc query BFLSmartPack`.
   - Stop / start: `net stop BFLSmartPack` / `net start BFLSmartPack`.
   - After editing `autoroute-push.ps1`: `net stop BFLSmartPack` then `net start BFLSmartPack`.
   - Remove: `... install-bfl-smart-pack.ps1 -Uninstall`.
   - Logs: `C:\SmartFactory\autoroute-push.log` (data, errors) and `bfl-smart-pack-service.log` (service start/stop).

## Errors
| Message | Meaning |
|---|---|
| `SEND: ... 401` | token in the script ≠ token in `data/autoroute.json` |
| `SEND: ... 403/404/405` or HTML page | the public link does not pass POST to `/api/autoroute/push` — check the tunnel / Worker forwards POST |
| `SEND: Unable to connect` | no internet on BLUEFALO2, or wrong URL |
| `SQL: Login failed` | wrong `$SqlPassword` / `sf_reader` not created |
| Card: "no data for N s" | service not running — `net start BFLSmartPack`, then check the two logs |

If the firewall is opened later, `$SmartFactoryUrl` can be changed to the LAN address of the server
(e.g. `http://<server-ip>:8000`) — nothing else changes.
