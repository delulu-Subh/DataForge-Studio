[CmdletBinding()]
param(
    [switch]$SkipBrowserAudit
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$VenvPath = Join-Path $ProjectRoot ".venv-qa"
$QaPython = Join-Path $VenvPath "Scripts\python.exe"
$ReleaseNotesPath = Join-Path $ProjectRoot "docs\RELEASE_QA.md"
$ReleaseMarker = "DFR-P3-003-2026-12-15"

Write-Host "DataForge Studio - isolated Windows QA" -ForegroundColor Cyan
Write-Host "Project: $ProjectRoot"

# Refuse to test a stale project directory that happens to contain a copied QA script.
if (-not (Test-Path -LiteralPath $ReleaseNotesPath)) {
    throw "This is not the consolidated DataForge release directory. Extract the latest consolidated ZIP and run this script from its scripts folder. Project: $ProjectRoot"
}
$ReleaseNotes = Get-Content -LiteralPath $ReleaseNotesPath -Raw
if (-not $ReleaseNotes.Contains($ReleaseMarker)) {
    throw "This project directory does not contain the consolidated analytical-fix release (marker $ReleaseMarker is missing). Do not run QA against this older source tree. Extract the latest consolidated ZIP into a new folder. Project: $ProjectRoot"
}

# All relative package, test, and browser-audit paths must resolve against this project.
Push-Location $ProjectRoot
try {
    if (-not (Test-Path -LiteralPath $QaPython)) {
        if (Test-Path -LiteralPath $VenvPath) {
            throw "Found $VenvPath but its Python executable is missing. The script will not delete or overwrite that directory. Rename it manually, then rerun."
        }

        $BasePython = $null
        $AnacondaPython = Join-Path $env:LOCALAPPDATA "anaconda3\python.exe"
        if (Test-Path -LiteralPath $AnacondaPython) {
            $BasePython = $AnacondaPython
        }
        else {
            $PythonCommand = Get-Command python -ErrorAction SilentlyContinue
            if ($PythonCommand) {
                $BasePython = $PythonCommand.Source
            }
        }

        if (-not $BasePython) {
            throw "Python was not found. Install Python 3.10+ or Anaconda, then rerun this script."
        }

        Write-Host "Creating a dedicated QA environment with: $BasePython"
        & $BasePython -m venv $VenvPath
        if ($LASTEXITCODE -ne 0) {
            throw "Python could not create the QA virtual environment."
        }
    }

    if (-not (Test-Path -LiteralPath $QaPython)) {
        throw "QA Python was not created at $QaPython."
    }

    $ActualPrefix = (& $QaPython -c 'import sys; print(sys.prefix)').Trim()
    if ($LASTEXITCODE -ne 0 -or -not $ActualPrefix.StartsWith($VenvPath, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "The selected Python is not running from the isolated .venv-qa directory. Refusing to continue."
    }

    Write-Host "Installing declared project and QA dependencies..." -ForegroundColor Cyan
    & $QaPython -m pip install --upgrade pip
    if ($LASTEXITCODE -ne 0) {
        throw "pip upgrade failed. Check package-index/network access."
    }

    & $QaPython -m pip install -e '.[test,ui-test,readers]'
    if ($LASTEXITCODE -ne 0) {
        throw "Project dependency installation failed. Check package-index/network access and rerun."
    }

    # Write the dependency probe as a temporary Python file. This avoids nested
    # PowerShell/Python quote parsing, which broke the previous script on Windows.
    $DependencyCheckScript = Join-Path $env:TEMP ("dataforge_qa_dependency_check_{0}.py" -f [guid]::NewGuid().ToString("N"))
    $DependencyCheckCode = @'
import sys
from importlib.metadata import version
import flask
import pandas
import numpy
import scipy

print("Python:", sys.executable)
for package in ("Flask", "pandas", "numpy", "scipy"):
    print(f"{package}: {version(package)}")
'@

    try {
        Set-Content -LiteralPath $DependencyCheckScript -Value $DependencyCheckCode -Encoding UTF8
        Write-Host "Verifying the isolated interpreter..." -ForegroundColor Cyan
        & $QaPython $DependencyCheckScript
        if ($LASTEXITCODE -ne 0) {
            throw "A required runtime dependency could not be imported."
        }
    }
    finally {
        if (Test-Path -LiteralPath $DependencyCheckScript) {
            Remove-Item -LiteralPath $DependencyCheckScript -Force -ErrorAction SilentlyContinue
        }
    }

    Write-Host "Running PowerShell restore-archive path validation tests..." -ForegroundColor Cyan
    & (Join-Path $ProjectRoot "scripts\test_restore_archive_validation.ps1")

    Write-Host "Parsing PowerShell operations and QA scripts..." -ForegroundColor Cyan
    $PowerShellFiles = @(Get-ChildItem -LiteralPath (Join-Path $ProjectRoot "ops") -Filter "*.ps1" -File -Recurse) + @(Get-ChildItem -LiteralPath (Join-Path $ProjectRoot "scripts") -Filter "*.ps1" -File -Recurse)
    foreach ($PowerShellFile in $PowerShellFiles) {
        $Tokens = $null
        $ParseErrors = $null
        [void][System.Management.Automation.Language.Parser]::ParseFile($PowerShellFile.FullName, [ref]$Tokens, [ref]$ParseErrors)
        if ($ParseErrors.Count -gt 0) {
            $messages = ($ParseErrors | ForEach-Object { $_.Message }) -join "; "
            throw "PowerShell syntax error in $($PowerShellFile.FullName): $messages"
        }
    }

    Write-Host "Running backup integrity regression tests..." -ForegroundColor Cyan
    & (Join-Path $ProjectRoot "scripts\test_backup_integrity.ps1")

    Write-Host "Running backup/restore end-to-end tests..." -ForegroundColor Cyan
    & (Join-Path $ProjectRoot "scripts\test_backup_restore_workflow.ps1")

    Write-Host "Running off-site backup transfer tests with a mocked rclone remote..." -ForegroundColor Cyan
    & (Join-Path $ProjectRoot "scripts\test_offsite_backup.ps1")

    Write-Host "Running complete pytest suite..." -ForegroundColor Cyan
    & $QaPython -m compileall -q app run.py scripts
    if ($LASTEXITCODE -ne 0) {
        throw "Python compilation failed."
    }

    Write-Host "Running bounded concurrent CSV parser benchmark..." -ForegroundColor Cyan
    & $QaPython scripts/benchmark_csv_parser.py --rows 10000 --columns 8 --concurrency 2 --iterations 2 --json
    if ($LASTEXITCODE -ne 0) {
        throw "The bounded parser benchmark failed."
    }

    Write-Host "Running disk-backed Data Explorer sort benchmark..." -ForegroundColor Cyan
    & $QaPython scripts/benchmark_explorer_sort.py --rows 25000 --columns 8 --page-size 100 --json
    if ($LASTEXITCODE -ne 0) {
        throw "The disk-backed Data Explorer sort benchmark failed."
    }

    Write-Host "Running isolated concurrent multipart upload benchmark..." -ForegroundColor Cyan
    & $QaPython scripts/benchmark_upload_api.py --rows 1000 --columns 6 --concurrency 2 --iterations 1 --json
    if ($LASTEXITCODE -ne 0) {
        throw "The isolated multipart upload benchmark failed."
    }

    Write-Host "Running deterministic parser mutation campaign..." -ForegroundColor Cyan
    & $QaPython scripts/fuzz_dataset_readers.py --iterations 250 --seed 20261230 --max-file-bytes 65536 --json
    if ($LASTEXITCODE -ne 0) {
        throw "The deterministic parser mutation campaign failed."
    }

    & $QaPython -m pytest -q
    if ($LASTEXITCODE -ne 0) {
        throw "The complete pytest suite failed. Review the test output above."
    }

    if (-not $SkipBrowserAudit) {
        Write-Host "Installing Chromium for the browser audit..." -ForegroundColor Cyan
        & $QaPython -m playwright install chromium
        if ($LASTEXITCODE -ne 0) {
            throw "Playwright Chromium installation failed."
        }

        Write-Host "Running browser/component audit..." -ForegroundColor Cyan
        & $QaPython scripts/visual_audit.py
        if ($LASTEXITCODE -ne 0) {
            throw "The browser/component audit reported a failure. Review artifacts/ui-audit/."
        }
    }
}
finally {
    Pop-Location
}

Write-Host "QA commands completed successfully." -ForegroundColor Green
Write-Host "The isolated environment is at: $VenvPath"
