# Stop MODEL-CK V4.3: only processes whose command line runs v43.server or v43.worker
# (and the console windows START_V43.ps1 opened for them). Other versions and other programs are not touched.
# Usage:  powershell -ExecutionPolicy Bypass -File STOP_V43.ps1
$root = $PSScriptRoot
$pattern = '-m v43\.(server|worker)'
$targets = @(Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^(python|powershell)' -and $_.CommandLine -match $pattern })
if (-not $targets) { Write-Host 'Nothing to stop: no v43.server or v43.worker process is running.' }
foreach ($p in $targets | Sort-Object { $_.Name -notmatch 'powershell' }) {
    if (Get-Process -Id $p.ProcessId -ErrorAction SilentlyContinue) {
        $what = [regex]::Match($p.CommandLine, 'v43\.(server|worker)[^'']*').Value
        taskkill /PID $p.ProcessId /T /F 2>$null | Out-Null
        Write-Host "stopped PID $($p.ProcessId) ($($p.Name): $what)"
    }
}
Start-Sleep -Milliseconds 500
$left = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match $pattern }
if ($left) { Write-Warning "Still running: $($left.ProcessId -join ', ')"; exit 1 }
Write-Host 'V4.3 is stopped. The database, the simulated ledger and all sealed forecasts are untouched.'
