param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^aw-backup-[A-Za-z0-9TZ_-]+$')]
    [string]$BackupName
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Push-Location $repoRoot
try {
    & docker compose --profile ops run --rm -T backup /scripts/restore-drill.sh $BackupName
    if ($LASTEXITCODE -ne 0) { throw "Restore drill failed." }
}
finally {
    Pop-Location
}
