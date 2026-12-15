[CmdletBinding()]
param(
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $ProjectRoot

if (-not $Python) {
    if ($env:DATAFORGE_AUDIT_PYTHON) {
        $Python = $env:DATAFORGE_AUDIT_PYTHON
    }
    elseif (Test-Path (Join-Path $ProjectRoot ".venv\Scripts\python.exe")) {
        $Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
    }
    elseif ($env:LOCALAPPDATA -and (Test-Path (Join-Path $env:LOCALAPPDATA "anaconda3\python.exe"))) {
        $Python = Join-Path $env:LOCALAPPDATA "anaconda3\python.exe"
    }
    else {
        $Python = "python"
    }
}

if ($Python -ne "python" -and -not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw "Python interpreter not found: $Python"
}

$missing = @()
foreach ($module in @("pip_audit", "bandit", "ruff")) {
    & $Python -c "import importlib.util,sys; sys.exit(0 if importlib.util.find_spec('$module') else 1)"
    if ($LASTEXITCODE -ne 0) { $missing += $module }
}
if ($missing.Count -gt 0) {
    throw "Missing scanner modules: $($missing -join ', '). Install them with: & `"$Python`" -m pip install -r requirements-security.txt"
}

$Reports = Join-Path $ProjectRoot "reports\security"
New-Item -ItemType Directory -Force -Path $Reports | Out-Null
$Failures = @()

Write-Host "Python interpreter: $Python"
& $Python --version
Write-Host "Scanning the installed interpreter environment with pip-audit..."
& $Python -m pip_audit --local --format json --output (Join-Path $Reports "pip-audit-installed.json")
if ($LASTEXITCODE -ne 0) { $Failures += "pip-audit installed environment (exit $LASTEXITCODE)" }

Write-Host "Resolving and auditing requirements.txt..."
& $Python -m pip_audit --requirement (Join-Path $ProjectRoot "requirements.txt") --format json --output (Join-Path $Reports "pip-audit-requirements.json")
if ($LASTEXITCODE -ne 0) { $Failures += "pip-audit requirements.txt (exit $LASTEXITCODE)" }

Write-Host "Running Bandit against active application source..."
& $Python -m bandit -r (Join-Path $ProjectRoot "app") -x (Join-Path $ProjectRoot "app\app") -f json -o (Join-Path $Reports "bandit.json")
if ($LASTEXITCODE -ne 0) { $Failures += "Bandit (exit $LASTEXITCODE)" }

Write-Host "Running Ruff against active Python entry points and application source..."
& $Python -m ruff check (Join-Path $ProjectRoot "app") (Join-Path $ProjectRoot "run.py") (Join-Path $ProjectRoot "wsgi.py") (Join-Path $ProjectRoot "run_waitress.py") --output-format json --output-file (Join-Path $Reports "ruff.json")
if ($LASTEXITCODE -ne 0) { $Failures += "Ruff (exit $LASTEXITCODE)" }

Write-Host "Reports saved to: $Reports"
if ($Failures.Count -gt 0) {
    Write-Error ("One or more scanners reported findings or failed: " + ($Failures -join "; "))
    exit 1
}
Write-Host "All configured scanners completed without a non-zero exit code. Review the JSON reports; completion is not the same as a clean security approval."
