from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

from werkzeug.security import generate_password_hash

from app.database import connect, ensure_basic_user, init_db
from app.repositories import Repository


def _add_user(database_path, email, role="member", password="Correct-Horse-Battery-42"):
    user_id = uuid.uuid4().hex
    with connect(database_path) as connection:
        connection.execute(
            """INSERT INTO users
               (id,email,display_name,password_hash,auth_provider,role,is_active,
                session_version,created_at)
               VALUES(?,?,?,?, 'password', ?,1,?,?)""",
            (
                user_id,
                email,
                email.split("@", 1)[0],
                generate_password_hash(password, method="scrypt"),
                role,
                uuid.uuid4().hex,
                datetime.now(timezone.utc).isoformat(),
            ),
        )
    return user_id


def _dataset_record(dataset_id, filename):
    now = datetime.now(timezone.utc).isoformat()
    return {
        "id": dataset_id,
        "filename": filename,
        "stored_name": f"{dataset_id}.csv",
        "extension": "csv",
        "file_size": 12,
        "sha256": "test-digest",
        "row_count": 2,
        "column_count": 1,
        "created_at": now,
        "profile": {
            "row_count": 2,
            "column_count": 1,
            "memory_bytes": 16,
            "missing_cells": 0,
            "missing_percent": 0,
            "duplicate_rows": 0,
            "duplicate_percent": 0,
            "quality_score": 100,
            "quality_score_method": "Test fixture heuristic",
            "column_roles": {},
            "columns": [{
                "name": "value",
                "dtype": "int64",
                "role": "numeric",
                "missing_count": 0,
                "missing_percent": 0,
                "unique_count": 2,
                "statistics": {"mean": 1.5, "median": 1.5},
            }],
        },
    }


def _login(client, email, password="Correct-Horse-Battery-42"):
    response = client.get("/login")
    assert response.status_code == 200
    with client.session_transaction() as session:
        csrf = session["_dataforge_csrf_token"]
    return client.post(
        "/login",
        data={"email": email, "password": password, "csrf_token": csrf},
        follow_redirects=False,
    )


def _csrf(client):
    client.get("/workspace")
    with client.session_transaction() as session:
        return {"X-CSRFToken": session["_dataforge_csrf_token"]}


def test_account_login_scopes_dataset_report_and_history_routes(isolated_app_factory):
    app = isolated_app_factory()
    app.config["ACCESS_MODE"] = "accounts"
    first_email, second_email = "first@example.test", "second@example.test"
    first_id = _add_user(app.config["DATABASE_PATH"], first_email, role="admin")
    second_id = _add_user(app.config["DATABASE_PATH"], second_email)

    first_repo = Repository(app.config["DATABASE_PATH"], owner_id=first_id)
    second_repo = Repository(app.config["DATABASE_PATH"], owner_id=second_id)
    first_dataset = uuid.uuid4().hex
    second_dataset = uuid.uuid4().hex
    first_repo.create_dataset(_dataset_record(first_dataset, "first.csv"))
    second_repo.create_dataset(_dataset_record(second_dataset, "second.csv"))

    second_job = uuid.uuid4().hex
    job_created = datetime.now(timezone.utc).isoformat()
    second_repo.create_job({
        "id": second_job,
        "dataset_id": second_dataset,
        "status": "queued",
        "progress": 0,
        "stage": "queued",
        "config": {"analysis_mode": "automatic"},
        "created_at": job_created,
        "updated_at": job_created,
    })

    first_run = uuid.uuid4().hex
    second_run = uuid.uuid4().hex
    now = datetime.now(timezone.utc).isoformat()
    for owner_repo, dataset_id, run_id in (
        (first_repo, first_dataset, first_run),
        (second_repo, second_dataset, second_run),
    ):
        owner_repo.save_run({
            "id": run_id,
            "dataset_id": dataset_id,
            "job_id": None,
            "analysis_mode": "automatic",
            "config": {},
            "result": {"summary": {"analysed_rows": 2}},
            "created_at": now,
        })
        owner_repo.save_report({
            "id": run_id,
            "run_id": run_id,
            "dataset_id": dataset_id,
            "title": "Owner report",
            "created_at": now,
        })

    client = app.test_client()
    login = _login(client, first_email)
    assert login.status_code == 302
    assert login.headers["Location"].endswith("/workspace")

    listed = client.get("/api/v1/datasets")
    assert listed.status_code == 200
    assert [item["id"] for item in listed.get_json()["datasets"]] == [first_dataset]
    assert client.get(f"/datasets/{first_dataset}").status_code == 200
    assert client.get(f"/datasets/{second_dataset}").status_code == 404
    assert client.get(f"/api/v1/jobs/{second_job}").status_code == 404
    assert client.post(
        f"/api/v1/jobs/{second_job}/cancel",
        headers=_csrf(client),
    ).status_code == 404
    assert client.post(
        f"/api/v1/jobs/{second_job}/retry",
        headers=_csrf(client),
    ).status_code == 404
    assert client.delete(
        f"/api/v1/datasets/{second_dataset}",
        headers=_csrf(client),
    ).status_code == 404

    reports = client.get("/api/v1/reports")
    assert reports.status_code == 200
    assert [item["run_id"] for item in reports.get_json()["reports"]] == [first_run]
    assert client.get(f"/api/v1/reports/{second_run}").status_code == 404
    history = client.get("/api/v1/history")
    assert history.status_code == 200
    assert [item["id"] for item in history.get_json()["runs"]] == [first_run]

    # Dataset read, export and report-download routes must not expose
    # another user's records or filesystem-backed report artifacts.
    assert client.get(f"/api/v1/datasets/{second_dataset}/preview").status_code == 404
    assert client.get(f"/api/v1/datasets/{second_dataset}/records").status_code == 404
    assert client.get(f"/api/v1/datasets/{second_dataset}/export").status_code == 404

    from pathlib import Path
    foreign_report_dir = Path(app.config["REPORT_FOLDER"]) / second_run
    foreign_report_dir.mkdir(parents=True, exist_ok=True)
    for kind in ("pdf", "xlsx", "html", "json"):
        (foreign_report_dir / f"report.{kind}").write_bytes(b"foreign report")
        assert client.get(
            f"/api/v1/reports/{second_run}/download/{kind}"
        ).status_code == 404

    logout = client.post("/logout", headers=_csrf(client))
    assert logout.status_code == 302
    assert logout.headers["Location"].endswith("/login")
    assert client.get("/workspace").status_code == 302


