# Auto-restart wrapper for Next.js dev server
$ErrorActionPreference = 'Continue'
$env:NODE_OPTIONS = '--max-old-space-size=4096'

$maxRestarts = 10
$restartCount = 0
$minUptime = 10

Write-Host '[dev-watch] Starting Next.js with auto-restart (4GB memory limit)' -ForegroundColor Cyan

while ($restartCount -lt $maxRestarts) {
    $startTime = Get-Date
    $n = $restartCount + 1
    Write-Host '[dev-watch] Attempt' $n'/$maxRestarts' -ForegroundColor DarkGray

    & node node_modules/next/dist/bin/next dev -H 127.0.0.1 -p 3017
    $exitCode = $LASTEXITCODE

    $uptime = (Get-Date) - $startTime
    if ($uptime.TotalSeconds -lt $minUptime) {
        Write-Host '[dev-watch] Crashed fast, waiting 5s...' -ForegroundColor Yellow
        Start-Sleep -Seconds 5
    } else {
        Write-Host '[dev-watch] Exited, restarting in 2s...' -ForegroundColor Yellow
        Start-Sleep -Seconds 2
    }
    $restartCount++
}

Write-Host '[dev-watch] Max restarts reached.' -ForegroundColor Red