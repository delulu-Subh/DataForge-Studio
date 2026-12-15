"""Regression tests for the DataForge reporting-release audit tool."""
from __future__ import annotations

import hashlib
from pathlib import Path

from scripts.release_audit import MANIFEST_PATH, REQUIRED_FILES, run_audit


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_valid_candidate(root: Path) -> Path:
    """Create a minimal, self-consistent release tree without Flask imports."""
    for relative in REQUIRED_FILES:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            continue
        path.write_text("release fixture\n", encoding="utf-8")

    (root / "pyproject.toml").write_text(
        '[project]\nname = "dataforge-studio"\n'
        'dependencies = ["Flask>=3.1", "Werkzeug>=3.1"]\n',
        encoding="utf-8",
    )
    (root / "requirements.txt").write_text(
        "Flask>=3.1\nWerkzeug>=3.1\n", encoding="utf-8"
    )
    (root / "requirements-production.txt").write_text(
        "-r requirements.txt\n", encoding="utf-8"
    )
    (root / "README.md").write_text(
        "Local access uses 127.0.0.1. Local mode is loopback connections only.\n",
        encoding="utf-8",
    )
    (root / "README_PRODUCTION.md").write_text(
        "Use HTTPS through a reverse proxy with Basic authentication. "
        "Waitress binds to 127.0.0.1.\n",
        encoding="utf-8",
    )
    marker = "DF-REMEDIATED-TEST-01"
    (root / "docs/RELEASE_QA.md").write_text(
        f"**Release marker:** `{marker}`\n", encoding="utf-8"
    )
    (root / "scripts/run_qa_windows.ps1").write_text(
        f'$ReleaseMarker = "{marker}"\n', encoding="utf-8"
    )
    (root / "docs/REMEDIATION_SUMMARY.md").write_text(
        f"**Remediation candidate:** `{marker}`\n", encoding="utf-8"
    )

    manifest_entries = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.relative_to(root).as_posix() == MANIFEST_PATH:
            continue
        manifest_entries.append(
            f"{_sha256(path)}  {path.relative_to(root).as_posix()}"
        )
    manifest = [
        "DataForge Studio source release manifest",
        "Created UTC: 2026-12-14T00:00:00+00:00",
        "Source scope: reporting-focused active product",
        f"Files: {len(manifest_entries)}",
        "",
        "Included files (SHA-256):",
        *manifest_entries,
        "",
        "Excluded by design: local runtime state and generated artifacts.",
        "",
    ]
    manifest_path = root / MANIFEST_PATH
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text("\n".join(manifest), encoding="utf-8")
    return root


def _refresh_manifest(root: Path) -> None:
    """Refresh the fixture manifest after a deliberate valid-file mutation."""
    manifest_path = root / MANIFEST_PATH
    entries = []
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.relative_to(root).as_posix() != MANIFEST_PATH:
            entries.append(f"{_sha256(path)}  {path.relative_to(root).as_posix()}")
    manifest_path.write_text(
        "\n".join(
            [
                "DataForge Studio source release manifest",
                "Created UTC: 2026-12-14T00:00:00+00:00",
                "Source scope: reporting-focused active product",
                f"Files: {len(entries)}",
                "",
                "Included files (SHA-256):",
                *entries,
                "",
                "Excluded by design: local runtime state and generated artifacts.",
                "",
            ]
        ),
        encoding="utf-8",
    )


def test_release_audit_accepts_current_dataforge_release_contract(tmp_path):
    root = _write_valid_candidate(tmp_path / "candidate")

    result = run_audit(root)

    assert result["status"] == "passed", result["failures"]
    assert all(result["checks"].values())
    assert "release_marker_consistent" in result["checks"]
    assert "release_manifest_valid" in result["checks"]


def test_release_audit_allows_post_extraction_audit_evidence(tmp_path):
    root = _write_valid_candidate(tmp_path / "candidate")
    evidence = root / "docs/audits/2026-12-14/release-review.md"
    evidence.parent.mkdir(parents=True, exist_ok=True)
    evidence.write_text("Owner-added audit evidence.\n", encoding="utf-8")

    result = run_audit(root)

    assert result["checks"]["release_manifest_valid"] is True
    assert result["status"] == "passed", result["failures"]


def test_release_audit_rejects_stale_or_modified_manifest_hash(tmp_path):
    root = _write_valid_candidate(tmp_path / "candidate")
    (root / "app/security.py").write_text("modified after release\n", encoding="utf-8")

    result = run_audit(root)

    assert result["checks"]["release_manifest_valid"] is False
    assert any("SHA-256 mismatch for app/security.py" in item for item in result["failures"])


def test_release_audit_rejects_unmanifested_application_source(tmp_path):
    root = _write_valid_candidate(tmp_path / "candidate")
    extra = root / "app/unreviewed_module.py"
    extra.write_text("SECRET = False\n", encoding="utf-8")

    result = run_audit(root)

    assert result["checks"]["release_manifest_valid"] is False
    assert any("Unmanifested project files" in item for item in result["failures"])


def test_release_audit_rejects_dependency_mismatch(tmp_path):
    root = _write_valid_candidate(tmp_path / "candidate")
    (root / "requirements.txt").write_text("Flask>=3.1\n", encoding="utf-8")
    _refresh_manifest(root)

    result = run_audit(root)

    assert result["checks"]["runtime_dependency_metadata_match"] is False
    assert any("Core dependency mismatch" in item for item in result["failures"])


def test_release_audit_rejects_release_marker_mismatch(tmp_path):
    root = _write_valid_candidate(tmp_path / "candidate")
    (root / "scripts/run_qa_windows.ps1").write_text(
        '$ReleaseMarker = "DF-OLD-V10-MARKER"\n', encoding="utf-8"
    )
    _refresh_manifest(root)

    result = run_audit(root)

    assert result["checks"]["release_marker_consistent"] is False
    assert any("Release marker mismatch" in item for item in result["failures"])


def test_release_audit_detects_local_secrets_outside_runtime_directory(tmp_path):
    root = _write_valid_candidate(tmp_path / "candidate")
    secret = root / "config/private/.env"
    secret.parent.mkdir(parents=True, exist_ok=True)
    secret.write_text("PASSWORD=do-not-ship\n", encoding="utf-8")
    _refresh_manifest(root)

    result = run_audit(root)

    assert result["checks"]["no_local_secrets_or_runtime_data"] is False
    assert any("config/private/.env" in item for item in result["failures"])


def test_release_audit_does_not_require_obsolete_v10_files(tmp_path):
    root = _write_valid_candidate(tmp_path / "candidate")

    result = run_audit(root)

    assert result["status"] == "passed", result["failures"]
    assert not any("V10" in failure for failure in result["failures"])


def test_release_audit_ignores_root_runtime_instance_and_qa_artifacts(tmp_path):
    root = _write_valid_candidate(tmp_path / "candidate")
    runtime_db = root / "instance/database/dataforge.sqlite3"
    runtime_db.parent.mkdir(parents=True, exist_ok=True)
    runtime_db.write_bytes(b"runtime database")
    qa_artifact = root / "artifacts/ui-audit/screenshot.png"
    qa_artifact.parent.mkdir(parents=True, exist_ok=True)
    qa_artifact.write_bytes(b"generated screenshot")

    result = run_audit(root)

    assert result["checks"]["no_local_secrets_or_runtime_data"] is True
    assert result["checks"]["release_manifest_valid"] is True
    assert result["status"] == "passed", result["failures"]
