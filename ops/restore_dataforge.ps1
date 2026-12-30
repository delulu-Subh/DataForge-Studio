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

. (Join-Path $PSScriptRoot "restore_archive_validation.ps1")
Add-Type -AssemblyName System.IO.Compression.FileSystem

$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$stage = Join-Path ([IO.Path]::GetTempPath()) "DataForge-Restore-$stamp"
New-Item -ItemType Directory -Force -Path $stage | Out-Null

try {
    # Validate and extract the same staged archive snapshot. This prevents the
    # source archive changing between validation and extraction.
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
    Write-Output "Validated archive entries: $($archiveVerification.EntryCount); expanded bytes: $($archiveVerification.ExpandedBytes)"

    $zip = [IO.Compression.ZipFile]::OpenRead($archiveSnapshot)
    try {
        $entries = @($zip.Entries)
        $validatedEntries = @(Get-DataForgeValidatedArchiveEntries -Entries $entries)

        $manifestEntry = $null
        foreach ($record in $validatedEntries) {
            if ($record.Path -ieq 'backup-manifest.json' -and -not $record.IsDirectory) {
                $manifestEntry = $record.Entry
                break
            }
        }
        if ($null -eq $manifestEntry) {
            throw "Archive is missing backup-manifest.json; refusing an unverified restore."
        }

        $manifestStream = $manifestEntry.Open()
        try {
            $reader = New-Object System.IO.StreamReader($manifestStream)
            try {
                $manifestText = $reader.ReadToEnd()
            }
            finally {
                $reader.Dispose()
            }
        }
        finally {
            $manifestStream.Dispose()
        }

        try {
            $manifest = $manifestText | ConvertFrom-Json -ErrorAction Stop
        }
        catch {
            throw "backup-manifest.json is not valid JSON. Refusing to restore."
        }
        if ($manifest.application -ne "DataForge Studio" -or @($manifest.includes) -notcontains "instance") {
            throw "backup-manifest.json does not describe a DataForge Studio instance backup."
        }
    }
    finally {
        $zip.Dispose()
    }

    $extractPath = Join-Path $stage "extracted"
    New-Item -ItemType Directory -Force -Path $extractPath | Out-Null
    Expand-Archive -LiteralPath $archiveSnapshot -DestinationPath $extractPath -Force

    $restoredInstance = Join-Path $extractPath "instance"
    if (-not (Test-Path -LiteralPath $restoredInstance -PathType Container)) {
        throw "Extracted archive is missing instance/. Existing project data was not changed."
    }

    # Create a safety copy only after the incoming archive has passed all checks.
    New-Item -ItemType Directory -Force -Path $SafetyBackupDirectory | Out-Null
    $safetyArchive = Join-Path $SafetyBackupDirectory "DataForge-pre-restore-$stamp.zip"
    $currentInstance = Join-Path $ProjectRoot "instance"
    if (Test-Path -LiteralPath $currentInstance -PathType Container) {
        Compress-Archive -Path $currentInstance -DestinationPath $safetyArchive -CompressionLevel Optimal
    }

    $oldInstance = Join-Path $ProjectRoot "instance.pre-restore-$stamp"
    if (Test-Path -LiteralPath $currentInstance) {
        Move-Item -LiteralPath $currentInstance -Destination $oldInstance
    }
    try {
        Move-Item -LiteralPath $restoredInstance -Destination $currentInstance
    }
    catch {
        if ((Test-Path -LiteralPath $oldInstance) -and -not (Test-Path -LiteralPath $currentInstance)) {
            Move-Item -LiteralPath $oldInstance -Destination $currentInstance
        }
        throw
    }

    $restoredReports = Join-Path $extractPath "reports"
    if (Test-Path -LiteralPath $restoredReports -PathType Container) {
        $targetReports = Join-Path $ProjectRoot "reports"
        if (Test-Path -LiteralPath $targetReports) {
            $oldReports = Join-Path $ProjectRoot "reports.pre-restore-$stamp"
            Move-Item -LiteralPath $targetReports -Destination $oldReports
        }
        Move-Item -LiteralPath $restoredReports -Destination $targetReports
    }

    Write-Output "Restore completed. Safety archive: $safetyArchive"
    if (Test-Path -LiteralPath $oldInstance) {
        Write-Output "Previous instance retained at: $oldInstance"
    }
}
finally {
    if (Test-Path -LiteralPath $stage) {
        Remove-Item -LiteralPath $stage -Recurse -Force
    }
}
) {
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

    # Inspect every ZIP member before extraction. The same staged snapshot is
    # used for path checks, member-stream verification and extraction.
    $archiveVerification = Assert-DataForgeBackupArchive -ArchivePath $archiveSnapshot
    Write-Output "Validated archive entries: $($archiveVerification.EntryCount); expanded bytes: $($archiveVerification.ExpandedBytes)"

    $zip = [IO.Compression.ZipFile]::OpenRead($archiveSnapshot)
    try {
        $entries = @($zip.Entries)
        $validatedEntries = @(Get-DataForgeValidatedArchiveEntries -Entries $entries)

        $manifestEntry = $null
        foreach ($record in $validatedEntries) {
            if ($record.Path -ieq 'backup-manifest.json' -and -not $record.IsDirectory) {
                $manifestEntry = $record.Entry
                break
            }
        }
        if ($null -eq $manifestEntry) {
            throw "Archive is missing backup-manifest.json; refusing an unverified restore."
        }

        $manifestStream = $manifestEntry.Open()
        try {
            $reader = New-Object System.IO.StreamReader($manifestStream)
            try {
                $manifestText = $reader.ReadToEnd()
            }
            finally {
                $reader.Dispose()
            }
        }
        finally {
            $manifestStream.Dispose()
        }

        try {
            $manifest = $manifestText | ConvertFrom-Json -ErrorAction Stop
        }
        catch {
            throw "backup-manifest.json is not valid JSON. Refusing to restore."
        }
        if ($manifest.application -ne "DataForge Studio" -or @($manifest.includes) -notcontains "instance") {
            throw "backup-manifest.json does not describe a DataForge Studio instance backup."
        }
    }
    finally {
        $zip.Dispose()
    }

    $extractPath = Join-Path $stage "extracted"
    New-Item -ItemType Directory -Force -Path $extractPath | Out-Null
    Expand-Archive -LiteralPath $archiveSnapshot -DestinationPath $extractPath -Force

    $restoredInstance = Join-Path $extractPath "instance"
    if (-not (Test-Path -LiteralPath $restoredInstance -PathType Container)) {
        throw "Extracted archive is missing instance/. Existing project data was not changed."
    }

    # Create a safety copy only after the incoming archive has passed all checks.
    New-Item -ItemType Directory -Force -Path $SafetyBackupDirectory | Out-Null
    $safetyArchive = Join-Path $SafetyBackupDirectory "DataForge-pre-restore-$stamp.zip"
    $currentInstance = Join-Path $ProjectRoot "instance"
    if (Test-Path -LiteralPath $currentInstance -PathType Container) {
        Compress-Archive -Path $currentInstance -DestinationPath $safetyArchive -CompressionLevel Optimal
    }

    $oldInstance = Join-Path $ProjectRoot "instance.pre-restore-$stamp"
    if (Test-Path -LiteralPath $currentInstance) {
        Move-Item -LiteralPath $currentInstance -Destination $oldInstance
    }
    try {
        Move-Item -LiteralPath $restoredInstance -Destination $currentInstance
    }
    catch {
        if ((Test-Path -LiteralPath $oldInstance) -and -not (Test-Path -LiteralPath $currentInstance)) {
            Move-Item -LiteralPath $oldInstance -Destination $currentInstance
        }
        throw
    }

    $restoredReports = Join-Path $extractPath "reports"
    if (Test-Path -LiteralPath $restoredReports -PathType Container) {
        $targetReports = Join-Path $ProjectRoot "reports"
        if (Test-Path -LiteralPath $targetReports) {
            $oldReports = Join-Path $ProjectRoot "reports.pre-restore-$stamp"
            Move-Item -LiteralPath $targetReports -Destination $oldReports
        }
        Move-Item -LiteralPath $restoredReports -Destination $targetReports
    }

    Write-Output "Restore completed. Safety archive: $safetyArchive"
    if (Test-Path -LiteralPath $oldInstance) {
        Write-Output "Previous instance retained at: $oldInstance"
    }
}
finally {
    if (Test-Path -LiteralPath $stage) {
        Remove-Item -LiteralPath $stage -Recurse -Force
    }
}
