[CmdletBinding()]
param(
    [string]$CoordinatorUrl = 'http://localhost:5000',
    [string]$HotelUrl = 'http://localhost:5102',
    [string]$AirlineUrl = 'http://localhost:5101',
    [ValidateRange(1, 600)][int]$WaitSeconds = 20
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_TestHttpHelpers.ps1')
$testCoordinator = $CoordinatorUrl.TrimEnd('/')
$testParticipants = @{ Airline = $AirlineUrl.TrimEnd('/'); Hotel = $HotelUrl.TrimEnd('/') }

Reset-TestSwitches
$tx = New-TestTransaction
Invoke-TestPost "$testCoordinator/dev/transactions/$($tx.transactionId)/expire" | Out-Null
Wait-TestState $tx.transactionId 'ABORTED' $WaitSeconds 'CleanupWorker aborts the expired ACTIVE transaction'
Assert-TestEvent $tx.transactionId 'DECISION_ABORT_EXPIRED'

