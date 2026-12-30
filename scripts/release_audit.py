"""Read-only release hygiene, manifest, and metadata audit for DataForge Studio.

Run from the project root with ``python scripts/release_audit.py``.  The audit
is intended for an extracted source-release candidate, not for an arbitrary
legacy development workspace.  Local runtime directories and QA evidence are
excluded deliberately; files that are part of the source release must match
``docs/RELEASE_MANIFEST.txt`` byte-for-byte.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from pathlib import Path, PurePosixPath
from typing import Any

try:  # Python 3.11+
    import tomllib  # type: ignore[import-not-found]
except ModuleNotFoundError:  # pragma: no cover - exercised on Python 3.10 only
    try:
        import tomli as tomllib  # type: ignore[no-redef]
    except ModuleNotFoundError:  # pragma: no cover - environment dependent
        tomllib = None  # type: ignore[assignment]

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_PROJECT_NAME = "dataforge-studio"

REQUIRED_FILES = (
    "README.md",
    "README_PRODUCTION.md",
    ".env.example",
    ".gitignore",
    ".python-version",
    "pyproject.toml",
    "pytest.ini",
    "requirements.txt",
    "requirements-production.txt",
    "requirements-optional.txt",
    "requirements-security.txt",
    "requirements-win-py313-pins.txt",
    "requirements-render.txt",
    "render.yaml",
    "run.py",
    "run_waitress.py",
    "wsgi.py",
    "app/__init__.py",
    "app/config.py",
    "app/security.py",
    "app/database.py",
    "app/jobs.py",
    "app/reporting.py",
    "app/data/readers.py",
    "app/analysis/engine.py",
    "app/web.py",
    "app/web/templates/base.html",
    "app/web/templates/auth/login.html",
    "app/web/static/js/charts.js",
    "scripts/build_release.py",
    "scripts/release_audit.py",
    "scripts/update_release_manifest.py",
    ".github/workflows/ci.yml",
    "docs/RENDER_DEPLOYMENT.md",
    "scripts/run_qa_windows.ps1",
    "scripts/test_backup_integrity.ps1",
    "scripts/test_backup_restore_workflow.ps1",
    "scripts/expire_guest_workspaces.py",
    "scripts/dataforge_maintenance_report.py",
    "scripts/check_sqlite_integrity.py",
    "scripts/benchmark_csv_parser.py",
    "scripts/benchmark_explorer_sort.py",
    "scripts/benchmark_upload_api.py",
    "scripts/fuzz_dataset_readers.py",
    "scripts/run_security_audit.ps1",
    "scripts/visual_audit.py",
    "ops/backup_dataforge.ps1",
    "ops/create_dataforge_user.py",
    "ops/restore_dataforge.ps1",
    "ops/restore_archive_validation.ps1",
    "ops/backup_integrity.ps1",
    "scripts/test_restore_archive_validation.ps1",
    "tests/current/test_restore_archive_validation.py",
    "docs/RELEASE_QA.md",
    "docs/RELEASE_MANIFEST.txt",
    "docs/ANONYMOUS_WORKSPACE_RETENTION.md",
    "docs/DATASET_PARSER_LIMITS.md",
    "docs/BACKUP_RESTORE.md",
    "docs/MAINTENANCE_MONITORING.md",
    "docs/PARSER_LOAD_BENCHMARK.md",
    "docs/EXPLORER_SORT_BENCHMARK.md",
    "docs/UPLOAD_API_BENCHMARK.md",
    "docs/PARSER_FUZZING.md",
    "docs/DEFECT_REGISTER.md",
    "tests/conftest.py",
    "tests/current/test_release_package.py",
    "tests/current/test_jobs.py",
    "tests/current/test_job_capacity.py",
    "tests/current/test_analysis.py",
    "tests/current/test_reporting.py",
    "tests/current/test_frontend_contracts.py",
    "tests/current/test_web_integration.py",
    "tests/current/test_security_controls.py",
    "tests/current/test_multi_user_ownership.py",
    "docs/PREMIUM_EXPERIENCE.md",
)

RELEASE_MARKER_PATTERN = re.compile(
    r"^\*\*Release marker:\*\*\s*`([^`]+)`\s*$", re.MULTILINE
)
QA_MARKER_PATTERN = re.compile(
    r'^\$ReleaseMarker\s*=\s*["\']([^"\']+)["\']\s*$', re.MULTILINE
)
REMEDIATION_MARKER_PATTERN = re.compile(
    r"^\*\*Remediation candidate:\*\*\s*`([^`]+)`\s*$", re.MULTILINE
)
REQUIREMENT_NAME_PATTERN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_.-]*)")
MANIFEST_ENTRY_PATTERN = re.compile(r"^([0-9a-fA-F]{64})  (.+)$")
MANIFEST_COUNT_PATTERN = re.compile(r"^Files:\s*(\d+)\s*$", re.MULTILINE)

# These folders are local-only or generated and are intentionally omitted from
# source-manifest membership checks. Root-level instance/ is runtime data.
IGNORED_DIR_NAMES = {
    ".git",
    ".venv",
    ".venv-qa",
    ".venv-v10-clean",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "artifacts",
    "dist",
    "build",
}
FORBIDDEN_SUFFIXES = {
    ".pyc",
    ".pyo",
    ".sqlite",
    ".sqlite3",
    ".db",
    ".log",
    ".pkl",
    ".pickle",
    ".joblib",
}
MANIFEST_PATH = "docs/RELEASE_MANIFEST.txt"
# Audit reports are intentionally allowed to be added after extracting a
# candidate. They are evidence, not application source, and the release builder
# never includes this directory in a distributable archive.
ALLOWED_UNMANIFESTED_AUDIT_SUFFIXES = {".md", ".json"}


def _normalise_requirement(line: str) -> str | None:
    """Return a normalized package name from a simple requirement line."""
    line = line.split("#", 1)[0].strip()
    if not line or line.startswith(("-", ".")):
        return None
    match = REQUIREMENT_NAME_PATTERN.match(line)
    if not match:
        return None
    return re.sub(r"[-_.]+", "-", match.group(1)).lower()


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _iter_project_files(root: Path):
    """Yield regular source files while pruning known local/generated trees."""
    for current, directories, filenames in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        relative_dir = current_path.relative_to(root)
        kept: list[str] = []
        for directory in directories:
            candidate = current_path / directory
            if candidate.is_symlink():
                continue
            if directory in IGNORED_DIR_NAMES or directory.endswith(".egg-info"):
                continue
            if not relative_dir.parts and directory.lower() == "instance":
                continue
            kept.append(directory)
        directories[:] = kept

        for filename in filenames:
            path = current_path / filename
            if path.is_symlink() or not path.is_file():
                continue
            yield path


def _manifest_file_set(root: Path) -> tuple[bool, list[str]]:
    """Validate manifest syntax, file hashes, and unexpected release files."""
    manifest_path = root / MANIFEST_PATH
    if not manifest_path.is_file():
        return False, [f"Missing required release manifest: {MANIFEST_PATH}"]

    try:
        content = _read_text(manifest_path)
    except OSError as exc:
        return False, [f"Release manifest could not be read: {exc}"]

    count_match = MANIFEST_COUNT_PATTERN.search(content)
    if not count_match or "Included files (SHA-256):" not in content:
        return False, ["Release manifest header or file count is malformed"]

    entries: dict[str, str] = {}
    in_entries = False
    for line in content.splitlines():
        if line.strip() == "Included files (SHA-256):":
            in_entries = True
            continue
        if not in_entries or not line.strip():
            continue
        match = MANIFEST_ENTRY_PATTERN.match(line)
        if not match:
            # The explanatory exclusion notes follow the entries. Stop only
            # after a non-entry line; malformed hash-like entries are rejected.
            if re.match(r"^[0-9a-fA-F]{64}\s", line):
                return False, [f"Malformed manifest entry: {line[:120]}"]
            continue
        digest, relative_name = match.groups()
        relative = PurePosixPath(relative_name)
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or "\\" in relative_name
            or not relative.parts
        ):
            return False, [f"Unsafe path in release manifest: {relative_name}"]
        normalized = relative.as_posix()
        if normalized == MANIFEST_PATH:
            return False, ["The manifest must not hash itself"]
        if normalized in entries:
            return False, [f"Duplicate path in release manifest: {normalized}"]
        entries[normalized] = digest.lower()

    declared_count = int(count_match.group(1))
    failures: list[str] = []
    if declared_count != len(entries):
        failures.append(
            f"Manifest count mismatch: declares {declared_count}, contains {len(entries)} entries"
        )

    for relative_name, expected_digest in entries.items():
        candidate = (root / Path(*PurePosixPath(relative_name).parts)).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            failures.append(f"Manifest path escapes project root: {relative_name}")
            continue
        if not candidate.is_file():
            failures.append(f"Manifest file is missing: {relative_name}")
            continue
        try:
            actual_digest = _sha256(candidate)
        except OSError as exc:
            failures.append(f"Manifest file could not be hashed ({relative_name}): {exc}")
            continue
        if actual_digest != expected_digest:
            failures.append(f"SHA-256 mismatch for {relative_name}")

    actual_files = {
        path.relative_to(root).as_posix()
        for path in _iter_project_files(root)
        if path.relative_to(root).as_posix() != MANIFEST_PATH
    }
    unmanifested = sorted(
        relative_name
        for relative_name in actual_files - set(entries)
        if not (
            relative_name.startswith("docs/audits/")
            and Path(relative_name).suffix.lower() in ALLOWED_UNMANIFESTED_AUDIT_SUFFIXES
        )
    )
    missing_from_tree = sorted(set(entries) - actual_files)
    if unmanifested:
        failures.append(
            "Unmanifested project files found: " + ", ".join(unmanifested[:20])
        )
    if missing_from_tree:
        failures.append(
            "Manifest references files not present in the project: "
            + ", ".join(missing_from_tree[:20])
        )

    return not failures, failures


def _check_required_files(root: Path) -> tuple[bool, list[str]]:
    missing = [relative for relative in REQUIRED_FILES if not (root / relative).is_file()]
    return not missing, (["Missing required release files: " + ", ".join(missing)] if missing else [])


def _check_dependency_metadata(root: Path) -> tuple[bool, list[str]]:
    if tomllib is None:
        return False, [
            "TOML parser unavailable. Python 3.10 requires 'tomli'; Python 3.11+ provides tomllib."
        ]
    try:
        project = tomllib.loads(_read_text(root / "pyproject.toml"))
        project_meta = project.get("project", {})
        if str(project_meta.get("name", "")).lower() != EXPECTED_PROJECT_NAME:
            return False, [f"Unexpected project name: {project_meta.get('name')!r}"]

        project_dependencies = {
            name
            for item in project_meta.get("dependencies", [])
            if (name := _normalise_requirement(str(item))) is not None
        }
        requirements_dependencies = {
            name
            for line in _read_text(root / "requirements.txt").splitlines()
            if (name := _normalise_requirement(line)) is not None
        }
        if not project_dependencies:
            return False, ["pyproject.toml does not declare core runtime dependencies"]
        if project_dependencies != requirements_dependencies:
            missing_in_requirements = sorted(project_dependencies - requirements_dependencies)
            extra_in_requirements = sorted(requirements_dependencies - project_dependencies)
            return False, [
                "Core dependency mismatch: "
                f"missing from requirements.txt={missing_in_requirements}; "
                f"extra in requirements.txt={extra_in_requirements}"
            ]

        production_lines = [
            line.split("#", 1)[0].strip()
            for line in _read_text(root / "requirements-production.txt").splitlines()
        ]
        includes_core = any(
            re.fullmatch(r"-r\s+requirements\.txt", line, flags=re.IGNORECASE)
            for line in production_lines
        )
        if not includes_core:
            return False, ["requirements-production.txt must include -r requirements.txt"]
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return False, [f"Dependency metadata could not be parsed: {exc}"]
    return True, []


def _check_release_markers(root: Path) -> tuple[bool, list[str]]:
    sources = {
        "docs/RELEASE_QA.md": (RELEASE_MARKER_PATTERN, "release"),
        "scripts/run_qa_windows.ps1": (QA_MARKER_PATTERN, "QA script"),
        "docs/REMEDIATION_SUMMARY.md": (REMEDIATION_MARKER_PATTERN, "remediation summary"),
    }
    discovered: dict[str, str] = {}
    failures: list[str] = []
    for relative, (pattern, label) in sources.items():
        path = root / relative
        try:
            content = _read_text(path)
        except OSError as exc:
            failures.append(f"Could not read {label} release marker: {exc}")
            continue
        match = pattern.search(content)
        if not match:
            failures.append(f"Release marker missing or malformed in {relative}")
            continue
        discovered[relative] = match.group(1)

    if len(set(discovered.values())) > 1:
        failures.append(
            "Release marker mismatch: "
            + ", ".join(f"{path}={marker}" for path, marker in discovered.items())
        )
    return not failures and len(discovered) == len(sources), failures


def _check_source_hygiene(root: Path) -> tuple[bool, list[str]]:
    forbidden: list[str] = []
    try:
        for path in _iter_project_files(root):
            relative = path.relative_to(root)
            name = path.name.lower()
            if name == ".env" or path.suffix.lower() in FORBIDDEN_SUFFIXES:
                forbidden.append(relative.as_posix())
    except OSError as exc:
        return False, [f"Source-tree hygiene scan could not complete: {exc}"]
    if forbidden:
        return False, [
            "Local secret/runtime files found in source tree: "
            + ", ".join(sorted(forbidden)[:20])
        ]
    return True, []


def _check_deployment_documentation(root: Path) -> tuple[bool, list[str]]:
    try:
        readme = _read_text(root / "README.md").lower()
        production = _read_text(root / "README_PRODUCTION.md").lower()
    except OSError as exc:
        return False, [f"Deployment documentation could not be read: {exc}"]

    local_documented = "127.0.0.1" in readme and "loopback connections only" in readme
    production_documented = all(
        token in production
        for token in ("https", "reverse proxy", "basic authentication", "127.0.0.1")
    )
    if local_documented and production_documented:
        return True, []
    missing = []
    if not local_documented:
        missing.append("README.md must document the loopback-only local boundary")
    if not production_documented:
        missing.append(
            "README_PRODUCTION.md must document HTTPS, reverse proxy, Basic authentication, and loopback binding"
        )
    return False, missing


def run_audit(root: Path = ROOT) -> dict[str, Any]:
    """Run read-only release checks against an extracted DataForge candidate."""
    root = Path(root).expanduser().resolve()
    checks: dict[str, bool] = {}
    failures: list[str] = []

    if not root.is_dir():
        return {
            "release": "DataForge Studio reporting release candidate",
            "root": str(root),
            "status": "failed",
            "checks": {"project_root_exists": False},
            "failures": [f"Project root does not exist or is not a directory: {root}"],
        }

    checks["required_release_files"], messages = _check_required_files(root)
    failures.extend(messages)

    checks["runtime_dependency_metadata_match"], messages = _check_dependency_metadata(root)
    failures.extend(messages)

    checks["release_marker_consistent"], messages = _check_release_markers(root)
    failures.extend(messages)

    checks["release_manifest_valid"], messages = _manifest_file_set(root)
    failures.extend(messages)

    checks["no_local_secrets_or_runtime_data"], messages = _check_source_hygiene(root)
    failures.extend(messages)

    checks["deployment_security_documented"], messages = _check_deployment_documentation(root)
    failures.extend(messages)

    return {
        "release": "DataForge Studio reporting release candidate",
        "root": str(root),
        "status": "passed" if all(checks.values()) else "failed",
        "checks": checks,
        "failures": failures,
    }


def main(argv: list[str] | None = None) -> int:
    """Run the audit and return a process exit code suitable for CI/QA."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root",
        type=Path,
        default=ROOT,
        help="Project root to audit (defaults to the parent of scripts/).",
    )
    args = parser.parse_args(argv)
    result = run_audit(args.root)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
