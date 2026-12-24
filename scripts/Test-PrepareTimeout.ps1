[CmdletBinding()]
param(
    [string]$CoordinatorUrl = 'http://localhost:5000',
    [string]$HotelUrl = 'http://localhost:5102',
    [string]$AirlineUrl = 'http://localhost:5101',
    [ValidateSet('Airline', 'Hotel')][string]$Participant = 'Hotel',
    [ValidateRange(2001, 10000)][int]$PrepareDelayMs = 3000
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_TestHttpHelpers.ps1')
$testCoordinator = $CoordinatorUrl.TrimEnd('/')
$testParticipants = @{ Airline = $AirlineUrl.TrimEnd('/'); Hotel = $HotelUrl.TrimEnd('/') }

Reset-TestSwitches
$target = $testParticipants[$Participant]
try {
    Invoke-TestPost "$target/dev/prepare-delay/$PrepareDelayMs" | Out-Null
    $tx = New-TestTransaction
Assert-TestState (Invoke-TestEnd $tx.transactionId) 'ABORTED' "END aborts when $Participant times out in PREPARE"
    Assert-TestEvent $tx.transactionId 'DECISION_ABORT' "$Participant=NO_RESPONSE"
}
finally {
    Invoke-TestPost "$target/dev/prepare-delay/0" | Out-Null
}

