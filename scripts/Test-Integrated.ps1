[CmdletBinding()]
param([string[]]$Cases = @('all'), [switch]$Mock, [ValidateRange(1,100)][int]$Repeat = 1)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$oldProxy = $env:NO_PROXY
Push-Location (Join-Path $root 'student3_client_chaos')
try {
    $env:NO_PROXY = '127.0.0.1,localhost'
    $config = 'config/merged-chaos.json'
    if ($Mock) {
        $config = 'config/mock.json'
    } elseif (!(Test-Path -LiteralPath '../.travel2pc-local/coordinator/Travel.Coordinator.dll')) {
        throw 'Run ./scripts/Setup-Integrated.ps1 first.'
    }
    & ./.venv/Scripts/python.exe -u -m scenarios run @Cases --config $config --repeat $Repeat
    if ($LASTEXITCODE) { throw "Scenario runner failed ($LASTEXITCODE). See the report above." }
} finally {
    $env:NO_PROXY = $oldProxy
    Pop-Location
}
