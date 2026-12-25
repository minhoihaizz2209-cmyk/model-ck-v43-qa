# Stop model-ck V4.2: only processes whose command line runs v42.server or v42.worker (and the console windows START_V42.ps1 opened for them).
# Usage:  powershell -ExecutionPolicy Bypass -File STOP_V42.ps1
$root = $PSScriptRoot
$pidFile = Join-Path $root 'data\run\pids.json'
$all = Get-CimInstance Win32_Process
$targets = @($all | Where-Object { $_.Name -match '^(python|powershell)' -and $_.CommandLine -match '-m v42\.(server|worker)' })
if (-not $targets) { Write-Host 'Nothing to stop: no v42.server or v42.worker process is running.' }
foreach ($p in $targets | Sort-Object { $_.Name -notmatch 'powershell' }) {
    if (Get-Process -Id $p.ProcessId -ErrorAction SilentlyContinue) {
        $what = [regex]::Match($p.CommandLine, 'v42\.(server|worker)[^'']*').Value
        taskkill /PID $p.ProcessId /T /F 2>$null | Out-Null
        Write-Host "stopped PID $($p.ProcessId) ($($p.Name): $what)"
    }
}
if (Test-Path $pidFile) { Remove-Item $pidFile }
Start-Sleep -Milliseconds 500
$left = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match '-m v42\.(server|worker)' }
if ($left) { Write-Warning "Still running: $($left.ProcessId -join ', ')"; exit 1 }
Write-Host 'V4.2 is stopped. The database and all sealed forecasts are untouched.'
