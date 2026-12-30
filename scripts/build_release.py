"""Build a source-only DataForge Studio release archive from an explicit allowlist.

The builder never copies local runtime state, virtual environments, generated
artifacts, obsolete product generations, or user datasets. It does not delete or
move anything in the project tree.
"""
from __future__ import annotations

import argparse
import hashlib
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE_ROOT = "DATAFORGE"

ROOT_FILES = (
    ".python-version",
    ".env.example",
    ".gitignore",
    "README.md",
    "README_PRODUCTION.md",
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
)

ACTIVE_APP_FILES = (
    "__init__.py",
    "config.py",
    "database.py",
    "exports.py",
    "intelligence.py",
    "jobs.py",
    "observability.py",
    "reporting.py",
    "repositories.py",
    "security.py",
    "utils.py",
    "web.py",
)

DOC_FILES = (
    "ANALYTICAL_AUDIT.md",
    "RENDER_DEPLOYMENT.md",
    "API.md",
    "ARCHITECTURE.md",
    "BUILD_STATUS.md",
    "COMPONENT_TEST_MATRIX.md",
    "DEFECT_REGISTER.md",
    "FEATURES.md",
    "FEATURE_GUIDE.md",
    "RELEASE_QA.md",
    "PREMIUM_EXPERIENCE.md",
    "ANONYMOUS_WORKSPACE_RETENTION.md",
    "DATASET_PARSER_LIMITS.md",
    "BACKUP_RESTORE.md",
    "MAINTENANCE_MONITORING.md",
    "PARSER_LOAD_BENCHMARK.md",
    "EXPLORER_SORT_BENCHMARK.md",
    "UPLOAD_API_BENCHMARK.md",
    "PARSER_FUZZING.md",
    "REMEDIATION_SUMMARY.md",
    "TEST_REPORT.md",
    "UI_QA.md",
    "USER_GUIDE.md",
)

SCRIPT_FILES = (
    "build_release.py",
    "release_audit.py",
    "update_release_manifest.py",
    "run_qa_windows.ps1",
    "run_security_audit.ps1",
    "visual_audit.py",
    "test_restore_archive_validation.ps1",
    "test_backup_integrity.ps1",
    "test_backup_restore_workflow.ps1",
    "test_offsite_backup.ps1",
    "expire_guest_workspaces.py",
    "dataforge_maintenance_report.py",
    "check_sqlite_integrity.py",
    "benchmark_csv_parser.py",
    "benchmark_explorer_sort.py",
    "benchmark_upload_api.py",
    "fuzz_dataset_readers.py",
)

