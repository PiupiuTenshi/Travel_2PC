[CmdletBinding()]
param(
    [string]$CoordinatorUrl = 'http://localhost:5000',
    [string]$HotelUrl = 'http://localhost:5102',
    [string]$AirlineUrl = 'http://localhost:5101',
    [ValidateSet('Airline', 'Hotel')][string]$Participant = 'Hotel'
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_TestHttpHelpers.ps1')
$testCoordinator = $CoordinatorUrl.TrimEnd('/')
$testParticipants = @{ Airline = $AirlineUrl.TrimEnd('/'); Hotel = $HotelUrl.TrimEnd('/') }

Reset-TestSwitches
$target = $testParticipants[$Participant]
try {
    Invoke-TestPost "$target/dev/vote/NO" | Out-Null
    $tx = New-TestTransaction
Assert-TestState (Invoke-TestEnd $tx.transactionId) 'ABORTED' "END aborts when $Participant votes NO"
    Assert-TestEvent $tx.transactionId 'DECISION_ABORT' "$Participant=NO"
}
finally {
    Invoke-TestPost "$target/dev/vote/YES" | Out-Null
}

