from pathlib import Path

from scripts.build_release import collect_release_files, validate_archive_names


ROOT = Path(__file__).resolve().parents[2]


def test_release_allowlist_keeps_active_code_and_excludes_runtime_and_legacy():
    relative = {path.relative_to(ROOT).as_posix() for path in collect_release_files()}
    assert "app/__init__.py" in relative
    assert "app/security.py" in relative
    assert "app/data/readers.py" in relative
    assert "app/web/templates/auth/login.html" in relative
    assert "ops/create_dataforge_user.py" in relative
    assert "tests/current/test_multi_user_ownership.py" in relative
    assert "docs/PREMIUM_EXPERIENCE.md" in relative
    assert "docs/ANONYMOUS_WORKSPACE_RETENTION.md" in relative
    assert "docs/DATASET_PARSER_LIMITS.md" in relative
    assert "docs/BACKUP_RESTORE.md" in relative
    assert "docs/MAINTENANCE_MONITORING.md" in relative
    assert "scripts/dataforge_maintenance_report.py" in relative
    assert "scripts/check_sqlite_integrity.py" in relative
    assert "scripts/benchmark_csv_parser.py" in relative
    assert "scripts/benchmark_explorer_sort.py" in relative
    assert "scripts/benchmark_upload_api.py" in relative
    assert "scripts/fuzz_dataset_readers.py" in relative
    assert "docs/PARSER_LOAD_BENCHMARK.md" in relative
    assert "docs/EXPLORER_SORT_BENCHMARK.md" in relative
    assert "docs/UPLOAD_API_BENCHMARK.md" in relative
    assert "docs/PARSER_FUZZING.md" in relative
    assert "ops/backup_integrity.ps1" in relative
    assert "scripts/test_backup_integrity.ps1" in relative
    assert "scripts/test_backup_restore_workflow.ps1" in relative
    assert "scripts/test_offsite_backup.ps1" in relative
    assert "ops/copy_backup_offsite.ps1" in relative
    assert "scripts/expire_guest_workspaces.py" in relative
    assert "tests/current/test_security_controls.py" in relative
    assert "scripts/build_release.py" in relative
    assert "scripts/update_release_manifest.py" in relative
    assert "scripts/test_restore_archive_validation.ps1" in relative
    assert ".python-version" in relative
    assert "render.yaml" in relative
    assert "requirements-render.txt" in relative
    assert ".github/workflows/ci.yml" in relative
    assert "docs/RENDER_DEPLOYMENT.md" in relative
    assert "ops/restore_archive_validation.ps1" in relative
    assert "tests/current/test_restore_archive_validation.py" in relative
    assert "tests/current/test_jobs.py" in relative
    assert "tests/current/test_job_capacity.py" in relative
    assert not any(path.startswith(("instance/", ".venv/", "artifacts/", "models/", "reports/")) for path in relative)
    assert not any(path.startswith(("app/services/", "app/routes/", "app/app/", "tests/legacy/")) for path in relative)
    assert not any(path.endswith((".sqlite3", ".pkl", ".joblib", ".pyc")) for path in relative)


def test_release_archive_name_validator_rejects_path_traversal_and_runtime_paths():
    valid = [
        "DATAFORGE/.python-version",
        "DATAFORGE/README.md",
        "DATAFORGE/app/__init__.py",
        "DATAFORGE/app/security.py",
        "DATAFORGE/app/data/readers.py",
        "DATAFORGE/tests/current/test_security_controls.py",
        "DATAFORGE/tests/current/test_job_capacity.py",
        "DATAFORGE/tests/current/test_analysis.py",
        "DATAFORGE/tests/current/test_reporting.py",
        "DATAFORGE/tests/current/test_frontend_contracts.py",
        "DATAFORGE/tests/current/test_web_integration.py",
        "DATAFORGE/tests/current/test_multi_user_ownership.py",
        "DATAFORGE/app/web/templates/auth/login.html",
        "DATAFORGE/ops/create_dataforge_user.py",
        "DATAFORGE/pyproject.toml",
        "DATAFORGE/render.yaml",
        "DATAFORGE/requirements-render.txt",
        "DATAFORGE/.github/workflows/ci.yml",
        "DATAFORGE/docs/RENDER_DEPLOYMENT.md",
        "DATAFORGE/scripts/update_release_manifest.py",
        "DATAFORGE/scripts/test_backup_integrity.ps1",
        "DATAFORGE/scripts/test_backup_restore_workflow.ps1",
        "DATAFORGE/scripts/test_offsite_backup.ps1",
        "DATAFORGE/ops/copy_backup_offsite.ps1",
        "DATAFORGE/scripts/expire_guest_workspaces.py",
        "DATAFORGE/ops/backup_integrity.ps1",
        "DATAFORGE/docs/DATASET_PARSER_LIMITS.md",
        "DATAFORGE/docs/ANONYMOUS_WORKSPACE_RETENTION.md",
        "DATAFORGE/docs/BACKUP_RESTORE.md",
        "DATAFORGE/docs/MAINTENANCE_MONITORING.md",
        "DATAFORGE/scripts/dataforge_maintenance_report.py",
        "DATAFORGE/scripts/check_sqlite_integrity.py",
        "DATAFORGE/scripts/benchmark_csv_parser.py",
        "DATAFORGE/scripts/benchmark_explorer_sort.py",
        "DATAFORGE/scripts/benchmark_upload_api.py",
        "DATAFORGE/scripts/fuzz_dataset_readers.py",
        "DATAFORGE/docs/PARSER_LOAD_BENCHMARK.md",
        "DATAFORGE/docs/EXPLORER_SORT_BENCHMARK.md",
        "DATAFORGE/docs/UPLOAD_API_BENCHMARK.md",
        "DATAFORGE/docs/PARSER_FUZZING.md",
    ]
    validate_archive_names(valid)

    import pytest
    with pytest.raises(RuntimeError, match="Unsafe path"):
        validate_archive_names(valid + ["DATAFORGE/../../secret.txt"])

    with pytest.raises(RuntimeError, match="Forbidden runtime or legacy path"):
        validate_archive_names(valid + ["DATAFORGE/instance/database.sqlite3"])



def test_release_contains_account_bootstrap_and_ownership_contracts():
    from scripts.build_release import collect_release_files

    names = {path.relative_to(ROOT).as_posix() for path in collect_release_files()}
    assert "ops/create_dataforge_user.py" in names
    assert "app/web/templates/auth/login.html" in names
    assert "tests/current/test_multi_user_ownership.py" in names
    assert "docs/PREMIUM_EXPERIENCE.md" in names