def test_account_session_version_change_revokes_existing_session(isolated_app_factory):
    app = isolated_app_factory()
    app.config["ACCESS_MODE"] = "accounts"
    email = "revoked@example.test"
    user_id = _add_user(app.config["DATABASE_PATH"], email)
    client = app.test_client()
    assert _login(client, email).status_code == 302
    assert client.get("/workspace").status_code == 200

    with connect(app.config["DATABASE_PATH"]) as connection:
        connection.execute(
            "UPDATE users SET session_version=? WHERE id=?",
            (uuid.uuid4().hex, user_id),
        )

    response = client.get("/workspace")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")


def test_account_login_throttles_repeated_invalid_passwords(isolated_app_factory):
    app = isolated_app_factory()
    app.config["ACCESS_MODE"] = "accounts"
    _add_user(app.config["DATABASE_PATH"], "throttle@example.test")
    client = app.test_client()
    client.get("/login")
    for _ in range(8):
        with client.session_transaction() as session:
            csrf = session["_dataforge_csrf_token"]
        response = client.post(
            "/login",
            data={
                "email": "throttle@example.test",
                "password": "incorrect-password",
                "csrf_token": csrf,
            },
        )
        assert response.status_code == 401
    with client.session_transaction() as session:
        csrf = session["_dataforge_csrf_token"]
    blocked = client.post(
        "/login",
        data={
            "email": "throttle@example.test",
            "password": "incorrect-password",
            "csrf_token": csrf,
        },
    )
    assert blocked.status_code == 429


def test_production_public_mode_has_no_login_and_isolates_guest_workspaces(isolated_app_factory):
    app = isolated_app_factory({
        "ENVIRONMENT": "production",
        "SECRET_KEY": "production-secret-key-that-is-at-least-32-characters",
        "SESSION_COOKIE_SECURE": True,
        "DEBUG": False,
        "ACCESS_MODE": "public",
        "TRUSTED_PROXY_COUNT": 1,
        "USE_PROXY_FIX": True,
        "CSRF_ENABLED": True,
    })
    first = app.test_client()
    second = app.test_client()
    base_url = "https://dataforge.example.test"

    first_response = first.get("/workspace", base_url=base_url)
    second_response = second.get("/workspace", base_url=base_url)

    assert first_response.status_code == 200
    assert second_response.status_code == 200
    assert "WWW-Authenticate" not in first_response.headers
    assert "Secure" in first_response.headers.get("Set-Cookie", "")
    assert first.get("/login", base_url=base_url).status_code == 404

    with first.session_transaction(base_url=base_url) as first_session:
        first_owner = first_session["_dataforge_guest_user_id"]
    with second.session_transaction(base_url=base_url) as second_session:
        second_owner = second_session["_dataforge_guest_user_id"]
    assert first_owner != second_owner
    assert first_owner.startswith("guest_")
    assert second_owner.startswith("guest_")

    first_dataset = uuid.uuid4().hex
    Repository(app.config["DATABASE_PATH"], owner_id=first_owner).create_dataset(
        _dataset_record(first_dataset, "first-visitor.csv")
    )

    first_listing = first.get("/api/v1/datasets", base_url=base_url)
    second_listing = second.get("/api/v1/datasets", base_url=base_url)
    assert [item["id"] for item in first_listing.get_json()["datasets"]] == [first_dataset]
    assert second_listing.get_json()["datasets"] == []
    assert first.get(f"/datasets/{first_dataset}", base_url=base_url).status_code == 200
    assert second.get(f"/datasets/{first_dataset}", base_url=base_url).status_code == 404

    # Public access still requires a session CSRF token for state changes.
    rejected = first.post(
        "/api/v1/analysis",
        json={"dataset_id": first_dataset, "config": {}},
        base_url=base_url,
    )
    assert rejected.status_code == 400
    assert rejected.get_json()["error"].startswith("CSRF token missing or invalid")


