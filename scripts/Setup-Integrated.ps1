# Build both Python environments and publish only binaries/assets into the local runtime.
[CmdletBinding()]
param([string]$Python = 'python', [switch]$SkipInstall)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location $root
try {
    foreach ($module in 'student2_resource_managers', 'student3_client_chaos') {
        $venv = Join-Path $module '.venv'
        $exe = Join-Path $venv 'Scripts/python.exe'
        if (!(Test-Path -LiteralPath $exe)) {
            if ($SkipInstall) { throw "Missing $exe. Run setup without -SkipInstall." }
            & $Python -m venv $venv
            if ($LASTEXITCODE) { throw "venv failed for $module" }
        }
        if (!$SkipInstall) {
            & $exe -m pip install -r (Join-Path $module 'requirements.txt')
            if ($LASTEXITCODE) { throw "pip failed for $module" }
        }
        & $exe -m pip check
        if ($LASTEXITCODE) { throw "Invalid dependencies in $module" }
        & $exe -c 'import fastapi, uvicorn, httpx, pytest'
        if ($LASTEXITCODE) { throw "Missing dependencies in $module" }
    }
    if (!$SkipInstall) {
        dotnet restore ./Travel2PC_Recovery_Demo.sln
        if ($LASTEXITCODE) { throw 'NuGet restore failed' }
    }
    # MSBuild may parse apostrophes in the checkout's publish path incorrectly.
    $out = Join-Path ([IO.Path]::GetTempPath()) ('2pc-publish-' + [guid]::NewGuid())
    dotnet publish ./Travel.Coordinator/Travel.Coordinator.csproj -c Release --no-restore -o $out
    if ($LASTEXITCODE) { throw 'Coordinator publish failed' }
    $dest = New-Item -ItemType Directory -Path './.travel2pc-local/coordinator' -Force
    Get-ChildItem -LiteralPath $out | Where-Object { $_.Name -ne 'data' } | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $dest.FullName -Recurse -Force
    }
    Write-Output "Coordinator ready in $($dest.FullName)"
} finally {
    Pop-Location
}
