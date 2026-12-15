# Shared, side-effect-free validation for DataForge backup ZIP entries.
# Windows paths are case-insensitive and treat both slash characters as separators.

function ConvertTo-DataForgeArchiveEntryPath {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [ValidateNotNullOrEmpty()]
        [string]$EntryName
    )

    if ([string]::IsNullOrWhiteSpace($EntryName)) {
        throw "Archive contains an empty entry path."
    }
    if ($EntryName.IndexOf([char]0) -ge 0) {
        throw "Archive contains a path with a null character."
    }

    # PowerShell single-quoted strings do not use backslash escaping. Replace
    # the actual backslash character so ZIP entries using Windows separators
    # are validated exactly like their forward-slash equivalents.
    $normalised = $EntryName.Replace([char]92, [char]47)
    $isDirectory = $normalised.EndsWith('/')

    if ($normalised.StartsWith('/')) {
        throw "Archive contains a rooted or UNC path entry: $EntryName"
    }

    if ($isDirectory) {
        $normalised = $normalised.Substring(0, $normalised.Length - 1)
    }
    if ([string]::IsNullOrWhiteSpace($normalised)) {
        throw "Archive contains an empty normalized path."
    }

    # Colons are never needed in a Windows backup path. Reject drive prefixes
    # and NTFS alternate data stream syntax anywhere in an entry.
    if ($normalised.Contains(':')) {
        throw "Archive contains a drive-qualified or alternate-stream path: $EntryName"
    }

    $segments = @($normalised.Split([char]'/'))
    foreach ($segment in $segments) {
        if ([string]::IsNullOrEmpty($segment) -or $segment -eq '.' -or $segment -eq '..') {
            throw "Archive contains an empty or traversal path segment: $EntryName"
        }
        if ($segment -match '[<>:"|?*]' -or $segment.EndsWith('.') -or $segment.EndsWith(' ')) {
            throw "Archive contains a Windows-invalid path segment: $EntryName"
        }
        if ($segment.ToCharArray() | Where-Object { [char]::IsControl($_) }) {
            throw "Archive contains a control character in a path: $EntryName"
        }

        $deviceName = ($segment -split '\.', 2)[0]
        if ($deviceName -match '^(?i:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])$') {
            throw "Archive contains a reserved Windows device name: $EntryName"
        }
    }

    $root = $segments[0].ToLowerInvariant()
    if ($root -notin @('instance', 'reports', 'backup-manifest.json')) {
        throw "Archive contains an unexpected top-level path: $EntryName"
    }
    if ($root -eq 'backup-manifest.json' -and ($segments.Count -ne 1 -or $isDirectory)) {
        throw "backup-manifest.json must be a root-level file."
    }
    if (($root -eq 'instance' -or $root -eq 'reports') -and $segments.Count -eq 1 -and -not $isDirectory) {
        throw "The $root entry must be a directory, not a file."
    }

    return [pscustomobject]@{
        Path = ($segments -join '/')
        IsDirectory = [bool]$isDirectory
    }
}

function Get-DataForgeValidatedArchiveEntries {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [AllowEmptyCollection()]
        [object[]]$Entries
    )

    $records = @()
    $seenPaths = @{}
    $filePaths = @{}
    $hasInstance = $false
    $hasManifest = $false

    foreach ($entry in $Entries) {
        if ($null -eq $entry -or [string]::IsNullOrEmpty([string]$entry.FullName)) {
            throw "Archive contains an entry without a valid FullName."
        }

        # Reject Unix symbolic-link entries. Restores only need regular files
        # and directories; link semantics are not part of the backup format.
        $externalAttributes = 0
        if ($entry.PSObject.Properties['ExternalAttributes']) {
            $externalAttributes = [int]$entry.ExternalAttributes
        }
        $unixFileType = ($externalAttributes -shr 16) -band 0xF000
        if ($unixFileType -eq 0xA000) {
            throw "Archive contains a symbolic-link entry: $($entry.FullName)"
        }

        $safe = ConvertTo-DataForgeArchiveEntryPath -EntryName ([string]$entry.FullName)
        $key = $safe.Path.ToLowerInvariant()
        if ($seenPaths.ContainsKey($key)) {
            throw "Archive contains duplicate or case-colliding paths: $($safe.Path)"
        }
        $seenPaths[$key] = $true

        if (-not $safe.IsDirectory) {
            $filePaths[$key] = $true
        }
        if ($safe.Path -ieq 'instance' -or $safe.Path.StartsWith('instance/', [StringComparison]::OrdinalIgnoreCase)) {
            $hasInstance = $true
        }
        if ($safe.Path -ieq 'backup-manifest.json' -and -not $safe.IsDirectory) {
            $hasManifest = $true
        }

        $records += [pscustomobject]@{
            Path = $safe.Path
            IsDirectory = $safe.IsDirectory
            Entry = $entry
        }
    }

    if (-not $hasInstance) {
        throw "Archive does not contain the required instance/ directory."
    }
    if (-not $hasManifest) {
        throw "Archive is missing backup-manifest.json; refusing an unverified restore."
    }

    # A file cannot also be used as a parent directory of another entry.
    foreach ($record in $records) {
        $parts = @($record.Path.Split([char]'/'))
        if ($parts.Count -lt 2) {
            continue
        }
        for ($index = 1; $index -lt $parts.Count; $index++) {
            $parent = (($parts[0..($index - 1)]) -join '/').ToLowerInvariant()
            if ($filePaths.ContainsKey($parent)) {
                throw "Archive path has a file used as a parent directory: $($record.Path)"
            }
        }
    }

    return $records
}
