$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "..\ops\backup_integrity.ps1")

$temporaryRoot = Join-Path ([IO.Path]::GetTempPath()) ("DataForge-Backup-Integrity-" + [guid]::NewGuid().ToString("N"))
$source = Join-Path $temporaryRoot "source"
$archive = Join-Path $temporaryRoot "DataForge-test.zip"
$checksum = "$archive.sha256"
New-Item -ItemType Directory -Force -Path (Join-Path $source "instance\uploads") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $source "reports") | Out-Null

try {
    Set-Content -LiteralPath (Join-Path $source "instance\uploads\sample.csv") -Value (@("a,b", "1,2") -join [Environment]::NewLine) -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $source "reports\report.html") -Value "<html>ok</html>" -Encoding UTF8
    $manifest = [ordered]@{
        application = "DataForge Studio"
        format_version = 2
        created_utc = [DateTime]::UtcNow.ToString("o")
        includes = @("instance", "reports")
    }
    $manifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $source "backup-manifest.json") -Encoding UTF8
    Compress-Archive -Path (Join-Path $source "*") -DestinationPath $archive -CompressionLevel Optimal

    $verified = Assert-DataForgeBackupArchive -ArchivePath $archive
    if ($verified.EntryCount -lt 4 -or $verified.ExpandedBytes -lt 1) {
        throw "A valid generated archive returned incomplete verification metadata."
    }

    $record = Write-DataForgeBackupChecksum -ArchivePath $archive -ChecksumPath $checksum
    if (-not (Test-DataForgeBackupChecksum -ArchivePath $archive -ChecksumPath $checksum)) {
        throw "The generated backup checksum was not accepted."
    }
    if ($record -notmatch '^[0-9a-f]{64} \*DataForge-test\.zip$') {
        throw "The checksum sidecar does not use the expected SHA-256 record format."
    }

    $tamperedChecksum = Join-Path $temporaryRoot "tampered.sha256"
    Set-Content -LiteralPath $tamperedChecksum -Value ("0" * 64) -Encoding ASCII
    $rejected = $false
    try {
        $null = Test-DataForgeBackupChecksum -ArchivePath $archive -ChecksumPath $tamperedChecksum
    }
    catch {
        $rejected = $true
    }
    if (-not $rejected) {
        throw "A mismatched SHA-256 checksum was accepted."
    }

    $badArchive = Join-Path $temporaryRoot "bad.zip"
    Copy-Item -LiteralPath $archive -Destination $badArchive
    Add-Content -LiteralPath $badArchive -Value "tamper"
    $rejected = $false
    try {
        $null = Test-DataForgeBackupChecksum -ArchivePath $badArchive -ChecksumPath $checksum
    }
    catch {
        $rejected = $true
    }
    if (-not $rejected) {
        throw "A modified archive was accepted against the original checksum."
    }

    # A structurally readable ZIP with a traversal entry must fail path validation.
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $unsafeArchive = Join-Path $temporaryRoot "unsafe.zip"
    $fileStream = [IO.File]::Open($unsafeArchive, [IO.FileMode]::CreateNew)
    try {
        $zip = New-Object IO.Compression.ZipArchive($fileStream, [IO.Compression.ZipArchiveMode]::Create, $false)
        try {
            $entry = $zip.CreateEntry("instance/../escape.txt")
            $stream = $entry.Open()
            try {
                $bytes = [Text.Encoding]::UTF8.GetBytes("unsafe")
                $stream.Write($bytes, 0, $bytes.Length)
            }
            finally {
                $stream.Dispose()
            }
        }
        finally {
            $zip.Dispose()
        }
    }
    finally {
        $fileStream.Dispose()
    }

    $rejected = $false
    try {
        $null = Assert-DataForgeBackupArchive -ArchivePath $unsafeArchive
    }
    catch {
        $rejected = $true
    }
    if (-not $rejected) {
        throw "An archive containing a traversal entry was accepted."
    }

    Write-Host "Backup integrity validation passed: ZIP verification, SHA-256 generation, checksum mismatch and archive traversal rejection." -ForegroundColor Green
}
finally {
    if (Test-Path -LiteralPath $temporaryRoot) {
        Remove-Item -LiteralPath $temporaryRoot -Recurse -Force
    }
}
