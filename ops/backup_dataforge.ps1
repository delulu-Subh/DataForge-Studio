[CmdletBinding()]
param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$DestinationDirectory = (Join-Path $env:USERPROFILE "DataForgeBackups"),
    [switch]$ConfirmApplicationStopped
)

$ErrorActionPreference = "Stop"

if (-not $ConfirmApplicationStopped) {
    throw "Stop DataForge, then rerun with -ConfirmApplicationStopped."
}

$ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
$rootPattern = [Regex]::Escape($ProjectRoot)
$pythonProcesses = Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" -ErrorAction SilentlyContinue
$activeDataForge = @($pythonProcesses | Where-Object {
    $_.CommandLine -and $_.CommandLine -match $rootPattern -and
    $_.CommandLine -match '(run\.py|run_waitress\.py|wsgi)'
})
if ($activeDataForge.Count -gt 0) {
    throw "A Python process appears to be running this DataForge project. Stop it before backup."
}

$instancePath = Join-Path $ProjectRoot "instance"
if (-not (Test-Path -LiteralPath $instancePath -PathType Container)) {
    throw "The instance directory was not found: $instancePath"
}

New-Item -ItemType Directory -Force -Path $DestinationDirectory | Out-Null
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$archivePath = Join-Path $DestinationDirectory "DataForge-$stamp.zip"
$stage = Join-Path ([IO.Path]::GetTempPath()) "DataForge-Backup-$stamp"
New-Item -ItemType Directory -Force -Path $stage | Out-Null

try {
    Copy-Item -LiteralPath $instancePath -Destination (Join-Path $stage "instance") -Recurse
    $reportsPath = Join-Path $ProjectRoot "reports"
    if (Test-Path -LiteralPath $reportsPath -PathType Container) {
        Copy-Item -LiteralPath $reportsPath -Destination (Join-Path $stage "reports") -Recurse
    }

    $manifest = [ordered]@{
        application = "DataForge Studio"
        created_utc = [DateTime]::UtcNow.ToString("o")
        source_project = $ProjectRoot
        includes = @("instance", "reports (when present)")
        note = "Application must be stopped during backup and restore."
    }
    $manifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $stage "backup-manifest.json") -Encoding UTF8
    Compress-Archive -Path (Join-Path $stage "*") -DestinationPath $archivePath -CompressionLevel Optimal
    Write-Output "Backup created: $archivePath"
}
finally {
    if (Test-Path -LiteralPath $stage) {
        Remove-Item -LiteralPath $stage -Recurse -Force
    }
}
