# Self-contained Student 1 checks. Uses temporary data and its own service ports.
[CmdletBinding()]
param(
    [ValidateRange(1024, 65000)][int]$BasePort = 16000,
    [ValidateSet('All', 'CrashDuringPrepare', 'RecoverCommit', 'RecoverAbort', 'RecoverActive', 'ProductionRoutes')]
    [string]$Scenario = 'All'
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$testRoot = Join-Path ([System.IO.Path]::GetTempPath()) ('travel2pc-student1-' + [guid]::NewGuid().ToString('N'))
$databasePath = Join-Path $testRoot 'coordinator/data/coordinator.db'
$coordUrl = "http://localhost:$BasePort"
$airlineUrl = 'http://localhost:' + ($BasePort + 1)
$hotelUrl = 'http://localhost:' + ($BasePort + 2)
$processes = [System.Collections.Generic.List[System.Diagnostics.Process]]::new()
$pendingEnd = $null
$savedEnvironment = @{}
foreach ($name in @('ASPNETCORE_ENVIRONMENT', 'Logging__EventLog__LogLevel__Default')) {
    $savedEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}

function Assert-Check([bool]$condition, [string]$message) {
    if (!$condition) { throw $message }
    Write-Host "PASS: $message" -ForegroundColor Green
}
function Post([string]$path) { Invoke-RestMethod -Method Post -Uri "$coordUrl$path" -TimeoutSec 15 }
function Read-Tx([string]$id) { Invoke-RestMethod -Uri "$coordUrl/api/transactions/$id" -TimeoutSec 10 }
function Wait-State([string]$id, [string]$status) {
    $deadline = (Get-Date).AddSeconds(35)
    do {
        $tx = Read-Tx $id
        if ($tx.status -eq $status) { return $tx }
        Start-Sleep -Milliseconds 250
    } while ((Get-Date) -lt $deadline)
    throw "Expected $status, got $($tx.status) for $id"
}
function Expect-Http([string]$path, [int]$status, [string]$method = 'Get', [string]$baseUrl = $coordUrl) {
    try { Invoke-WebRequest -Method $method -Uri "$baseUrl$path" -UseBasicParsing -TimeoutSec 10 | Out-Null }
    catch {
        if ($null -ne $_.Exception.Response -and [int]$_.Exception.Response.StatusCode -eq $status) {
            Write-Host "PASS: $method $path => HTTP $status" -ForegroundColor Green
            return
        }
        throw
    }
    throw "Expected HTTP $status for $path"
}
function Start-TestService([string]$folder, [string]$assembly, [int]$port, [string]$label) {
    $directory = Join-Path $testRoot $folder
    $arguments = @(('"' + (Join-Path $directory $assembly) + '"'), '--urls', "http://localhost:$port", '--contentRoot', ('"' + $directory + '"'), '--Participants:Airline', "$airlineUrl/", '--Participants:Hotel', "$hotelUrl/")
    $process = Start-Process -FilePath (Get-Command dotnet).Source -ArgumentList $arguments -WorkingDirectory $directory -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $testRoot "$label.stdout.log") -RedirectStandardError (Join-Path $testRoot "$label.stderr.log")
    $processes.Add($process)
    for ($attempt = 0; $attempt -lt 40; $attempt++) {
        if ($process.HasExited) { throw "$label exited; see $testRoot" }
        try {
            $path = if ($folder -eq 'participant') { '/dev/vote/YES' } else { '/health' }
            $method = if ($folder -eq 'participant') { 'Post' } else { 'Get' }
            Invoke-RestMethod -Method $method -Uri "http://localhost:$port$path" -TimeoutSec 2 | Out-Null
            return $process
        } catch {}
        Start-Sleep -Milliseconds 250
    }
    throw "$label did not become ready; see $testRoot"
}

