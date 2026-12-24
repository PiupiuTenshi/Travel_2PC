[CmdletBinding()]
param(
    [string]$CoordinatorUrl = 'http://localhost:5000',
    [string]$HotelUrl = 'http://localhost:5102',
    [string]$AirlineUrl = 'http://localhost:5101',
    [ValidateSet('Airline', 'Hotel')][string]$Participant = 'Hotel',
    [ValidateSet('FAIL', 'APPLY_THEN_FAIL')][string]$CommitMode = 'APPLY_THEN_FAIL',
    [ValidateRange(1, 600)][int]$WaitSeconds = 25
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_TestHttpHelpers.ps1')
$testCoordinator = $CoordinatorUrl.TrimEnd('/')
$testParticipants = @{ Airline = $AirlineUrl.TrimEnd('/'); Hotel = $HotelUrl.TrimEnd('/') }

Reset-TestSwitches
$target = $testParticipants[$Participant]
try {
    Invoke-TestPost "$target/dev/commit/$CommitMode" | Out-Null
    $tx = New-TestTransaction
    $coordinatorTx = Invoke-TestEnd $tx.transactionId
    $mockTx = Invoke-RestMethod -Uri "$target/api/2pc/transactions/$($tx.transactionId)" -TimeoutSec 10
    $participantAck = if ($Participant -eq 'Airline') { $coordinatorTx.airlineAck } else { $coordinatorTx.hotelAck }
    Write-Host "Before retry ($CommitMode): Coordinator=$($coordinatorTx.status), $Participant=$($mockTx.status), ACK received=$participantAck"

Assert-TestState $coordinatorTx 'COMMIT_DECIDED' 'Coordinator keeps its decision while waiting for ACK'
    $expected = if ($CommitMode -eq 'APPLY_THEN_FAIL') { 'COMMITTED' } else { 'PREPARED' }
Assert-TestState $mockTx $expected "$Participant state matches $CommitMode before retry"
    if ($participantAck -ne $false) { throw "Expected ACK from $Participant to be missing." }
    Assert-TestEvent $tx.transactionId 'RETRY_SCHEDULED' -AllowRepeat
}
finally {
    Invoke-TestPost "$target/dev/commit/OK" | Out-Null
}
Write-Host 'After restoring OK, waiting for Coordinator to reach COMMITTED.'
Wait-TestState $tx.transactionId 'COMMITTED' $WaitSeconds 'RecoveryWorker completes COMMIT after the mock returns to OK'

