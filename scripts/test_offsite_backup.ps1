$ErrorActionPreference = "Stop"

if (Get-Command dataforge-test-rclone -ErrorAction SilentlyContinue) {
    throw "The off-site backup test mock command already exists; refusing to overwrite it."
}

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
. (Join-Path $ProjectRoot "ops\backup_integrity.ps1")
$temporaryRoot = Join-Path ([IO.Path]::GetTempPath()) ("DataForge-Offsite-Test-" + [guid]::NewGuid().ToString("N"))
$sourceRoot = Join-Path $temporaryRoot "source"
$remoteRoot = Join-Path $temporaryRoot "remote"
$archive = Join-Path $temporaryRoot "DataForge-test.zip"
$remoteArchive = Join-Path (Join-Path $remoteRoot "offsite\dataforge") "DataForge-test.zip"
$remoteChecksum = "$remoteArchive.sha256"
$originalFakeRoot = $env:DATAFORGE_FAKE_RCLONE_ROOT
$originalFakeCalls = $env:DATAFORGE_FAKE_RCLONE_CALLS
$originalLastExitCode = $global:LASTEXITCODE

function New-TestBackupArchive {
    param([Parameter(Mandatory = $true)][string]$Payload)

    if (Test-Path -LiteralPath $sourceRoot) {
        Remove-Item -LiteralPath $sourceRoot -Recurse -Force
    }
    New-Item -ItemType Directory -Force -Path (Join-Path $sourceRoot "instance") | Out-Null
    Set-Content -LiteralPath (Join-Path $sourceRoot "instance\sample.txt") -Value $Payload -Encoding UTF8
    $manifest = [ordered]@{
        application = "DataForge Studio"
        format_version = 2
        created_utc = [DateTime]::UtcNow.ToString("o")
        includes = @("instance")
    }
    $manifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $sourceRoot "backup-manifest.json") -Encoding UTF8
    if (Test-Path -LiteralPath $archive) { Remove-Item -LiteralPath $archive -Force }
    if (Test-Path -LiteralPath "$archive.sha256") { Remove-Item -LiteralPath "$archive.sha256" -Force }
    Compress-Archive -Path (Join-Path $sourceRoot "*") -DestinationPath $archive -CompressionLevel Optimal
    Write-DataForgeBackupChecksum -ArchivePath $archive -ChecksumPath "$archive.sha256" | Out-Null
}

function global:dataforge-test-rclone {
    $call = @($args)
    if ($call.Count -lt 3 -or $call[0] -ne "copyto") {
        $global:LASTEXITCODE = 2
        return
    }

    $source = [string]$call[$call.Count - 2]
    $destination = [string]$call[$call.Count - 1]
    $fakeRoot = $env:DATAFORGE_FAKE_RCLONE_ROOT

    if ($source.StartsWith("fake:")) {
        $relative = $source.Substring(5).Replace("/", [IO.Path]::DirectorySeparatorChar)
        $source = Join-Path $fakeRoot $relative
    }
    if ($destination.StartsWith("fake:")) {
        $relative = $destination.Substring(5).Replace("/", [IO.Path]::DirectorySeparatorChar)
        $destination = Join-Path $fakeRoot $relative
    }

    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
        $global:LASTEXITCODE = 3
        return
    }

    if (Test-Path -LiteralPath $destination -PathType Leaf) {
        $existingHash = (Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash
        $incomingHash = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash
        if ($existingHash -ne $incomingHash) {
            $global:LASTEXITCODE = 4
            return
        }
        $global:LASTEXITCODE = 0
        return
    }

    $parent = Split-Path -Parent $destination
    if (-not (Test-Path -LiteralPath $parent -PathType Container)) {
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }
    Copy-Item -LiteralPath $source -Destination $destination | Out-Null
    $global:LASTEXITCODE = 0
    $env:DATAFORGE_FAKE_RCLONE_CALLS = [string]([int]$env:DATAFORGE_FAKE_RCLONE_CALLS + 1)
}

