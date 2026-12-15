$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "..\ops\restore_archive_validation.ps1")

function New-TestArchiveEntry {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [int]$ExternalAttributes = 0
    )
    return [pscustomobject]@{
        FullName = $Name
        ExternalAttributes = $ExternalAttributes
    }
}

function Assert-ArchiveRejected {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [int]$ExternalAttributes = 0,
        [object[]]$AdditionalEntries = @()
    )
    $entries = @(
        (New-TestArchiveEntry -Name 'instance/' -ExternalAttributes 0),
        (New-TestArchiveEntry -Name 'backup-manifest.json' -ExternalAttributes 0)
    ) + $AdditionalEntries + @(New-TestArchiveEntry -Name $Name -ExternalAttributes $ExternalAttributes)

    $rejected = $false
    try {
        $null = Get-DataForgeValidatedArchiveEntries -Entries $entries
    }
    catch {
        $rejected = $true
    }
    if (-not $rejected) {
        throw "Expected archive path to be rejected, but it was accepted: $Name"
    }
}

$validForwardSlash = @(
    (New-TestArchiveEntry -Name 'instance/'),
    (New-TestArchiveEntry -Name 'instance/uploads/data.csv'),
    (New-TestArchiveEntry -Name 'reports/'),
    (New-TestArchiveEntry -Name 'reports/report.html'),
    (New-TestArchiveEntry -Name 'backup-manifest.json')
)
$validated = @(Get-DataForgeValidatedArchiveEntries -Entries $validForwardSlash)
if ($validated.Count -ne 5) {
    throw "Expected five validated forward-slash entries; received $($validated.Count)."
}

$validBackslash = @(
    (New-TestArchiveEntry -Name 'instance\'),
    (New-TestArchiveEntry -Name 'instance\uploads\data.csv'),
    (New-TestArchiveEntry -Name 'backup-manifest.json')
)
$validatedBackslash = @(Get-DataForgeValidatedArchiveEntries -Entries $validBackslash)
$backslashFile = $validatedBackslash | Where-Object { $_.Path -eq 'instance/uploads/data.csv' }
if (-not $backslashFile) {
    throw "Windows backslash separators were not normalized to safe ZIP separators."
}

$rejectedPaths = @(
    '..\outside.txt',
    'instance\..\outside.txt',
    'instance/../outside.txt',
    '/instance/outside.txt',
    '\\server\share\outside.txt',
    'C:\outside.txt',
    'instance/file.txt:stream',
    'instance//file.txt',
    'instance/./file.txt',
    'unknown/payload.txt',
    'instance/CON',
    'instance/aux.log',
    'instance/trailing.',
    'instance/trailing ',
    'backup-manifest.json/child',
    'instance'
)
foreach ($path in $rejectedPaths) {
    Assert-ArchiveRejected -Name $path
}

Assert-ArchiveRejected -Name 'instance/link' -ExternalAttributes (-1610612736)
Assert-ArchiveRejected -Name 'instance/file.db' -AdditionalEntries @(
    (New-TestArchiveEntry -Name 'instance/file.db/child.txt')
)
Assert-ArchiveRejected -Name 'instance/data.csv' -AdditionalEntries @(
    (New-TestArchiveEntry -Name 'instance/DATA.csv')
)

Write-Host "Restore archive path validation passed: 21 positive/negative cases." -ForegroundColor Green
