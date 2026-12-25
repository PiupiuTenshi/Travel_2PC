# Signal only the live runner in this checkout. Never kill unrelated processes by port.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$live = Join-Path $root 'student3_client_chaos/runtime/live'
$run = Get-ChildItem -LiteralPath $live -Directory -ErrorAction SilentlyContinue |
    Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'running') } |
    Sort-Object Name -Descending | Select-Object -First 1
if (!$run -or !(Test-Path -LiteralPath (Join-Path $run.FullName 'running'))) {
    Write-Output 'No active demo found.'
    return
}
New-Item -Path (Join-Path $run.FullName 'stop.request') -ItemType File -Force | Out-Null
$deadline = [datetime]::UtcNow.AddSeconds(30)
while (Test-Path -LiteralPath (Join-Path $run.FullName 'running')) {
    if ([datetime]::UtcNow -gt $deadline) { throw 'Stop timed out. Check the demo terminal.' }
    Start-Sleep -Milliseconds 300
}
Write-Output "Stopped demo $($run.Name)"
