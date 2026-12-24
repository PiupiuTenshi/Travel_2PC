[CmdletBinding()]
param([ValidateRange(1024, 65000)][int]$BasePort = 16000)

$ErrorActionPreference = 'Stop'
& (Join-Path $PSScriptRoot 'Test-Coordinator.ps1') -BasePort $BasePort -Scenario CrashDuringPrepare