try {
    New-Item -ItemType Directory -Force -Path $temporaryRoot, $remoteRoot | Out-Null
    $env:DATAFORGE_FAKE_RCLONE_ROOT = $remoteRoot
    $env:DATAFORGE_FAKE_RCLONE_CALLS = "0"
    New-TestBackupArchive -Payload "original-backup-state"

    $offsiteScript = Join-Path $ProjectRoot "ops\copy_backup_offsite.ps1"

    # Encryption confirmation is mandatory and must fail before a remote command runs.
    $rejected = $false
    try {
        & $offsiteScript -ArchivePath $archive -RemotePath "fake:offsite/dataforge" -RcloneCommand "dataforge-test-rclone"
    }
    catch {
        $rejected = $_.Exception.Message -match "Confirm that the configured rclone remote"
        if (-not $rejected) { throw }
    }
    if (-not $rejected -or [int]$env:DATAFORGE_FAKE_RCLONE_CALLS -ne 0) {
        throw "The transfer did not require encryption-at-rest confirmation before remote access."
    }

    & $offsiteScript -ArchivePath $archive -RemotePath "fake:offsite/dataforge" -RcloneCommand "dataforge-test-rclone" -ConfirmRemoteEncryptionAtRest

    if (-not (Test-Path -LiteralPath $remoteArchive -PathType Leaf)) {
        throw "The backup archive was not copied to the remote test target."
    }
    if (-not (Test-Path -LiteralPath $remoteChecksum -PathType Leaf)) {
        throw "The checksum sidecar was not copied to the remote test target."
    }
    if (-not (Test-DataForgeBackupChecksum -ArchivePath $remoteArchive -ChecksumPath $remoteChecksum)) {
        throw "The remote test archive did not pass checksum verification."
    }
    if ([int]$env:DATAFORGE_FAKE_RCLONE_CALLS -ne 4) {
        throw "Expected two uploads and two read-back operations."
    }

    # A different archive with the same name must not replace the existing remote object.
    $originalRemoteHash = (Get-FileHash -LiteralPath $remoteArchive -Algorithm SHA256).Hash
    New-TestBackupArchive -Payload "different-backup-state"
    $rejected = $false
    try {
        & $offsiteScript -ArchivePath $archive -RemotePath "fake:offsite/dataforge" -RcloneCommand "dataforge-test-rclone" -ConfirmRemoteEncryptionAtRest
    }
    catch {
        $rejected = $_.Exception.Message -match "rclone failed"
        if (-not $rejected) { throw }
    }
    if (-not $rejected) {
        throw "A different archive was allowed to overwrite an existing immutable remote object."
    }

    $finalRemoteHash = (Get-FileHash -LiteralPath $remoteArchive -Algorithm SHA256).Hash
    if ($finalRemoteHash -ne $originalRemoteHash) {
        throw "The existing remote backup changed after the immutable overwrite attempt."
    }

    Write-Host "Off-site backup verification passed: upload, checksum sidecar, remote read-back, ZIP validation and immutable overwrite rejection." -ForegroundColor Green
}
finally {
    Remove-Item Function:\global:dataforge-test-rclone -ErrorAction SilentlyContinue
    if ($null -eq $originalFakeRoot) { Remove-Item Env:\DATAFORGE_FAKE_RCLONE_ROOT -ErrorAction SilentlyContinue }
    else { $env:DATAFORGE_FAKE_RCLONE_ROOT = $originalFakeRoot }
    if ($null -eq $originalFakeCalls) { Remove-Item Env:\DATAFORGE_FAKE_RCLONE_CALLS -ErrorAction SilentlyContinue }
    else { $env:DATAFORGE_FAKE_RCLONE_CALLS = $originalFakeCalls }
    if ($null -eq $originalLastExitCode) { Remove-Variable LASTEXITCODE -Scope Global -ErrorAction SilentlyContinue }
    else { $global:LASTEXITCODE = $originalLastExitCode }
    if (Test-Path -LiteralPath $temporaryRoot) {
        Remove-Item -LiteralPath $temporaryRoot -Recurse -Force
    }
}
