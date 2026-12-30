[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$ArchivePath,
    [string]$ProjectRoot = (Split-Path -Parent $PSScriptRoot),
    [string]$SafetyBackupDirectory = (Join-Path $env:USERPROFILE "DataForgeBackups"),
    [switch]$ConfirmApplicationStopped,
    [switch]$ConfirmRestore,
    [switch]$RequireChecksum
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "backup_integrity.ps1")
. (Join-Path $PSScriptRoot "restore_archive_validation.ps1")

if (-not $ConfirmApplicationStopped) {
    throw "Stop DataForge, then rerun with -ConfirmApplicationStopped."
}
if (-not $ConfirmRestore) {
    throw "Restore replaces the current instance directory. Review the archive, then rerun with -ConfirmRestore."
}

$ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
$ArchivePath = (Resolve-Path -LiteralPath $ArchivePath).Path
$rootPattern = [Regex]::Escape($ProjectRoot)
$pythonProcesses = Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'pythonw.exe'" -ErrorAction SilentlyContinue
$activeDataForge = @($pythonProcesses | Where-Object {
    $_.CommandLine -and $_.CommandLine -match $rootPattern -and
    $_.CommandLine -match '(run\.py|run_waitress\.py|wsgi)'
})
if ($activeDataForge.Count -gt 0) {
    throw "A Python process appears to be running this DataForge project. Stop it before restore."
}

Add-Type -AssemblyName System.IO.Compression.FileSystem

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$stage = Join-Path ([IO.Path]::GetTempPath()) "DataForge-Restore-$stamp"
New-Item -ItemType Directory -Force -Path $stage | Out-Null

$currentInstance = Join-Path $ProjectRoot "instance"
$currentReports = Join-Path $ProjectRoot "reports"
$oldInstance = Join-Path $ProjectRoot "instance.pre-restore-$stamp"
$oldReports = Join-Path $ProjectRoot "reports.pre-restore-$stamp"
$instanceMoved = $false
$reportsMoved = $false
$newInstanceInstalled = $false
$newReportsInstalled = $false

