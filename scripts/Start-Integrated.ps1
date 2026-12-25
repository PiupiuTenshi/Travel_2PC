[CmdletBinding()]
param([switch]$Chaos)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$oldProxy = $env:NO_PROXY
Push-Location (Join-Path $root 'student3_client_chaos')
try {
    if (!(Test-Path -LiteralPath '../.travel2pc-local/coordinator/Travel.Coordinator.dll')) {
        throw 'Run ./scripts/Setup-Integrated.ps1 first.'
    }
    $env:NO_PROXY = '127.0.0.1,localhost'
    $options = @()
    if (!$Chaos) { $options += '--direct' }
    & ./.venv/Scripts/python.exe -u -m scenarios up --config config/merged-chaos.json @options
    if ($LASTEXITCODE -notin 0,130) { throw "Demo exited with code $LASTEXITCODE" }
} finally {
    $env:NO_PROXY = $oldProxy
    Pop-Location
}
