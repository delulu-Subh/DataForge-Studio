[CmdletBinding()]
param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$DestinationDirectory = (Join-Path $env:USERPROFILE "DataForgeBackups"),
    [ValidateRange(1, 3650)]
    [int]$RetentionDays = 30,
    [switch]$ConfirmApplicationStopped
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "backup_integrity.ps1")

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
$DestinationDirectory = (Resolve-Path -LiteralPath $DestinationDirectory).Path
$destinationFullPath = [IO.Path]::GetFullPath($DestinationDirectory)
$projectRootFullPath = [IO.Path]::GetFullPath($ProjectRoot).TrimEnd([char]'\', [char]'/')
$projectRootPrefix = $projectRootFullPath + [IO.Path]::DirectorySeparatorChar
if (
    [string]::Equals(
        $destinationFullPath.TrimEnd([char]'\', [char]'/'),
        $projectRootFullPath,
        [StringComparison]::OrdinalIgnoreCase
    ) -or
    $destinationFullPath.StartsWith($projectRootPrefix, [StringComparison]::OrdinalIgnoreCase)
) {
    throw "Backup destination must be outside the project directory and source tree."
}

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$archiveName = "DataForge-$stamp.zip"
$archivePath = Join-Path $DestinationDirectory $archiveName
$partialArchivePath = "$archivePath.partial.zip"
$checksumPath = "$archivePath.sha256"
$stage = Join-Path ([IO.Path]::GetTempPath()) "DataForge-Backup-$stamp"
New-Item -ItemType Directory -Force -Path $stage | Out-Null
$published = $false

try {
    Copy-Item -LiteralPath $instancePath -Destination (Join-Path $stage "instance") -Recurse
    $reportsPath = Join-Path $ProjectRoot "reports"
    if (Test-Path -LiteralPath $reportsPath -PathType Container) {
        Copy-Item -LiteralPath $reportsPath -Destination (Join-Path $stage "reports") -Recurse
    }

    # Validate every staged SQLite database before creating the archive.
    # The application-stopped precondition gives this check a quiescent snapshot.
    $sqliteFiles = @(
        Get-ChildItem -LiteralPath (Join-Path $stage "instance") -File -Recurse |
        Where-Object { $_.Extension -match '^\.(sqlite|sqlite3|db)$' }
    )
    $sqliteIntegrityChecked = $false
    if ($sqliteFiles.Count -gt 0) {
        $pythonPath = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
        if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
            $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
            if ($pythonCommand) {
                $pythonPath = $pythonCommand.Source
            }
        }
        if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
            throw "SQLite files were found but no Python interpreter is available for PRAGMA quick_check."
        }

        $integrityScript = Join-Path $PSScriptRoot "..\scripts\check_sqlite_integrity.py"
        if (-not (Test-Path -LiteralPath $integrityScript -PathType Leaf)) {
            throw "SQLite integrity checker is missing: $integrityScript"
        }
        $databaseArguments = @($sqliteFiles | ForEach-Object { $_.FullName })
        & $pythonPath $integrityScript @databaseArguments
        if ($LASTEXITCODE -ne 0) {
            throw "A staged SQLite database failed PRAGMA quick_check. No backup archive was published."
        }
        $sqliteIntegrityChecked = $true
    }

    $manifest = [ordered]@{
        application = "DataForge Studio"
        format_version = 2
        created_utc = [DateTime]::UtcNow.ToString("o")
        source_project = $ProjectRoot
        includes = @("instance", "reports (when present)")
        integrity = "Read-only SQLite quick_check when databases exist; SHA-256 sidecar; ZIP member verification"
        sqlite_integrity_checked = [bool]$sqliteIntegrityChecked
        sqlite_database_count = [int]$sqliteFiles.Count
        note = "Application must be stopped during backup and restore."
    }
    $manifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $stage "backup-manifest.json") -Encoding UTF8

    Compress-Archive -Path (Join-Path $stage "*") -DestinationPath $partialArchivePath -CompressionLevel Optimal
    $verification = Assert-DataForgeBackupArchive -ArchivePath $partialArchivePath
    if ($verification.EntryCount -lt 2 -or $verification.ExpandedBytes -lt 1) {
        throw "The generated archive does not contain a non-empty instance backup."
    }

    # Publish only a ZIP whose paths, manifest and every compressed member passed validation.
    Move-Item -LiteralPath $partialArchivePath -Destination $archivePath
    Write-DataForgeBackupChecksum -ArchivePath $archivePath -ChecksumPath $checksumPath | Out-Null
    $null = Test-DataForgeBackupChecksum -ArchivePath $archivePath -ChecksumPath $checksumPath
    $published = $true

    # Retention runs only after the new archive and checksum are verified.
    $cutoff = [DateTime]::UtcNow.AddDays(-$RetentionDays)
    $expired = @(
        Get-ChildItem -LiteralPath $DestinationDirectory -File -Filter "DataForge-*.zip" |
        Where-Object {
            $_.LastWriteTimeUtc -lt $cutoff -and
            $_.FullName -ne $archivePath
        }
    )
    foreach ($oldArchive in $expired) {
        $oldChecksum = "$($oldArchive.FullName).sha256"
        Remove-Item -LiteralPath $oldArchive.FullName -Force
        if (Test-Path -LiteralPath $oldChecksum -PathType Leaf) {
            Remove-Item -LiteralPath $oldChecksum -Force
        }
    }

    Write-Output "Backup created and verified: $archivePath"
    Write-Output "SHA-256 checksum: $checksumPath"
    Write-Output "SQLite integrity checked: $sqliteIntegrityChecked ($($sqliteFiles.Count) database(s))"
    Write-Output "Verified entries: $($verification.EntryCount); expanded bytes: $($verification.ExpandedBytes)"
    Write-Output "Retention: $RetentionDays days; expired archives removed: $($expired.Count)"
}
finally {
    if (Test-Path -LiteralPath $stage) {
        Remove-Item -LiteralPath $stage -Recurse -Force
    }
    if (Test-Path -LiteralPath $partialArchivePath) {
        Remove-Item -LiteralPath $partialArchivePath -Force
    }
    if (-not $published) {
        if (Test-Path -LiteralPath $archivePath) {
            Remove-Item -LiteralPath $archivePath -Force
        }
        if (Test-Path -LiteralPath $checksumPath) {
            Remove-Item -LiteralPath $checksumPath -Force
        }
    }
}
