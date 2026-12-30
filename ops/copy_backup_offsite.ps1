[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$ArchivePath,
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$RemotePath,
    [string]$RcloneCommand = "rclone",
    [switch]$ConfirmRemoteEncryptionAtRest
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "backup_integrity.ps1")

if (-not $ConfirmRemoteEncryptionAtRest) {
    throw "Confirm that the configured rclone remote uses encryption at rest or an rclone crypt remote, then rerun with -ConfirmRemoteEncryptionAtRest."
}
if ($RemotePath.Contains([char]13) -or $RemotePath.Contains([char]10) -or $RemotePath -notmatch "^[A-Za-z0-9][A-Za-z0-9_-]*:") {
    throw "RemotePath must use a configured rclone remote in the form remote:path, without line breaks."
}

$ArchivePath = (Resolve-Path -LiteralPath $ArchivePath).Path
if ([IO.Path]::GetExtension($ArchivePath) -ine ".zip") {
    throw "ArchivePath must point to a ZIP backup."
}
$ChecksumPath = "$ArchivePath.sha256"
if (-not (Test-Path -LiteralPath $ChecksumPath -PathType Leaf)) {
    throw "The local SHA-256 sidecar is missing: $ChecksumPath"
}

$null = Get-Command -Name $RcloneCommand -ErrorAction Stop
$null = Test-DataForgeBackupChecksum -ArchivePath $ArchivePath -ChecksumPath $ChecksumPath
$null = Assert-DataForgeBackupArchive -ArchivePath $ArchivePath
# Recheck the digest after archive validation so the upload is tied to the verified sidecar.
$null = Test-DataForgeBackupChecksum -ArchivePath $ArchivePath -ChecksumPath $ChecksumPath

$remoteDirectory = $RemotePath.TrimEnd([char]"/")
$archiveLeaf = [IO.Path]::GetFileName($ArchivePath)
if ($remoteDirectory.EndsWith(":")) {
    $RemoteArchivePath = "$remoteDirectory$archiveLeaf"
}
else {
    $RemoteArchivePath = "$remoteDirectory/$archiveLeaf"
}
$RemoteChecksumPath = "$RemoteArchivePath.sha256"

function Invoke-DataForgeRclone {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [string]$Operation,
        [Parameter(Mandatory = $true)]
        [string[]]$Arguments
    )

    & $script:RcloneCommand @Arguments
    $exitCode = $LASTEXITCODE
    if ($exitCode -ne 0) {
        throw "rclone failed while attempting to $Operation (exit code $exitCode)."
    }
}

$verificationDirectory = Join-Path ([IO.Path]::GetTempPath()) (
    "DataForge-Offsite-Verify-" + [guid]::NewGuid().ToString("N")
)
New-Item -ItemType Directory -Force -Path $verificationDirectory | Out-Null
$restoredArchive = Join-Path $verificationDirectory $archiveLeaf
$restoredChecksum = "$restoredArchive.sha256"
$commonArguments = @("--retries", "3", "--low-level-retries", "10")

try {
    Write-Output "Uploading verified backup archive to the configured encrypted remote..."
    Invoke-DataForgeRclone -Operation "upload the backup archive" -Arguments (
        @("copyto", "--immutable") + $commonArguments + @($ArchivePath, $RemoteArchivePath)
    )

    Write-Output "Uploading the matching SHA-256 sidecar..."
    Invoke-DataForgeRclone -Operation "upload the checksum sidecar" -Arguments (
        @("copyto", "--immutable") + $commonArguments + @($ChecksumPath, $RemoteChecksumPath)
    )

    Write-Output "Reading both remote objects back for independent verification..."
    Invoke-DataForgeRclone -Operation "read back the remote archive" -Arguments (
        @("copyto") + $commonArguments + @($RemoteArchivePath, $restoredArchive)
    )
    Invoke-DataForgeRclone -Operation "read back the remote checksum" -Arguments (
        @("copyto") + $commonArguments + @($RemoteChecksumPath, $restoredChecksum)
    )

    $null = Test-DataForgeBackupChecksum -ArchivePath $restoredArchive -ChecksumPath $restoredChecksum
    $verification = Assert-DataForgeBackupArchive -ArchivePath $restoredArchive
    Write-Output "Off-site backup transfer and read-back verification passed."
    Write-Output "Remote archive: $RemoteArchivePath"
    Write-Output "Remote checksum: $RemoteChecksumPath"
    Write-Output "Verified archive entries: $($verification.EntryCount)"
    Write-Output "Verified expanded bytes: $($verification.ExpandedBytes)"
}
finally {
    if (Test-Path -LiteralPath $verificationDirectory -PathType Container) {
        Remove-Item -LiteralPath $verificationDirectory -Recurse -Force
    }
}
