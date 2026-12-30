$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "..\ops\backup_integrity.ps1")

$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$backupScript = Join-Path $projectRoot "ops\backup_dataforge.ps1"
$restoreScript = Join-Path $projectRoot "ops\restore_dataforge.ps1"
$temporaryRoot = Join-Path ([IO.Path]::GetTempPath()) ("DataForge-Backup-Restore-E2E-" + [guid]::NewGuid().ToString("N"))
$testProject = Join-Path $temporaryRoot "project"
$backupDirectory = Join-Path $temporaryRoot "backups"

$currentInstance = Join-Path $testProject "instance"
$currentReports = Join-Path $testProject "reports"
New-Item -ItemType Directory -Force -Path (Join-Path $currentInstance "uploads") | Out-Null
New-Item -ItemType Directory -Force -Path $currentReports | Out-Null

try {
    Set-Content -LiteralPath (Join-Path $currentInstance "uploads\sample.csv") -Value (@("id,value", "1,original") -join [Environment]::NewLine) -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $currentReports "sample.html") -Value "<html>original report</html>" -Encoding UTF8

    # Exercise the actual operator backup command and confirm its ZIP + sidecar.
    & $backupScript -ProjectRoot $testProject -DestinationDirectory $backupDirectory -RetentionDays 30 -ConfirmApplicationStopped
    $archives = @(Get-ChildItem -LiteralPath $backupDirectory -File -Filter "DataForge-*.zip")
    if ($archives.Count -ne 1) {
        throw "Expected exactly one newly created backup archive; found $($archives.Count)."
    }
    $archive = $archives[0].FullName
    $checksumPath = "$archive.sha256"
    if (-not (Test-Path -LiteralPath $checksumPath -PathType Leaf)) {
        throw "The backup operator script did not create a SHA-256 sidecar."
    }
    $null = Test-DataForgeBackupChecksum -ArchivePath $archive -ChecksumPath $checksumPath

    # Change both live roots so restore has real prior state to preserve.
    Set-Content -LiteralPath (Join-Path $currentInstance "uploads\sample.csv") -Value (@("id,value", "2,changed") -join [Environment]::NewLine) -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $currentReports "sample.html") -Value "<html>changed report</html>" -Encoding UTF8

    # Exercise the actual restore command. It must restore both roots and keep
    # an independently verified pre-restore snapshot plus the previous dirs.
    & $restoreScript -ArchivePath $archive -ProjectRoot $testProject -SafetyBackupDirectory $backupDirectory -RequireChecksum -ConfirmApplicationStopped -ConfirmRestore

    $restoredCsv = Get-Content -LiteralPath (Join-Path $currentInstance "uploads\sample.csv") -Raw
    $restoredReport = Get-Content -LiteralPath (Join-Path $currentReports "sample.html") -Raw
    if ($restoredCsv -notmatch "1,original" -or $restoredReport -notmatch "original report") {
        throw "The restore command did not restore the original instance and report contents."
    }

    $oldInstance = @(Get-ChildItem -LiteralPath $testProject -Directory -Filter "instance.pre-restore-*")
    $oldReports = @(Get-ChildItem -LiteralPath $testProject -Directory -Filter "reports.pre-restore-*")
    if ($oldInstance.Count -ne 1 -or $oldReports.Count -ne 1) {
        throw "Restore did not retain both previous live directories."
    }
    if ((Get-Content -LiteralPath (Join-Path $oldInstance[0].FullName "uploads\sample.csv") -Raw) -notmatch "2,changed") {
        throw "The retained previous instance does not contain the pre-restore data."
    }
    if ((Get-Content -LiteralPath (Join-Path $oldReports[0].FullName "sample.html") -Raw) -notmatch "changed report") {
        throw "The retained previous reports directory does not contain the pre-restore report."
    }

    $safetyArchives = @(Get-ChildItem -LiteralPath $backupDirectory -File -Filter "DataForge-pre-restore-*.zip")
    if ($safetyArchives.Count -ne 1) {
        throw "Restore did not create exactly one pre-restore safety archive."
    }
    $safetyChecksum = "$($safetyArchives[0].FullName).sha256"
    $null = Test-DataForgeBackupChecksum -ArchivePath $safetyArchives[0].FullName -ChecksumPath $safetyChecksum
    $null = Assert-DataForgeBackupArchive -ArchivePath $safetyArchives[0].FullName

    # A failed checksum must stop before any live data is changed.
    $corruptArchive = Join-Path $backupDirectory "DataForge-corrupt.zip"
    Copy-Item -LiteralPath $archive -Destination $corruptArchive
    Add-Content -LiteralPath $corruptArchive -Value "deliberate corruption"
    $originalDigest = (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant()
    Set-Content -LiteralPath "$corruptArchive.sha256" -Value "$originalDigest *DataForge-corrupt.zip" -Encoding ASCII
    $rejected = $false
    try {
        & $restoreScript -ArchivePath $corruptArchive -ProjectRoot $testProject -SafetyBackupDirectory $backupDirectory -RequireChecksum -ConfirmApplicationStopped -ConfirmRestore
    }
    catch {
        $rejected = $true
    }
    if (-not $rejected) {
        throw "Restore accepted a corrupted archive with a mismatched checksum."
    }
    $stillRestoredCsv = Get-Content -LiteralPath (Join-Path $currentInstance "uploads\sample.csv") -Raw
    if ($stillRestoredCsv -notmatch "1,original") {
        throw "A rejected restore changed the live instance."
    }

    Write-Host "Backup/restore end-to-end validation passed: verified backup, two-root restore, safety snapshot, retained prior data and corrupt-archive rejection." -ForegroundColor Green
}
finally {
    if (Test-Path -LiteralPath $temporaryRoot) {
        Remove-Item -LiteralPath $temporaryRoot -Recurse -Force
    }
}
