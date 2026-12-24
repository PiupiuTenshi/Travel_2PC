# Shared helpers for HTTP cases. Dot-source from a case script.
function Invoke-TestPost([string]$url) {
    Invoke-RestMethod -Method Post -Uri $url -TimeoutSec 15
}

function Reset-TestSwitches {
    Invoke-TestPost "$testCoordinator/dev/notifications/RESUME" | Out-Null
    foreach ($url in $testParticipants.Values) {
        Invoke-TestPost "$url/dev/vote/YES" | Out-Null
        Invoke-TestPost "$url/dev/commit/OK" | Out-Null
        Invoke-TestPost "$url/dev/prepare-delay/0" | Out-Null
    }
}

function New-TestTransaction {
    $tx = Invoke-TestPost "$testCoordinator/api/transactions"
    Assert-TestState $tx 'ACTIVE' 'BEGIN creates an active transaction'
    return $tx
}

function Invoke-TestEnd([string]$id) { Invoke-TestPost "$testCoordinator/api/transactions/$id/end" }
function Invoke-TestAbort([string]$id) { Invoke-TestPost "$testCoordinator/api/transactions/$id/abort" }
function Get-TestTransaction([string]$id) {
    Invoke-RestMethod -Uri "$testCoordinator/api/transactions/$id" -TimeoutSec 10
}

function Assert-TestState([object]$tx, [string]$expected, [string]$check) {
    if ($tx.status -ne $expected) {
        throw "${check} failed. Expected $expected, received $($tx.status) for $($tx.transactionId)"
    }
    Write-Host "PASS: $check [status=$expected, id=$($tx.transactionId)]" -ForegroundColor Green
}

function Assert-TestEvent([string]$id, [string]$eventType, [string]$details = '', [switch]$AllowRepeat) {
    $logs = Invoke-RestMethod -Uri "$testCoordinator/api/transactions/$id/logs" -TimeoutSec 10
    $matching = @($logs | Where-Object {
        $_.eventType -eq $eventType -and (
            $details -eq '' -or $_.details -eq $details -or ($_.details -split ';') -contains $details
        )
    })
    if ($matching.Count -eq 0 -or (!$AllowRepeat -and $matching.Count -ne 1)) {
        throw "Unexpected count for $eventType with '$details' on $id. Found $($matching.Count)."
    }
    $detail = if ($matching[0].details) { " - $($matching[0].details)" } else { '' }
    Write-Host "PASS: TransactionLogs contains $eventType [id=$id]$detail" -ForegroundColor Green
}

function Wait-TestState([string]$id, [string]$expected, [int]$timeoutSec, [string]$check) {
    $deadline = (Get-Date).AddSeconds($timeoutSec)
    do {
        $tx = Get-TestTransaction $id
        if ($tx.status -eq $expected) { Assert-TestState $tx $expected $check; return }
        Start-Sleep -Milliseconds 500
    } while ((Get-Date) -lt $deadline)
    throw "${check} timed out. Expected $expected on $id. Last status: $($tx.status)."
}