FORBIDDEN_ROOTS = {
    ".venv",
    ".pytest_cache",
    ".ruff_cache",
    "instance",
    "artifacts",
    "models",
    "reports",
    "data",
    "src",
    "experiments",
    "backups",
}
FORBIDDEN_PARTS = {
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "venv",
    "tests_backup_before_update_03",
    "legacy",
}
FORBIDDEN_SUFFIXES = {
    ".pyc",
    ".pyo",
    ".sqlite",
    ".sqlite3",
    ".db",
    ".pkl",
    ".pickle",
    ".joblib",
    ".log",
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_release_path(path: Path) -> bool:
    relative = path.relative_to(ROOT)
    parts = relative.parts
    if not parts or parts[0] in FORBIDDEN_ROOTS:
        return False
    if any(part in FORBIDDEN_PARTS for part in parts):
        return False
    if path.suffix.lower() in FORBIDDEN_SUFFIXES:
        return False
    if path.name == ".env":
        return False
    return path.is_file()


def collect_release_files() -> list[Path]:
    candidates: set[Path] = set()

    for relative in ROOT_FILES:
        candidates.add(ROOT / relative)

    for filename in ACTIVE_APP_FILES:
        candidates.add(ROOT / "app" / filename)

    for directory, patterns in (
        ("app/analysis", ("*.py",)),
        ("app/data", ("*.py",)),
        ("app/web/templates", ("*.html",)),
        ("app/web/static", ("*",)),
        ("tests/current", ("*.py",)),
        ("examples", ("*",)),
        ("ops", ("*.ps1",)),
    ):
        base = ROOT / directory
        for pattern in patterns:
            candidates.update(path for path in base.rglob(pattern) if path.is_file())

    candidates.add(ROOT / "tests" / "conftest.py")
    candidates.add(ROOT / ".github" / "workflows" / "ci.yml")
    for filename in DOC_FILES:
        candidates.add(ROOT / "docs" / filename)
    for filename in SCRIPT_FILES:
        candidates.add(ROOT / "scripts" / filename)
    candidates.add(ROOT / "ops" / "create_dataforge_user.py")

    missing = sorted(str(path.relative_to(ROOT)) for path in candidates if not path.is_file())
    if missing:
        raise FileNotFoundError("Required release files are missing: " + ", ".join(missing))

    selected = sorted(path for path in candidates if _safe_release_path(path))
    if not selected:
        raise RuntimeError("The release allowlist produced no files.")
    return selected


def _archive_name(path: Path) -> str:
    return f"{ARCHIVE_ROOT}/{path.relative_to(ROOT).as_posix()}"


def validate_archive_names(names: list[str]) -> None:
    required = {
        f"{ARCHIVE_ROOT}/app/__init__.py",
        f"{ARCHIVE_ROOT}/app/security.py",
        f"{ARCHIVE_ROOT}/app/data/readers.py",
        f"{ARCHIVE_ROOT}/tests/current/test_security_controls.py",
        f"{ARCHIVE_ROOT}/tests/current/test_job_capacity.py",
        f"{ARCHIVE_ROOT}/tests/current/test_analysis.py",
        f"{ARCHIVE_ROOT}/tests/current/test_reporting.py",
        f"{ARCHIVE_ROOT}/tests/current/test_frontend_contracts.py",
        f"{ARCHIVE_ROOT}/tests/current/test_web_integration.py",
        f"{ARCHIVE_ROOT}/tests/current/test_multi_user_ownership.py",
        f"{ARCHIVE_ROOT}/app/web/templates/auth/login.html",
        f"{ARCHIVE_ROOT}/ops/create_dataforge_user.py",
        f"{ARCHIVE_ROOT}/.python-version",
        f"{ARCHIVE_ROOT}/README.md",
        f"{ARCHIVE_ROOT}/pyproject.toml",
        f"{ARCHIVE_ROOT}/render.yaml",
        f"{ARCHIVE_ROOT}/requirements-render.txt",
        f"{ARCHIVE_ROOT}/.github/workflows/ci.yml",
        f"{ARCHIVE_ROOT}/docs/RENDER_DEPLOYMENT.md",
        f"{ARCHIVE_ROOT}/scripts/update_release_manifest.py",
        f"{ARCHIVE_ROOT}/scripts/test_backup_integrity.ps1",
        f"{ARCHIVE_ROOT}/scripts/test_backup_restore_workflow.ps1",
        f"{ARCHIVE_ROOT}/scripts/test_offsite_backup.ps1",
        f"{ARCHIVE_ROOT}/ops/copy_backup_offsite.ps1",
        f"{ARCHIVE_ROOT}/scripts/expire_guest_workspaces.py",
        f"{ARCHIVE_ROOT}/scripts/dataforge_maintenance_report.py",
        f"{ARCHIVE_ROOT}/docs/MAINTENANCE_MONITORING.md",
        f"{ARCHIVE_ROOT}/ops/backup_integrity.ps1",
        f"{ARCHIVE_ROOT}/docs/DATASET_PARSER_LIMITS.md",
        f"{ARCHIVE_ROOT}/docs/ANONYMOUS_WORKSPACE_RETENTION.md",
        f"{ARCHIVE_ROOT}/docs/BACKUP_RESTORE.md",
    }
    missing = sorted(required - set(names))
    if missing:
        raise RuntimeError("Release archive is missing required files: " + ", ".join(missing))

    for name in names:
        relative = Path(name.removeprefix(f"{ARCHIVE_ROOT}/"))
        if relative.is_absolute() or ".." in relative.parts:
            raise RuntimeError(f"Unsafe path in release archive: {name}")
        if relative.parts and relative.parts[0] in FORBIDDEN_ROOTS:
            raise RuntimeError(f"Forbidden runtime or legacy path in release archive: {name}")
        if any(part in FORBIDDEN_PARTS for part in relative.parts):
            raise RuntimeError(f"Forbidden cache or legacy path in release archive: {name}")
        if relative.suffix.lower() in FORBIDDEN_SUFFIXES:
            raise RuntimeError(f"Forbidden generated or binary file in release archive: {name}")
        if relative.name == ".env":
            raise RuntimeError("A local .env file must never be distributed.")


def build_release(output: Path) -> tuple[int, str, Path]:
    selected = collect_release_files()
    output = output.expanduser().resolve()
    checksum_path = output.with_suffix(output.suffix + ".sha256")
    if output.exists() or checksum_path.exists():
        raise FileExistsError(
            f"Refusing to overwrite an existing release artifact or checksum: {output}. "
            "Choose a new output name or move the old artifact yourself."
        )
    output.parent.mkdir(parents=True, exist_ok=True)

    manifest_lines = [
        "DataForge Studio source release manifest",
        f"Created UTC: {datetime.now(timezone.utc).isoformat()}",
        "Source scope: reporting-focused active product",
        f"Files: {len(selected)}",
        "",
        "Included files (SHA-256):",
    ]
    for path in selected:
        manifest_lines.append(f"{sha256_file(path)}  {path.relative_to(ROOT).as_posix()}")
    manifest_lines.extend(
        [
            "",
            "Excluded by design: .venv, instance data, uploads, datasets, SQLite databases,",
            "models, reports, exports, logs, caches, generated artifacts, duplicate legacy",
            "application generations, ML/AutoML service trees and historical test snapshots.",
            "The builder does not delete or modify these excluded source-workspace files.",
        ]
    )
    manifest = "\n".join(manifest_lines) + "\n"

    with zipfile.ZipFile(
        output,
        mode="x",
        compression=zipfile.ZIP_DEFLATED,
        compresslevel=6,
    ) as archive:
        for path in selected:
            archive.write(path, _archive_name(path))
        archive.writestr(f"{ARCHIVE_ROOT}/docs/RELEASE_MANIFEST.txt", manifest)

    with zipfile.ZipFile(output, "r") as archive:
        names = archive.namelist()
        validate_archive_names(names)
        bad_member = archive.testzip()
        if bad_member:
            output.unlink(missing_ok=True)
            raise RuntimeError(f"ZIP CRC validation failed for {bad_member}")

    digest = sha256_file(output)
    checksum_path.write_text(f"{digest}  {output.name}\n", encoding="utf-8")
    return len(names), digest, output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=ROOT / "dist" / "DataForge-Studio-Remediated.zip",
        help="Output ZIP path. Existing files are never overwritten.",
    )
    args = parser.parse_args(argv)

    try:
        count, digest, output = build_release(args.output)
    except (FileNotFoundError, FileExistsError, RuntimeError, OSError) as exc:
        print(f"Release build failed: {exc}", file=sys.stderr)
        return 2

    print(f"Release created: {output}")
    print(f"Archive entries: {count}")
    print(f"Size: {output.stat().st_size:,} bytes")
    print(f"SHA-256: {digest}")
    print(f"Checksum: {output.with_suffix(output.suffix + '.sha256')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
