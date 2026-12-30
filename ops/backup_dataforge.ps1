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

    # Verify every staged SQLite database before publishing an archive. The
    # application-stopped precondition above gives this check a quiescent copy.
    $sqliteFiles = @(
        Get-ChildItem -LiteralPath (Join-Path $stage "instance") -File -Recurse |
        Where-Object { $_.Extension -match '^\.(sqlite|sqlite3|db)
        application = "DataForge Studio"
        format_version = 2
        created_utc = [DateTime]::UtcNow.ToString("o")
        source_project = $ProjectRoot
        includes = @("instance", "reports (when present)")
        integrity = "SQLite PRAGMA quick_check when databases exist; SHA-256 sidecar; ZIP entries read and validated before publication"
        sqlite_integrity_checked = [bool]($sqliteFiles.Count -gt 0)
        sqlite_database_count = [int]$sqliteFiles.Count
        note = "Application must be stopped during backup and restore."
    }
    $manifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $stage "backup-manifest.json") -Encoding UTF8

    Compress-Archive -Path (Join-Path $stage "*") -DestinationPath $partialArchivePath -CompressionLevel Optimal
    $verification = Assert-DataForgeBackupArchive -ArchivePath $partialArchivePath
    if ($verification.EntryCount -lt 2 -or $verification.ExpandedBytes -lt 1) {
        throw "The generated archive does not contain a non-empty instance backup."
    }

    # Publish only a ZIP whose paths, manifest and every compressed member have passed validation.
    Move-Item -LiteralPath $partialArchivePath -Destination $archivePath
    Write-DataForgeBackupChecksum -ArchivePath $archivePath -ChecksumPath $checksumPath | Out-Null
    $null = Test-DataForgeBackupChecksum -ArchivePath $archivePath -ChecksumPath $checksumPath
    $published = $true

    # Retention is applied only after the new archive and checksum are verified.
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
 }
    )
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

        $integrityCode = @'
import sqlite3
import sys
from pathlib import Path

failed = False
for database_path in sys.argv[1:]:
    try:
        uri = Path(database_path).resolve().as_uri() + "?mode=ro"
        connection = sqlite3.connect(uri, uri=True, timeout=10)
        try:
            result = connection.execute("PRAGMA quick_check").fetchall()
        finally:
            connection.close()
        if len(result) != 1 or result[0][0] != "ok":
            failed = True
            print(f"FAIL: {database_path}: {result!r}")
        else:
            print(f"OK: {database_path}")
    except Exception as exc:
        failed = True
        print(f"FAIL: {database_path}: {exc}")
sys.exit(1 if failed else 0)
'@
        $databaseArguments = @($sqliteFiles | ForEach-Object { $_.FullName })
        & $pythonPath -c $integrityCode @databaseArguments
        if ($LASTEXITCODE -ne 0) {
            throw "A staged SQLite database failed PRAGMA quick_check. No backup archive was published."
        }
    }

    $manifest = [ordered]@{
        application = "DataForge Studio"
        format_version = 2
        created_utc = [DateTime]::UtcNow.ToString("o")
        source_project = $ProjectRoot
        includes = @("instance", "reports (when present)")
        integrity = "SHA-256 sidecar; ZIP entries read and validated before publication"
        note = "Application must be stopped during backup and restore."
    }
    $manifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $stage "backup-manifest.json") -Encoding UTF8

    Compress-Archive -Path (Join-Path $stage "*") -DestinationPath $partialArchivePath -CompressionLevel Optimal
    $verification = Assert-DataForgeBackupArchive -ArchivePath $partialArchivePath
    if ($verification.EntryCount -lt 2 -or $verification.ExpandedBytes -lt 1) {
        throw "The generated archive does not contain a non-empty instance backup."
    }

    # Publish only a ZIP whose paths, manifest and every compressed member have passed validation.
    Move-Item -LiteralPath $partialArchivePath -Destination $archivePath
    Write-DataForgeBackupChecksum -ArchivePath $archivePath -ChecksumPath $checksumPath | Out-Null
    $null = Test-DataForgeBackupChecksum -ArchivePath $archivePath -ChecksumPath $checksumPath
    $published = $true

    # Retention is applied only after the new archive and checksum are verified.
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
