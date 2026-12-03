Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Push-Location $repoRoot
try {
    $runningServices = @(& docker compose ps --status running --services)
    if ($LASTEXITCODE -ne 0) { throw "Could not inspect Docker Compose services." }
    $restartServices = @($runningServices | Where-Object { $_ -in @("api", "worker") })
    if ($restartServices.Count -gt 0) {
        & docker compose stop @restartServices
        if ($LASTEXITCODE -ne 0) { throw "Could not pause API and worker for a consistent snapshot." }
    }
    try {
        & docker compose --profile ops run --rm -T backup
        if ($LASTEXITCODE -ne 0) { throw "Backup container failed." }
    }
    finally {
        if ($restartServices.Count -gt 0) {
            & docker compose start @restartServices
            if ($LASTEXITCODE -ne 0) { throw "Backup finished, but the services did not restart." }
        }
    }
}
finally {
    Pop-Location
}
