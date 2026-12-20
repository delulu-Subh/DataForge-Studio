from __future__ import annotations

from datetime import datetime, timezone
import uuid

from app.repositories import Repository


def _dataset_record(dataset_id: str) -> dict:
    return {
        "id": dataset_id,
        "filename": "visitor-private.csv",
        "stored_name": f"{dataset_id}.csv",
        "extension": "csv",
        "file_size": 12,
        "sha256": "public-session-test-digest",
        "row_count": 2,
        "column_count": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "profile": {"columns": [], "column_roles": {}},
    }


def test_public_mode_opens_without_credentials_and_isolates_guest_workspaces(
    isolated_app_factory,
):
    app = isolated_app_factory({"ACCESS_MODE": "public"})
    visitor_a = app.test_client()
    visitor_b = app.test_client()

    response_a = visitor_a.get("/datasets")
    response_b = visitor_b.get("/datasets")

    assert response_a.status_code == 200
    assert response_b.status_code == 200
    assert "WWW-Authenticate" not in response_a.headers
    assert "WWW-Authenticate" not in response_b.headers

    with visitor_a.session_transaction() as session_a:
        owner_a = session_a["_dataforge_public_user_id"]
    with visitor_b.session_transaction() as session_b:
        owner_b = session_b["_dataforge_public_user_id"]

    assert owner_a.startswith("anonymous_")
    assert owner_b.startswith("anonymous_")
    assert owner_a != owner_b

    dataset_id = uuid.uuid4().hex
    Repository(app.config["DATABASE_PATH"], owner_id=owner_a).create_dataset(
        _dataset_record(dataset_id)
    )

    owned = visitor_a.get(f"/api/v1/datasets/{dataset_id}")
    hidden = visitor_b.get(f"/api/v1/datasets/{dataset_id}")
    visitor_b_listing = visitor_b.get("/api/v1/datasets")

    assert owned.status_code == 200
    assert hidden.status_code == 404
    assert visitor_b_listing.status_code == 200
    assert visitor_b_listing.get_json()["pagination"]["total"] == 0


def test_public_mode_preserves_csrf_protection(isolated_app_factory):
    client = isolated_app_factory({"ACCESS_MODE": "public"}).test_client()
    page = client.get("/datasets")
    assert page.status_code == 200

    missing_token = client.post("/api/v1/datasets/upload")
    assert missing_token.status_code == 400
    assert missing_token.get_json()["error"].startswith("CSRF token missing or invalid.")

    with client.session_transaction() as session:
        token = session["_dataforge_csrf_token"]

    with_token = client.post(
        "/api/v1/datasets/upload",
        headers={"X-CSRFToken": token},
    )
    assert with_token.status_code == 400
    assert with_token.get_json()["error"] == "missing_file"


def test_production_public_mode_requires_https_and_sets_secure_guest_cookie(
    isolated_app_factory,
):
    app = isolated_app_factory({
        "ENVIRONMENT": "production",
        "SECRET_KEY": "production-public-session-test-secret-key-123",
        "SESSION_COOKIE_SECURE": True,
        "DEBUG": False,
        "ACCESS_MODE": "public",
        "TRUSTED_PROXY_COUNT": 1,
        "USE_PROXY_FIX": True,
        "CSRF_ENABLED": True,
    })
    client = app.test_client()

    insecure = client.get("/datasets", base_url="http://dataforge.example.test")
    assert insecure.status_code == 400
    assert b"HTTPS is required" in insecure.data

    secure = client.get("/datasets", base_url="https://dataforge.example.test")
    assert secure.status_code == 200
    assert "WWW-Authenticate" not in secure.headers
    assert "Secure" in secure.headers["Set-Cookie"]
    assert secure.headers["Strict-Transport-Security"] == "max-age=31536000"


def test_public_health_probes_do_not_create_guest_accounts(isolated_app_factory):
    from app.database import connect

    app = isolated_app_factory({"ACCESS_MODE": "public"})
    client = app.test_client()

    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200

    with connect(app.config["DATABASE_PATH"]) as connection:
        count = connection.execute(
            "SELECT COUNT(*) FROM users WHERE auth_provider='anonymous'"
        ).fetchone()[0]

    assert count == 0