try {
    # Stage a private snapshot of the archive; validation and extraction use
    # these exact bytes, not the user-provided source path.
    $archiveSnapshot = Join-Path $stage "backup-snapshot.zip"
    $checksumPath = "$ArchivePath.sha256"
    $checksumDigest = $null
    if (Test-Path -LiteralPath $checksumPath -PathType Leaf) {
        $null = Test-DataForgeBackupChecksum -ArchivePath $ArchivePath -ChecksumPath $checksumPath
        $checksumLine = Get-Content -LiteralPath $checksumPath -TotalCount 1
        if ($checksumLine -notmatch '^\s*([0-9a-fA-F]{64})(?:\s+\*?.+)?\s*$') {
            throw "Backup checksum file has an invalid format."
        }
        $checksumDigest = $Matches[1].ToLowerInvariant()
    }
    elseif ($RequireChecksum) {
        throw "A SHA-256 sidecar is required. Expected: $checksumPath"
    }
    else {
        Write-Warning "No SHA-256 sidecar found. This legacy backup will be restored without external checksum verification."
    }

    Copy-Item -LiteralPath $ArchivePath -Destination $archiveSnapshot
    if ($checksumDigest) {
        $snapshotChecksumPath = Join-Path $stage "backup-snapshot.sha256"
        Set-Content -LiteralPath $snapshotChecksumPath -Value $checksumDigest -Encoding ASCII
        $null = Test-DataForgeBackupChecksum -ArchivePath $archiveSnapshot -ChecksumPath $snapshotChecksumPath
    }

    $archiveVerification = Assert-DataForgeBackupArchive -ArchivePath $archiveSnapshot
    Write-Output "Validated incoming archive entries: $($archiveVerification.EntryCount); expanded bytes: $($archiveVerification.ExpandedBytes)"

    # Re-open the same private staged snapshot through the shared path validator.
    $zip = [IO.Compression.ZipFile]::OpenRead($archiveSnapshot)
    try {
        $validatedEntries = @(Get-DataForgeValidatedArchiveEntries -Entries @($zip.Entries))
        if (-not ($validatedEntries | Where-Object { $_.Path -ieq "backup-manifest.json" -and -not $_.IsDirectory })) {
            throw "Archive is missing backup-manifest.json."
        }
    }
    finally {
        $zip.Dispose()
    }

    $extractPath = Join-Path $stage "extracted"
    New-Item -ItemType Directory -Force -Path $extractPath | Out-Null
    Expand-Archive -LiteralPath $archiveSnapshot -DestinationPath $extractPath -Force
    $restoredInstance = Join-Path $extractPath "instance"
    $restoredReports = Join-Path $extractPath "reports"
    if (-not (Test-Path -LiteralPath $restoredInstance -PathType Container)) {
        throw "Extracted archive is missing instance/. Existing project data was not changed."
    }

    # Create a complete pre-restore safety archive (instance plus reports)
    # before changing either live directory.
    New-Item -ItemType Directory -Force -Path $SafetyBackupDirectory | Out-Null
    $SafetyBackupDirectory = (Resolve-Path -LiteralPath $SafetyBackupDirectory).Path
    $safetyStage = Join-Path $stage "pre-restore"
    $safetyInstance = Join-Path $safetyStage "instance"
    New-Item -ItemType Directory -Force -Path $safetyInstance | Out-Null
    if (Test-Path -LiteralPath $currentInstance -PathType Container) {
        Remove-Item -LiteralPath $safetyInstance -Force
        Copy-Item -LiteralPath $currentInstance -Destination $safetyInstance -Recurse
    }
    else {
        Set-Content -LiteralPath (Join-Path $safetyInstance ".empty-instance") -Value "No prior instance directory existed." -Encoding ASCII
    }
    if (Test-Path -LiteralPath $currentReports -PathType Container) {
        Copy-Item -LiteralPath $currentReports -Destination (Join-Path $safetyStage "reports") -Recurse
    }

    $safetyManifest = [ordered]@{
        application = "DataForge Studio"
        format_version = 2
        created_utc = [DateTime]::UtcNow.ToString("o")
        source_project = $ProjectRoot
        includes = @("instance", "reports (when present)")
        purpose = "Automatic pre-restore safety snapshot"
    }
    $safetyManifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $safetyStage "backup-manifest.json") -Encoding UTF8
    $safetyArchive = Join-Path $SafetyBackupDirectory "DataForge-pre-restore-$stamp.zip"
    $safetyPartial = "$safetyArchive.partial.zip"
    $safetyChecksum = "$safetyArchive.sha256"
    $safetyPublished = $false
    try {
        Compress-Archive -Path (Join-Path $safetyStage "*") -DestinationPath $safetyPartial -CompressionLevel Optimal
        $safetyVerification = Assert-DataForgeBackupArchive -ArchivePath $safetyPartial
        if ($safetyVerification.ExpandedBytes -lt 1) {
            throw "The pre-restore safety archive is unexpectedly empty."
        }
        Move-Item -LiteralPath $safetyPartial -Destination $safetyArchive
        Write-DataForgeBackupChecksum -ArchivePath $safetyArchive -ChecksumPath $safetyChecksum | Out-Null
        $null = Test-DataForgeBackupChecksum -ArchivePath $safetyArchive -ChecksumPath $safetyChecksum
        $safetyPublished = $true
    }
    finally {
        if (-not $safetyPublished) {
            foreach ($partialPath in @($safetyPartial, $safetyArchive, $safetyChecksum, "$safetyChecksum.partial")) {
                if (Test-Path -LiteralPath $partialPath -PathType Leaf) {
                    Remove-Item -LiteralPath $partialPath -Force
                }
            }
        }
    }

    # Swap directories using same-volume renames. If either install step fails,
    # remove any newly installed directory and put both previous directories back.
    try {
        if (Test-Path -LiteralPath $currentInstance -PathType Container) {
            Move-Item -LiteralPath $currentInstance -Destination $oldInstance
            $instanceMoved = $true
        }
        if ((Test-Path -LiteralPath $restoredReports -PathType Container) -and
            (Test-Path -LiteralPath $currentReports -PathType Container)) {
            Move-Item -LiteralPath $currentReports -Destination $oldReports
            $reportsMoved = $true
        }

        Move-Item -LiteralPath $restoredInstance -Destination $currentInstance
        $newInstanceInstalled = $true

        if (Test-Path -LiteralPath $restoredReports -PathType Container) {
            Move-Item -LiteralPath $restoredReports -Destination $currentReports
            $newReportsInstalled = $true
        }
    }
    catch {
        if ($newReportsInstalled -and (Test-Path -LiteralPath $currentReports)) {
            Remove-Item -LiteralPath $currentReports -Recurse -Force
        }
        if ($reportsMoved -and (Test-Path -LiteralPath $oldReports -PathType Container)) {
            Move-Item -LiteralPath $oldReports -Destination $currentReports
        }
        if ($newInstanceInstalled -and (Test-Path -LiteralPath $currentInstance)) {
            Remove-Item -LiteralPath $currentInstance -Recurse -Force
        }
        if ($instanceMoved -and (Test-Path -LiteralPath $oldInstance -PathType Container)) {
            Move-Item -LiteralPath $oldInstance -Destination $currentInstance
        }
        throw
    }

    Write-Output "Restore completed. Verified incoming archive and pre-restore safety copy."
    Write-Output "Safety archive: $safetyArchive"
    Write-Output "Safety checksum: $safetyChecksum"
    if (Test-Path -LiteralPath $oldInstance) {
        Write-Output "Previous instance retained at: $oldInstance"
    }
    if (Test-Path -LiteralPath $oldReports) {
        Write-Output "Previous reports retained at: $oldReports"
    }
}
finally {
    if (Test-Path -LiteralPath $stage) {
        Remove-Item -LiteralPath $stage -Recurse -Force
    }
}