def test_basic_auth_migration_assigns_legacy_unowned_rows_to_shared_owner(tmp_path):
    database_path = tmp_path / "legacy.sqlite3"
    init_db(database_path)
    record = _dataset_record("a" * 32, "legacy.csv")
    # A dataset created before the account migration has a NULL owner.
    Repository(database_path).create_dataset(record)

    owner_id = ensure_basic_user(database_path, "legacy-admin")
    with connect(database_path) as connection:
        row = connection.execute(
            "SELECT owner_id FROM datasets WHERE id=?",
            (record["id"],),
        ).fetchone()
    assert row["owner_id"] == owner_id
    assert Repository(database_path, owner_id=owner_id).get_dataset(record["id"]) is not None
    assert Repository(database_path, owner_id="different-owner").get_dataset(record["id"]) is None


def test_legacy_database_migration_preserves_dataset_and_adds_owner_column(tmp_path):
    import sqlite3

    database_path = tmp_path / "pre-ownership.sqlite3"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """CREATE TABLE datasets (
                id TEXT PRIMARY KEY, filename TEXT NOT NULL, stored_name TEXT NOT NULL,
                extension TEXT NOT NULL, file_size INTEGER NOT NULL, sha256 TEXT NOT NULL,
                row_count INTEGER NOT NULL, column_count INTEGER NOT NULL,
                created_at TEXT NOT NULL, profile_json TEXT NOT NULL
            )"""
        )
        connection.execute(
            """INSERT INTO datasets
               (id,filename,stored_name,extension,file_size,sha256,row_count,
                column_count,created_at,profile_json)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                "b" * 32, "retained.csv", "retained.csv", "csv", 12,
                "legacy-digest", 2, 1, "2026-12-19T00:00:00+00:00",
                '{"row_count":2,"columns":[]}',
            ),
        )

    init_db(database_path)
    owner_id = ensure_basic_user(database_path, "migration-admin")
    with connect(database_path) as connection:
        row = connection.execute(
            "SELECT filename,owner_id FROM datasets WHERE id=?",
            ("b" * 32,),
        ).fetchone()
        indexes = {
            item["name"] for item in connection.execute(
                "PRAGMA index_list(datasets)"
            ).fetchall()
        }
    assert row["filename"] == "retained.csv"
    assert row["owner_id"] == owner_id
    assert "idx_datasets_owner_created" in indexes



def test_job_records_and_cancel_requests_are_owner_scoped(isolated_app_factory):
    from datetime import datetime, timezone

    app = isolated_app_factory()
    owner_a = _add_user(app.config["DATABASE_PATH"], "job-owner-a@example.test", role="admin")
    owner_b = _add_user(app.config["DATABASE_PATH"], "job-owner-b@example.test")
    repo_a = Repository(app.config["DATABASE_PATH"], owner_id=owner_a)
    repo_b = Repository(app.config["DATABASE_PATH"], owner_id=owner_b)
    dataset_id = uuid.uuid4().hex
    repo_a.create_dataset(_dataset_record(dataset_id, "owned.csv"))
    now = datetime.now(timezone.utc).isoformat()
    job_id = uuid.uuid4().hex
    repo_a.create_job({
        "id": job_id,
        "dataset_id": dataset_id,
        "status": "queued",
        "progress": 0,
        "stage": "queued",
        "config": {"analysis_mode": "automatic"},
        "created_at": now,
        "updated_at": now,
    })

    assert repo_a.get_job(job_id)["owner_id"] == owner_a
    assert repo_b.get_job(job_id) is None
    assert repo_b.request_job_cancel(job_id) is None
    assert repo_a.get_job(job_id)["status"] == "queued"
    assert repo_a.request_job_cancel(job_id) == "cancelled"
    assert repo_b.list_jobs() == []



def test_switching_to_basic_mode_collapses_accounts_into_one_shared_owner(tmp_path):
    database_path = tmp_path / "shared-basic.sqlite3"
    init_db(database_path)
    account_owner = _add_user(database_path, "account-owner@example.test", role="admin")
    record = _dataset_record("c" * 32, "account-data.csv")
    Repository(database_path, owner_id=account_owner).create_dataset(record)

    shared_owner = ensure_basic_user(database_path, "shared-admin")

    assert Repository(database_path, owner_id=shared_owner).get_dataset(record["id"]) is not None
    assert Repository(database_path, owner_id=account_owner).get_dataset(record["id"]) is None



def test_production_account_mode_rejects_plain_http(isolated_app_factory):
    app = isolated_app_factory()
    app.config["ACCESS_MODE"] = "accounts"
    app.config["ENVIRONMENT"] = "production"
    client = app.test_client()

    insecure = client.get("/login", base_url="http://dataforge.example.test")
    secure = client.get("/login", base_url="https://dataforge.example.test")

    assert insecure.status_code == 400
    assert b"HTTPS is required" in insecure.data
    assert secure.status_code == 200
