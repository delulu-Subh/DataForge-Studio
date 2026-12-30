# Shared verification helpers for DataForge ZIP backups.
# This file is compatible with Windows PowerShell 5.1 and PowerShell 7.

if (-not (Get-Command Get-DataForgeValidatedArchiveEntries -ErrorAction SilentlyContinue)) {
    . (Join-Path $PSScriptRoot "restore_archive_validation.ps1")
}

function Get-DataForgeBackupChecksumRecord {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [ValidateNotNullOrEmpty()]
        [string]$ArchivePath
    )

    if (-not (Test-Path -LiteralPath $ArchivePath -PathType Leaf)) {
        throw "Backup archive not found: $ArchivePath"
    }

    $hash = (Get-FileHash -LiteralPath $ArchivePath -Algorithm SHA256).Hash.ToLowerInvariant()
    return "$hash *$([IO.Path]::GetFileName($ArchivePath))"
}

function Write-DataForgeBackupChecksum {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [string]$ArchivePath,
        [Parameter(Mandatory = $true)]
        [string]$ChecksumPath
    )

    $record = Get-DataForgeBackupChecksumRecord -ArchivePath $ArchivePath
    $parent = Split-Path -Parent $ChecksumPath
    if ($parent -and -not (Test-Path -LiteralPath $parent -PathType Container)) {
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }

    $temporaryPath = "$ChecksumPath.partial"
    Set-Content -LiteralPath $temporaryPath -Value $record -Encoding ASCII
    Move-Item -LiteralPath $temporaryPath -Destination $ChecksumPath -Force
    return $record
}

function Test-DataForgeBackupChecksum {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [string]$ArchivePath,
        [Parameter(Mandatory = $true)]
        [string]$ChecksumPath
    )

    if (-not (Test-Path -LiteralPath $ChecksumPath -PathType Leaf)) {
        throw "Backup checksum file not found: $ChecksumPath"
    }

    $line = Get-Content -LiteralPath $ChecksumPath -TotalCount 1
    if ([string]::IsNullOrWhiteSpace($line)) {
        throw "Backup checksum file is empty."
    }

    if ($line -notmatch '^\s*([0-9a-fA-F]{64})(?:\s+\*?(.+?))?\s*$') {
        throw "Backup checksum file must contain a SHA-256 digest and optional archive filename."
    }

    $expected = $Matches[1].ToLowerInvariant()
    $declaredName = $Matches[2]
    if (-not [string]::IsNullOrWhiteSpace($declaredName)) {
        $declaredLeaf = [IO.Path]::GetFileName($declaredName.Trim())
        $archiveLeaf = [IO.Path]::GetFileName($ArchivePath)
        if (-not [string]::Equals(
            $declaredLeaf,
            $archiveLeaf,
            [StringComparison]::OrdinalIgnoreCase
        )) {
            throw "Backup checksum filename does not match the archive being verified."
        }
    }

    if (-not (Test-Path -LiteralPath $ArchivePath -PathType Leaf)) {
        throw "Backup archive not found: $ArchivePath"
    }

    $actual = (Get-FileHash -LiteralPath $ArchivePath -Algorithm SHA256).Hash.ToLowerInvariant()
    if (-not [string]::Equals($expected, $actual, [StringComparison]::Ordinal)) {
        throw "Backup SHA-256 verification failed. The archive is corrupt or has changed."
    }
    return $true
}

function Assert-DataForgeBackupArchive {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [string]$ArchivePath,
        [long]$MaximumExpandedBytes = 21474836480,
        [double]$MaximumCompressionRatio = 1000.0,
        [int]$MaximumEntries = 100000
    )

    if ($MaximumExpandedBytes -lt 1 -or $MaximumEntries -lt 1 -or $MaximumCompressionRatio -le 0) {
        throw "Backup archive safety limits must be positive."
    }

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [IO.Compression.ZipFile]::OpenRead($ArchivePath)
    try {
        $entries = @($zip.Entries)
        if ($entries.Count -gt $MaximumEntries) {
            throw "Backup archive exceeds the $MaximumEntries-entry safety limit."
        }

        $validated = @(Get-DataForgeValidatedArchiveEntries -Entries $entries)
        $expandedBytes = [long]0
        $manifestRecord = $null
        foreach ($record in $validated) {
            if ($record.IsDirectory) {
                continue
            }

            $entry = $record.Entry
            if ([long]$entry.Length -gt $MaximumExpandedBytes) {
                throw "Backup archive expands beyond the $MaximumExpandedBytes-byte safety limit."
            }
            if ($record.Path -ieq "backup-manifest.json" -and [long]$entry.Length -gt 1048576) {
                throw "Backup manifest exceeds the 1 MiB safety limit."
            }

            # Count actual decompressed bytes rather than trusting only ZIP
            # central-directory Length and CompressedLength metadata.
            $memberBytes = [long]0
            $entryStream = $entry.Open()
            try {
                $buffer = New-Object byte[] 65536
                while (($bytesRead = $entryStream.Read($buffer, 0, $buffer.Length)) -gt 0) {
                    $memberBytes += [long]$bytesRead
                    $expandedBytes += [long]$bytesRead
                    if ($expandedBytes -gt $MaximumExpandedBytes) {
                        throw "Backup archive expands beyond the $MaximumExpandedBytes-byte safety limit."
                    }
                    if ($memberBytes -gt 0) {
                        $ratio = [double]$memberBytes / [Math]::Max(1.0, [double]$entry.CompressedLength)
                        if ($ratio -gt $MaximumCompressionRatio) {
                            throw "Backup archive contains a member with an unsafe compression ratio: $($record.Path)"
                        }
                    }
                }
            }
            finally {
                $entryStream.Dispose()
            }
            if ($memberBytes -ne [long]$entry.Length) {
                throw "Backup archive member length does not match its central-directory record: $($record.Path)"
            }

            if ($record.Path -ieq "backup-manifest.json") {
                $manifestRecord = $record
            }
        }

        if ($null -eq $manifestRecord) {
            throw "Backup archive is missing backup-manifest.json."
        }

        if ([long]$manifestRecord.Entry.Length -gt 1048576) {
            throw "Backup manifest exceeds the 1 MiB safety limit."
        }
        $manifestStream = $manifestRecord.Entry.Open()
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
            throw "backup-manifest.json is not valid JSON."
        }

        if ($manifest.application -ne "DataForge Studio" -or @($manifest.includes) -notcontains "instance") {
            throw "Backup manifest does not describe a DataForge Studio instance backup."
        }

        return [pscustomobject]@{
            Manifest = $manifest
            EntryCount = $entries.Count
            ExpandedBytes = $expandedBytes
        }
    }
    finally {
        $zip.Dispose()
    }
}
