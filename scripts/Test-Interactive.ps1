[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'

function Read-TestChoice([string]$label, [string]$default, [string[]]$choices) {
    do {
        $value = ([string](Read-Host "$label [$default]")).Trim()
        if ($value -eq '') { $value = $default }
        if ($value -in $choices) { return $value }
        Write-Host ('Choose one of: ' + ($choices -join ', ')) -ForegroundColor Yellow
    } while ($true)
}

function Read-TestInteger([string]$label, [int]$default, [int]$min, [int]$max) {
    do {
        $value = ([string](Read-Host "$label [$default]")).Trim()
        if ($value -eq '') { return $default }
        $number = 0
        if ([int]::TryParse($value, [ref]$number) -and $number -ge $min -and $number -le $max) {
            return $number
        }
        Write-Host "Enter an integer between $min and $max." -ForegroundColor Yellow
    } while ($true)
}

$cases = @(
    @{ Script = 'Commit'; Description = 'Both participants vote YES' }
    @{ Script = 'VoteNo'; Description = 'A participant votes NO' }
    @{ Script = 'ActiveExpiry'; Description = 'ACTIVE expires and is aborted' }
    @{ Script = 'CommitRetry'; Description = 'COMMIT fails or ACK is lost, then retry' }
    @{ Script = 'ClientAbort'; Description = 'Client sends ABORT before COMMIT' }
    @{ Script = 'RepeatEnd'; Description = 'Repeat END on a committed transaction' }
    @{ Script = 'RejectAbortAfterCommit'; Description = 'Reject ABORT after COMMIT' }
    @{ Script = 'PrepareTimeout'; Description = 'A participant exceeds the PREPARE timeout' }
    @{ Script = 'CrashDuringPrepare'; Description = 'Crash during PREPARE and restart'; Isolated = $true }
    @{ Script = 'RecoverCommit'; Description = 'Restart with a saved COMMIT decision'; Isolated = $true }
    @{ Script = 'RecoverAbort'; Description = 'Restart with a saved ABORT decision'; Isolated = $true }
    @{ Script = 'RecoverActive'; Description = 'Restart with expired and unexpired ACTIVE'; Isolated = $true }
    @{ Script = 'ProductionRoutes'; Description = 'Check demo routes are hidden in Production'; Isolated = $true }
)

Write-Host 'Travel2PC test menu. Press Enter in a field to use its default.'
for ($i = 0; $i -lt $cases.Count; $i++) {
    $mode = if ($cases[$i].Isolated) { 'isolated' } else { 'running services' }
    Write-Host ('{0,2}. {1} ({2})' -f ($i + 1), $cases[$i].Description, $mode)
}
$choice = Read-TestInteger 'Case number (0 to exit)' 0 0 $cases.Count
if ($choice -eq 0) { return }

$selected = $cases[$choice - 1]
$options = @{}
if ($selected.Isolated) {
    Write-Host 'Using the default isolated test port range :16000-16003.'
}
else {
    Write-Host 'Using Coordinator :5000, Airline :5101, Hotel :5102.'
}
switch ($selected.Script) {
    'VoteNo' {
        $options.Participant = Read-TestChoice 'Participant' 'Hotel' @('Hotel', 'Airline')
    }
    'ActiveExpiry' {
        $options.WaitSeconds = Read-TestInteger 'WaitSeconds' 20 1 600
    }
    'CommitRetry' {
        $options.Participant = Read-TestChoice 'Participant' 'Hotel' @('Hotel', 'Airline')
        $options.CommitMode = Read-TestChoice 'CommitMode' 'APPLY_THEN_FAIL' @('APPLY_THEN_FAIL', 'FAIL')
        $options.WaitSeconds = Read-TestInteger 'WaitSeconds' 25 1 600
    }
    'PrepareTimeout' {
        $options.Participant = Read-TestChoice 'Participant' 'Hotel' @('Hotel', 'Airline')
        $options.PrepareDelayMs = Read-TestInteger 'PrepareDelayMs' 3000 2001 10000
    }
}

$scriptName = "Test-$($selected.Script).ps1"
Write-Host "Running $scriptName"
& (Join-Path $PSScriptRoot $scriptName) @options
