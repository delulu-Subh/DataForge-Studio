[CmdletBinding()]
param(
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$DestinationDirectory = (Join-Path $env:USERPROFILE "DataForgeBackups"),
    [int]$RetentionDays = 30,
    [switch]$ConfirmApplicationStopped
)

$ErrorActionPreference = "Stop"

if (-not $ConfirmApplicationStopped) {
    throw "Stop DataForge, then rerun with -ConfirmApplicationStopped."
}
if ($RetentionDays -lt 0) {
    throw "RetentionDays must be zero (disable pruning) or a positive number of days."
}

$ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
$DestinationFullPath = [IO.Path]::GetFullPath($DestinationDirectory)
$projectRootPrefix = $ProjectRoot.TrimEnd([char]'\', [char]'/') + [IO.Path]::DirectorySeparatorChar
if (
    [string]::Equals($DestinationFullPath.TrimEnd([char]'\', [char]'/'), $ProjectRoot, [StringComparison]::OrdinalIgnoreCase) -or
    $DestinationFullPath.StartsWith($projectRootPrefix, [StringComparison]::OrdinalIgnoreCase)
) {
    throw "Backup destination must be outside the project directory. A backup inside the source tree risks recursive copying and loss during restore."
}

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

New-Item -ItemType Directory -Force -Path $DestinationFullPath | Out-Null
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$archivePath = Join-Path $DestinationFullPath "DataForge-$stamp.zip"
$partialArchivePath = "$archivePath.partial"
$checksumPath = "$archivePath.sha256"
$stage = Join-Path ([IO.Path]::GetTempPath()) "DataForge-Backup-$stamp"
$integrityScript = Join-Path ([IO.Path]::GetTempPath()) "dataforge_sqlite_check_$stamp.py"
$archivePublished = $false

. (Join-Path $PSScriptRoot "backup_integrity.ps1")

try {
    New-Item -ItemType Directory -Force -Path $stage | Out-Null
    Copy-Item -LiteralPath $instancePath -Destination (Join-Path $stage "instance") -Recurse

    $reportsPath = Join-Path $ProjectRoot "reports"
    if (Test-Path -LiteralPath $reportsPath -PathType Container) {
        Copy-Item -LiteralPath $reportsPath -Destination (Join-Path $stage "reports") -Recurse
    }

    # Validate every SQLite database in the staged snapshot before archiving.
    # The application is stopped above, so the instance and filesystem snapshot
    # represent one quiescent application state.
    $sqliteFiles = @(
        Get-ChildItem -LiteralPath (Join-Path $stage "instance") -File -Recurse |
        Where-Object { $_.Extension -match '^\.(sqlite|sqlite3|db)$' }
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

failed = False
for database_path in sys.argv[1:]:
    try:
        uri = "file:" + database_path.replace("\\", "/") + "?mode=ro"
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
        Set-Content -LiteralPath $integrityScript -Value $integrityCode -Encoding UTF8
        $databaseArguments = @($sqliteFiles | ForEach-Object { $_.FullName })
        & $pythonPath $integrityScript @databaseArguments
        if ($LASTEXITCODE -ne 0) {
            throw "A staged SQLite database failed PRAGMA quick_check. No backup archive was published."
        }
    }

    $manifest = [ordered]@{
        application = "DataForge Studio"
        schema_version = 1
        created_utc = [DateTime]::UtcNow.ToString("o")
        source_project = $ProjectRoot
        includes = @("instance", "reports (when present)")
        sqlite_integrity_checked = [bool]($sqliteFiles.Count -gt 0)
        sqlite_database_count = [int]$sqliteFiles.Count
        note = "Application must be stopped during backup and restore. Verify the SHA-256 sidecar before restore."
    }
    $manifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $stage "backup-manifest.json") -Encoding UTF8

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::CreateFromDirectory(
        $stage,
        $partialArchivePath,
        [IO.Compression.CompressionLevel]::Optimal,
        $false
    )

    $archiveInspection = Assert-DataForgeBackupArchive -ArchivePath $partialArchivePath
    if ($archiveInspection.EntryCount -lt 2) {
        throw "Backup archive did not contain the expected instance and manifest entries."
    }

    # Publish the verified archive by same-volume rename, then write its SHA-256
    # sidecar atomically. If sidecar creation fails, remove the incomplete pair.
    Move-Item -LiteralPath $partialArchivePath -Destination $archivePath
    $archivePublished = $true
    Write-DataForgeBackupChecksum -ArchivePath $archivePath -ChecksumPath $checksumPath | Out-Null

    Write-Output "Backup created and verified: $archivePath"
    Write-Output "SHA-256 sidecar: $checksumPath"
    Write-Output "Archive entries: $($archiveInspection.EntryCount); expanded bytes: $($archiveInspection.ExpandedBytes)"

    if ($RetentionDays -gt 0) {
        $cutoff = [DateTime]::UtcNow.AddDays(-$RetentionDays)
        $expired = @(
            Get-ChildItem -LiteralPath $DestinationFullPath -File |
            Where-Object {
                $_.Name -match '^DataForge-\d{8}-\d{6}\.zip$' -and
                $_.LastWriteTimeUtc -lt $cutoff
            }
        )
        foreach ($oldArchive in $expired) {
            Remove-Item -LiteralPath $oldArchive.FullName -Force
            $oldChecksum = "$($oldArchive.FullName).sha256"
            if (Test-Path -LiteralPath $oldChecksum -PathType Leaf) {
                Remove-Item -LiteralPath $oldChecksum -Force
            }
        }
        Write-Output "Retention pruning removed $($expired.Count) backup(s) older than $RetentionDays day(s)."
    }
}
catch {
    if ($archivePublished -and (Test-Path -LiteralPath $archivePath -PathType Leaf)) {
        Remove-Item -LiteralPath $archivePath -Force -ErrorAction SilentlyContinue
    }
    if (Test-Path -LiteralPath $checksumPath -PathType Leaf) {
        Remove-Item -LiteralPath $checksumPath -Force -ErrorAction SilentlyContinue
    }
    throw
}
finally {
    foreach ($temporaryPath in @($stage, $partialArchivePath, $integrityScript, "$checksumPath.partial")) {
        if (Test-Path -LiteralPath $temporaryPath) {
            Remove-Item -LiteralPath $temporaryPath -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}