try {
    foreach ($port in @($BasePort, ($BasePort + 1), ($BasePort + 2), ($BasePort + 3))) {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $port)
        try { $listener.Start() } finally { $listener.Stop() }
    }
    New-Item -ItemType Directory -Path $testRoot | Out-Null
    Write-Output "Test data and logs: $testRoot"
    # Keep limited Windows Event Log permissions out of protocol tests.
    $env:Logging__EventLog__LogLevel__Default = 'None'
    $projects = @('Travel.Coordinator')
    if ($Scenario -ne 'ProductionRoutes') { $projects += 'Travel.Participant.Mock' }
    foreach ($project in $projects) {
        $folder = if ($project -eq 'Travel.Coordinator') { 'coordinator' } else { 'participant' }
        dotnet publish (Join-Path $projectRoot "$project/$project.csproj") -c Release --no-restore --nologo -o (Join-Path $testRoot $folder)
        if ($LASTEXITCODE -ne 0) { throw "Publish failed: $project" }
    }
    if ($Scenario -ne 'ProductionRoutes') {
        $env:ASPNETCORE_ENVIRONMENT = 'Development'
        $airline = Start-TestService 'participant' 'Travel.Participant.Mock.dll' ($BasePort + 1) 'airline'
        $hotel = Start-TestService 'participant' 'Travel.Participant.Mock.dll' ($BasePort + 2) 'hotel'
        $coordinator = Start-TestService 'coordinator' 'Travel.Coordinator.dll' $BasePort 'coordinator'

        if ($Scenario -eq 'All') {
            $page = Invoke-WebRequest -Uri "$coordUrl/" -UseBasicParsing
            Assert-Check ($page.Content.Contains('Student 1')) 'Coordinator diagnostic page is available'
            Expect-Http '/dev/transactions/00000000-0000-0000-0000-000000000001/simulate-preparing' 404 'Post'
            $urls = @{ CoordinatorUrl = $coordUrl; HotelUrl = $hotelUrl; AirlineUrl = $airlineUrl }
            & (Join-Path $PSScriptRoot 'Smoke-Test.ps1') @urls
            foreach ($case in @('ClientAbort', 'RepeatEnd', 'RejectAbortAfterCommit', 'PrepareTimeout')) {
                & (Join-Path $PSScriptRoot "Test-$case.ps1") @urls
            }
        }

        Post '/dev/notifications/PAUSE' | Out-Null
        $recoveries = @{}
        if ($Scenario -in @('All', 'RecoverCommit')) {
            $commit = Post '/api/transactions'
            $decision = Post "/api/transactions/$($commit.transactionId)/end"
            Assert-Check ($decision.status -eq 'COMMIT_DECIDED' -and !$decision.hotelAck -and !$decision.airlineAck) "Before restart: COMMIT_DECIDED with no ACKs [id=$($commit.transactionId)]"
            $recoveries[$commit.transactionId] = 'COMMITTED'
        }
        if ($Scenario -in @('All', 'RecoverAbort')) {
            $abort = Post '/api/transactions'
            $decision = Post "/api/transactions/$($abort.transactionId)/abort"
            Assert-Check ($decision.status -eq 'ABORT_DECIDED' -and !$decision.hotelAck -and !$decision.airlineAck) "Before restart: ABORT_DECIDED with no ACKs [id=$($abort.transactionId)]"
            $recoveries[$abort.transactionId] = 'ABORTED'
        }
        if ($Scenario -in @('All', 'RecoverActive')) {
            $active = Post '/api/transactions'
            $expired = Post '/api/transactions'
            Post "/dev/transactions/$($expired.transactionId)/expire" | Out-Null
            Write-Host "Before restart: keeping ACTIVE [id=$($active.transactionId)], forced expiry [id=$($expired.transactionId)]"
            $recoveries[$expired.transactionId] = 'ABORTED'
        }
        if ($Scenario -in @('All', 'CrashDuringPrepare')) {
            # Observe PREPARING and a real mock vote before stopping Coordinator.
            Invoke-RestMethod -Method Post -Uri "$hotelUrl/dev/prepare-delay/10000" -TimeoutSec 10 | Out-Null
            $preparing = Post '/api/transactions'
            $pendingEnd = Start-Job -ArgumentList "$coordUrl/api/transactions/$($preparing.transactionId)/end" -ScriptBlock {
                param($url)
                Invoke-RestMethod -Method Post -Uri $url -TimeoutSec 15
            }
            $sawPrepared = $false
            $deadline = (Get-Date).AddSeconds(8)
            do {
                try {
                    if ((Read-Tx $preparing.transactionId).status -eq 'PREPARING') {
                        $participant = Invoke-RestMethod -Uri "$airlineUrl/api/2pc/transactions/$($preparing.transactionId)" -TimeoutSec 2
                        if ($participant.status -eq 'PREPARED') { $sawPrepared = $true; break }
                    }
                } catch {}
                Start-Sleep -Milliseconds 50
            } while ((Get-Date) -lt $deadline)
            Assert-Check $sawPrepared "Before crash: Coordinator is PREPARING and Airline is PREPARED [id=$($preparing.transactionId)]"
            $recoveries[$preparing.transactionId] = 'ABORTED'
        }

        Stop-Process -Id $coordinator.Id -Force
        $coordinator.WaitForExit()
        Invoke-RestMethod -Method Post -Uri "$hotelUrl/dev/prepare-delay/0" -TimeoutSec 10 | Out-Null
        $coordinator = Start-TestService 'coordinator' 'Travel.Coordinator.dll' $BasePort 'coordinator-restarted'

        foreach ($id in $recoveries.Keys) {
            $expected = $recoveries[$id]
            $finished = Wait-State $id $expected
            Assert-Check ($finished.airlineAck -and $finished.hotelAck) "After restart: reached $expected with both ACKs [id=$id]"
        }
        if ($Scenario -in @('All', 'RecoverActive')) {
            Assert-Check ((Read-Tx $active.transactionId).status -eq 'ACTIVE') "After restart: unexpired transaction stays ACTIVE [id=$($active.transactionId)]"
        }
        if ($Scenario -in @('All', 'CrashDuringPrepare')) {
            $logs = Invoke-RestMethod -Uri "$coordUrl/api/transactions/$($preparing.transactionId)/logs" -TimeoutSec 10
            Assert-Check ('DECISION_ABORT_STARTUP' -in $logs.eventType) "TransactionLogs contains DECISION_ABORT_STARTUP [id=$($preparing.transactionId)]"
        }
        if ($Scenario -in @('All', 'RecoverCommit')) {
            $logs = Invoke-RestMethod -Uri "$coordUrl/api/transactions/$($commit.transactionId)/logs" -TimeoutSec 10
            Assert-Check (@($logs | Where-Object { $_.eventType -like 'DECISION_ABORT*' }).Count -eq 0) "Recovery kept the saved COMMIT decision [id=$($commit.transactionId)]"
        }

        Stop-Process -Id $coordinator.Id -Force
        $coordinator.WaitForExit()
    }

    if ($Scenario -in @('All', 'ProductionRoutes')) {
        $env:ASPNETCORE_ENVIRONMENT = 'Production'
        $production = Start-TestService 'coordinator' 'Travel.Coordinator.dll' ($BasePort + 3) 'production'
        $productionUrl = 'http://localhost:' + ($BasePort + 3)
        foreach ($path in @('/', '/demo/', '/demo/app.js', '/dev/demo/state')) {
            Expect-Http $path 404 'Get' $productionUrl
        }
    }
    Write-Host "PASS: Coordinator suite $Scenario." -ForegroundColor Green
}
finally {
    if ($null -ne $pendingEnd) { Stop-Job $pendingEnd -ErrorAction SilentlyContinue; Remove-Job $pendingEnd -Force -ErrorAction SilentlyContinue }
    foreach ($process in $processes) { if (!$process.HasExited) { Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue } }
    foreach ($name in $savedEnvironment.Keys) { [Environment]::SetEnvironmentVariable($name, $savedEnvironment[$name], 'Process') }
    if (Test-Path -LiteralPath $databasePath -PathType Leaf) {
        Write-Host "SQLite database: $databasePath"
        Write-Host 'Tables to inspect: Transactions and TransactionLogs. Match Transactions.Id to TransactionLogs.TransactionId.'
    }
    if (Test-Path -LiteralPath $testRoot -PathType Container) {
        Write-Host "Process logs: $testRoot"
    }
}
