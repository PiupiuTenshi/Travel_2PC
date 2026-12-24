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
$result = Invoke-TestEnd $tx.transactionId
Assert-TestState $result 'COMMITTED' 'END with two YES votes completes COMMIT'
Assert-TestEvent $tx.transactionId 'DECISION_COMMIT' 'Airline=YES;Hotel=YES'

