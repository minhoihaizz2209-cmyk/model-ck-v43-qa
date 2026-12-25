# Start MODEL-CK V4.3 locally: database check, backend API + web terminal, AI worker, then open the browser.
# Usage:  powershell -ExecutionPolicy Bypass -File START_V43.ps1 [-Port 8768] [-NoBrowser]
# Each service runs in its own minimized console window. Stop everything with STOP_V43.ps1.
param([int]$Port = 8768, [switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$py = "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe"
if (-not (Test-Path $py)) { $c = Get-Command python -ErrorAction SilentlyContinue; if ($c) { $py = $c.Source } else { throw 'Python 3.13 not found' } }
$env:PYTHONUTF8 = '1'
$url = "http://127.0.0.1:$Port"
$run = Join-Path $root 'data\run'
New-Item -ItemType Directory -Force $run | Out-Null

function Get-Health { try { Invoke-RestMethod "$url/health" -TimeoutSec 3 } catch { $null } }
function Start-ServiceWindow([string]$Title, [string]$Module, [string]$ModuleArgs) {
    $cmd = "`$host.UI.RawUI.WindowTitle = '$Title'; `$env:PYTHONUTF8 = '1'; Set-Location '$root'; & '$py' -m $Module $ModuleArgs"
    (Start-Process powershell -ArgumentList '-NoExit', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', $cmd -WorkingDirectory $root -WindowStyle Minimized -PassThru).Id
}

Write-Host '[1/5] Database (SQLite file, no server process)'
Push-Location $root
& $py -c "from v43 import db; c = db.open_db(); print('     ', db.DB, '|', c.execute('select count(*) from prices').fetchone()[0], 'price rows | integrity', c.execute('pragma quick_check').fetchone()[0])"
Pop-Location
if ($LASTEXITCODE -ne 0) { throw 'Database check failed' }

Write-Host '[2/5] Backend API + web terminal'
$h = Get-Health
if ($h -and $h.release -like 'MODEL-CK V4.3*') { Write-Host "      already running (PID $($h.pid)), not starting a second one" }
elseif (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) { throw "Port $Port is used by another program. Run again with -Port <other port>." }
else { Start-ServiceWindow 'MODEL-CK V4.3 backend' 'v43.server' "--port $Port --no-open" | Out-Null }

Write-Host '[3/5] AI orchestration worker'
$w = $null
$wf = Join-Path $run 'worker.json'
if (Test-Path $wf) { try { $w = Get-Content $wf -Raw -Encoding UTF8 | ConvertFrom-Json } catch {} }
$workerAlive = $w -and (Get-CimInstance Win32_Process -Filter "ProcessId=$($w.pid)" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -match 'v4[23]\.worker' })
if ($workerAlive) { Write-Host "      already running (PID $($w.pid)), not starting a second one" }
else { Start-ServiceWindow 'MODEL-CK V4.3 worker' 'v43.worker' '--interval 30' | Out-Null }

Write-Host '[4/5] Waiting for health'
$sys = $null
for ($i = 0; $i -lt 80; $i++) {
    try { $sys = (Invoke-RestMethod "$url/api/settings" -TimeoutSec 5).data; if (($sys.system.services | Where-Object { $_.key -eq 'worker' }).status -eq 'ONLINE') { break } } catch {}
    Start-Sleep -Milliseconds 500
}
if (-not $sys) { throw "Backend did not answer on $url. Look at the 'MODEL-CK V4.3 backend' window and logs\v43_server.log." }

Write-Host '[5/5] Web terminal'
if (-not $NoBrowser) { Start-Process "$url/"; Write-Host "      opened $url/ in the default browser" }

Write-Host ''
$sys.system.services | Where-Object { $_.key -in 'backend', 'database', 'worker' } | ForEach-Object { [pscustomobject]@{ Service = $_.key; Status = $_.status; PID = $_.pid; Port = $_.port } } | Format-Table -AutoSize
Write-Host "Release   : $($sys.version.label), build $($sys.version.build), $($sys.version.environment)"
Write-Host "Terminal  : $url"
Write-Host "Logs      : $root\logs\v43_server.log, v42_worker.log, agents\*.log"
Write-Host 'Stop      : powershell -ExecutionPolicy Bypass -File STOP_V43.ps1'
if (($sys.system.services | Where-Object { $_.key -eq 'worker' }).status -ne 'ONLINE') { Write-Warning 'The worker is not ONLINE yet. Look at the worker window.'; exit 1 }
