# Run after starting Coordinator, Airline and Hotel in Development.
[CmdletBinding()]
param(
    [string]$CoordinatorUrl = 'http://localhost:5000',
    [string]$HotelUrl = 'http://localhost:5102',
    [string]$AirlineUrl = 'http://localhost:5101'
)

$ErrorActionPreference = 'Stop'
foreach ($case in @('Commit', 'VoteNo', 'ActiveExpiry', 'CommitRetry')) {
    Write-Host "Running Test-$case.ps1"
    & (Join-Path $PSScriptRoot "Test-$case.ps1") @PSBoundParameters
}
Write-Host 'ALL SMOKE TESTS PASSED.' -ForegroundColor Green
