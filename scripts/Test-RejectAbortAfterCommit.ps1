[CmdletBinding()]
param(
    [string]$CoordinatorUrl = 'http://localhost:5000',
    [string]$HotelUrl = 'http://localhost:5102',
    [string]$AirlineUrl = 'http://localhost:5101'
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_TestHttpHelpers.ps1')
$testCoordinator = $CoordinatorUrl.TrimEnd('/')
$testParticipants = @{ Airline = $AirlineUrl.TrimEnd('/'); Hotel = $HotelUrl.TrimEnd('/') }

Reset-TestSwitches
$tx = New-TestTransaction
Assert-TestState (Invoke-TestEnd $tx.transactionId) 'COMMITTED' 'END completes COMMIT before the client attempts ABORT'
try {
    Invoke-TestAbort $tx.transactionId | Out-Null
    throw 'Expected HTTP 409 from ABORT.'
}
catch {
    if ($null -eq $_.Exception.Response -or [int]$_.Exception.Response.StatusCode -ne 409) { throw }
    Write-Host 'PASS: ABORT after COMMIT returned HTTP 409.' -ForegroundColor Green
}
Assert-TestState (Get-TestTransaction $tx.transactionId) 'COMMITTED' 'Status remains COMMITTED after rejected ABORT'

