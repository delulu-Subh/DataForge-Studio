from __future__ import annotations

import base64
from pathlib import Path

import pytest

def _test_app(isolated_app_factory, **overrides):
    configuration = {
        "SECRET_KEY": "security-test-secret-key-at-least-32-bytes",
        "CSRF_ENABLED": True,
    }
    configuration.update(overrides)
    return isolated_app_factory(configuration)


def test_csrf_rejects_state_changing_request_without_token(isolated_app_factory):
    client = _test_app(isolated_app_factory).test_client()
    response = client.post("/datasets", data={}, content_type="multipart/form-data")
    assert response.status_code == 400
    assert b"CSRF token missing or invalid" in response.data


def test_csrf_accepts_session_token_from_form(isolated_app_factory):
    client = _test_app(isolated_app_factory).test_client()
    page = client.get("/datasets")
    assert page.status_code == 200
    assert b'name="csrf_token"' in page.data

    with client.session_transaction() as sess:
        token = sess["_dataforge_csrf_token"]

    response = client.post(
        "/datasets",
        data={"csrf_token": token},
        content_type="multipart/form-data",
    )
    assert response.status_code == 400
    assert b"CSRF token missing or invalid" not in response.data
    assert b"Choose at least one file" in response.data


def test_disabled_prediction_compatibility_endpoint_returns_503_without_csrf(isolated_app_factory):
    client = _test_app(isolated_app_factory).test_client()
    response = client.post(
        "/api/v1/models/00000000000000000000000000000000/predict",
        json={"records": []},
    )
    assert response.status_code == 503
    assert b"CSRF token missing or invalid" not in response.data


def test_default_access_mode_rejects_non_loopback_clients(isolated_app_factory):
    client = _test_app(isolated_app_factory).test_client()
    response = client.get("/health", environ_base={"REMOTE_ADDR": "198.51.100.10"})
    assert response.status_code == 403


def test_basic_access_requires_https_and_valid_credentials(isolated_app_factory):
    app = _test_app(
        isolated_app_factory,
        ACCESS_MODE="basic",
        ACCESS_USERNAME="dataforge",
        ACCESS_PASSWORD="a-strong-test-password-with-32-chars",
    )
    client = app.test_client()
    insecure = client.get("/health", base_url="http://dataforge.test", environ_base={"REMOTE_ADDR": "198.51.100.10"})
    assert insecure.status_code == 400
    response = client.get("/health", base_url="https://dataforge.test", environ_base={"REMOTE_ADDR": "198.51.100.10"})
    assert response.status_code == 401
    assert "WWW-Authenticate" in response.headers

    credentials = base64.b64encode(b"dataforge:a-strong-test-password-with-32-chars").decode("ascii")
    response = client.get(
        "/health",
        base_url="https://dataforge.test",
        environ_base={"REMOTE_ADDR": "198.51.100.10"},
        headers={"Authorization": f"Basic {credentials}"},
    )
    assert response.status_code == 200


def test_basic_mode_readiness_exception_is_opt_in_and_limited_to_get_ready(
    isolated_app_factory,
):
    password = "a-strong-test-password-with-32-chars"

    enabled_app = _test_app(
        isolated_app_factory,
        ACCESS_MODE="basic",
        ACCESS_USERNAME="dataforge",
        ACCESS_PASSWORD=password,
        HEALTHCHECK_AUTH_EXEMPT=True,
    )
    client = enabled_app.test_client()

    # The platform probe can reach readiness without Basic credentials or HTTPS.
    readiness = client.get(
        "/ready",
        base_url="http://dataforge.test",
        environ_base={"REMOTE_ADDR": "198.51.100.10"},
    )
    assert readiness.status_code == 200, readiness.get_data(as_text=True)
    assert readiness.get_json()["status"] == "ready"
    assert readiness.get_json()["checks"] == {
        "storage": "ok",
        "database": "ok",
    }

    # The exception must not weaken ordinary application routes or /health.
    for path in ("/health", "/datasets"):
        protected = client.get(path, base_url="https://dataforge.test")
        assert protected.status_code == 401
        assert "WWW-Authenticate" in protected.headers

    # Only GET is exempt; a state-changing method is still authenticated.
    non_get = client.post("/ready", base_url="https://dataforge.test")
    assert non_get.status_code == 401

    # Without the explicit setting, even GET /ready remains protected.
    disabled_app = _test_app(
        isolated_app_factory,
        ACCESS_MODE="basic",
        ACCESS_USERNAME="dataforge",
        ACCESS_PASSWORD=password,
        HEALTHCHECK_AUTH_EXEMPT=False,
    )
    disabled_probe = disabled_app.test_client().get(
        "/ready",
        base_url="https://dataforge.test",
    )
    assert disabled_probe.status_code == 401


def test_production_fails_closed_without_strong_secret(isolated_app_factory):
    with pytest.raises(RuntimeError, match="DATAFORGE_SECRET_KEY"):
        isolated_app_factory({
            "ENVIRONMENT": "production",
            "SECRET_KEY": None,
            "SESSION_COOKIE_SECURE": True,
        })


def test_production_requires_secure_session_cookie(isolated_app_factory):
    with pytest.raises(RuntimeError, match="SESSION_COOKIE_SECURE"):
        isolated_app_factory({
            "ENVIRONMENT": "production",
            "SECRET_KEY": "production-test-secret-key-is-long-enough-123",
            "SESSION_COOKIE_SECURE": False,
        })


def test_response_includes_baseline_security_headers(isolated_app_factory):
    response = _test_app(isolated_app_factory).test_client().get("/health")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]


def test_basic_mode_rejects_weak_password_at_startup(isolated_app_factory):
    with pytest.raises(RuntimeError, match="at least 24 characters"):
        isolated_app_factory({
            "ACCESS_MODE": "basic",
            "ACCESS_PASSWORD": "too-short",
        })


def test_basic_mode_requires_password_before_app_starts(isolated_app_factory):
    with pytest.raises(RuntimeError, match="DATAFORGE_ACCESS_PASSWORD"):
        isolated_app_factory({
            "ACCESS_MODE": "basic",
            "ACCESS_PASSWORD": None,
        })


def test_forwarded_client_is_trusted_only_when_proxy_count_is_configured(isolated_app_factory):
    default_client = _test_app(isolated_app_factory).test_client()
    default_response = default_client.get(
        "/health",
        environ_base={"REMOTE_ADDR": "127.0.0.1"},
        headers={"X-Forwarded-For": "198.51.100.50"},
    )
    assert default_response.status_code == 200

    trusted_client = _test_app(
        isolated_app_factory, TRUSTED_PROXY_COUNT=1
    ).test_client()
    trusted_response = trusted_client.get(
        "/health",
        environ_base={"REMOTE_ADDR": "127.0.0.1"},
        headers={"X-Forwarded-For": "198.51.100.50"},
    )
    assert trusted_response.status_code == 403


def test_production_rejects_disabled_csrf(isolated_app_factory):
    with pytest.raises(RuntimeError, match="DATAFORGE_CSRF_ENABLED=1"):
        isolated_app_factory({
            "ENVIRONMENT": "production",
            "SECRET_KEY": "production-test-secret-key-is-long-enough-123",
            "SESSION_COOKIE_SECURE": True,
            "DEBUG": False,
            "ACCESS_MODE": "basic",
            "ACCESS_USERNAME": "dataforge-admin",
            "ACCESS_PASSWORD": "production-basic-password-long-enough-123",
            "TRUSTED_PROXY_COUNT": 1,
            "CSRF_ENABLED": False,
        })


def test_production_rejects_loopback_only_access_mode(isolated_app_factory):
    with pytest.raises(RuntimeError, match="DATAFORGE_ACCESS_MODE=basic, accounts, or public"):
        isolated_app_factory({
            "ENVIRONMENT": "production",
            "SECRET_KEY": "production-test-secret-key-is-long-enough-123",
            "SESSION_COOKIE_SECURE": True,
            "DEBUG": False,
            "ACCESS_MODE": "local",
            "CSRF_ENABLED": True,
        })


def test_secure_response_includes_hsts_when_request_is_https(isolated_app_factory):
    app = _test_app(
        isolated_app_factory,
        ACCESS_MODE="basic",
        ACCESS_USERNAME="dataforge",
        ACCESS_PASSWORD="a-strong-test-password-with-32-chars",
    )
    credentials = base64.b64encode(b"dataforge:a-strong-test-password-with-32-chars").decode("ascii")
    response = app.test_client().get(
        "/health",
        base_url="https://dataforge.test",
        headers={"Authorization": f"Basic {credentials}"},
    )
    assert response.status_code == 200
    assert response.headers["Strict-Transport-Security"] == "max-age=31536000"


def test_api_rejects_cross_origin_mutation_even_with_valid_csrf(isolated_app_factory):
    client = _test_app(isolated_app_factory).test_client()
    client.get("/datasets")
    with client.session_transaction() as sess:
        token = sess["_dataforge_csrf_token"]

    response = client.post(
        "/api/v1/analysis",
        json={"dataset_id": "0" * 32, "config": {}},
        headers={"X-CSRFToken": token, "Origin": "https://attacker.example"},
    )

    assert response.status_code == 403
    assert response.get_json()["error"] == "cross_origin_request"


def test_production_configuration_requires_and_accepts_secure_controls(
    isolated_app_factory,
):
    app = isolated_app_factory({
        "ENVIRONMENT": "production",
        "SECRET_KEY": "production-test-secret-key-is-long-enough-123",
        "SESSION_COOKIE_SECURE": True,
        "DEBUG": False,
        "ACCESS_MODE": "basic",
        "ACCESS_USERNAME": "dataforge-admin",
        "ACCESS_PASSWORD": "production-basic-password-long-enough-123",
        "TRUSTED_PROXY_COUNT": 1,
        "USE_PROXY_FIX": True,
        "CSRF_ENABLED": True,
    })
    from werkzeug.middleware.proxy_fix import ProxyFix

    assert isinstance(app.wsgi_app, ProxyFix)

    credentials = base64.b64encode(
        b"dataforge-admin:production-basic-password-long-enough-123"
    ).decode("ascii")
    response = app.test_client().get(
        "/datasets",
        base_url="https://dataforge.test",
        environ_base={"REMOTE_ADDR": "198.51.100.25"},
        headers={"Authorization": f"Basic {credentials}"},
    )

    assert response.status_code == 200
    assert "Secure" in response.headers["Set-Cookie"]
    assert response.headers["Strict-Transport-Security"] == "max-age=31536000"


def test_ipv4_mapped_ipv6_loopback_is_recognised(isolated_app_factory):
    client = _test_app(isolated_app_factory).test_client()
    response = client.get("/health", environ_base={"REMOTE_ADDR": "::ffff:127.0.0.1"})
    assert response.status_code == 200


def test_csp_is_restrictive_and_uses_a_request_scoped_script_nonce(isolated_app_factory):
    import re

    app = _test_app(isolated_app_factory)
    client = app.test_client()
    dataset_id = "d" * 32
    from app.repositories import Repository

    Repository(app.config["DATABASE_PATH"]).create_dataset({
        "id": dataset_id,
        "filename": "sample.csv",
        "stored_name": f"{dataset_id}.csv",
        "extension": "csv",
        "file_size": 10,
        "sha256": "test-digest",
        "row_count": 2,
        "column_count": 1,
        "created_at": "2026-12-14T00:00:00+00:00",
        "profile": {"columns": [], "column_roles": {}},
    })

    response = client.get(f"/datasets/{dataset_id}/explorer")
    assert response.status_code == 200
    csp = response.headers["Content-Security-Policy"]
    assert "default-src 'self'" in csp
    assert "object-src 'none'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "form-action 'self'" in csp
    assert "script-src-attr 'none'" in csp
    assert "style-src 'self'" in csp
    assert "style-src-attr 'none'" in csp
    assert "img-src 'self' data: blob:" in csp
    assert "'unsafe-inline'" not in csp

    nonce_match = re.search(r"script-src 'self' 'nonce-([^']+)'", csp)
    assert nonce_match, csp
    nonce = nonce_match.group(1)
    html = response.get_data(as_text=True)
    assert f'<script nonce="{nonce}">window.DATAFORGE_DATASET_ID=' in html

    second_response = client.get(f"/datasets/{dataset_id}/explorer")
    second_csp = second_response.headers["Content-Security-Policy"]
    second_nonce = re.search(r"script-src 'self' 'nonce-([^']+)'", second_csp).group(1)
    assert second_nonce != nonce, "CSP nonces must not be reused across requests."


def test_private_responses_are_explicitly_non_cacheable(isolated_app_factory):
    client = _test_app(isolated_app_factory).test_client()

    for path in ("/health", "/settings", "/api/v1/datasets", "/not-a-real-route"):
        response = client.get(path)
        cache_control = response.headers.get("Cache-Control", "").lower()
        assert "private" in cache_control
        assert "no-store" in cache_control
        assert "max-age=0" in cache_control
        assert response.headers.get("Pragma") == "no-cache"
        assert response.headers.get("Expires") == "Thu, 01 Jan 1970 00:00:00 GMT"
        assert response.headers.get("Surrogate-Control") == "no-store"
        vary = {value.lower() for value in response.vary}
        assert {"cookie", "authorization"}.issubset(vary)


def test_dataset_quality_template_uses_no_inline_style_attribute(isolated_app_factory):
    app = _test_app(isolated_app_factory)
    dataset_id = "e" * 32
    from app.repositories import Repository

    Repository(app.config["DATABASE_PATH"]).create_dataset({
        "id": dataset_id,
        "filename": "sample.csv",
        "stored_name": f"{dataset_id}.csv",
        "extension": "csv",
        "file_size": 10,
        "sha256": "test-digest",
        "row_count": 2,
        "column_count": 1,
        "created_at": "2026-12-14T00:00:00+00:00",
        "profile": {
            "row_count": 2,
            "column_count": 1,
            "missing_cells": 0,
            "missing_percent": 0,
            "duplicate_rows": 0,
            "duplicate_percent": 0,
            "memory_bytes": 16,
            "columns": [],
            "column_roles": {},
            "quality_score": 100,
            "quality_score_method": "Test profile",
        },
    })

    response = app.test_client().get(f"/datasets/{dataset_id}")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'class="quality-progress"' in html
    assert "<progress" in html
    assert 'style="width:' not in html


def test_chart_download_helper_does_not_require_inline_style():
    from pathlib import Path

    project_root = Path(__file__).resolve().parents[2]
    chart_source = (project_root / "app" / "web" / "static" / "js" / "charts.js").read_text(encoding="utf-8")
    assert 'link.className = "download-helper"' in chart_source
    assert "link.style.display" not in chart_source


def test_standalone_html_report_inline_blocks_receive_response_nonce(isolated_app_factory):
    import re

    app = _test_app(isolated_app_factory)
    from datetime import datetime, timezone
    from app.repositories import Repository

    run_id = "f" * 32
    dataset_id = "e" * 32
    created_at = datetime.now(timezone.utc).isoformat()
    repository = Repository(app.config["DATABASE_PATH"])
    repository.create_dataset({
        "id": dataset_id,
        "filename": "nonce-test.csv",
        "stored_name": "nonce-test.csv",
        "extension": "csv",
        "file_size": 8,
        "sha256": "nonce-test-digest",
        "row_count": 1,
        "column_count": 1,
        "created_at": created_at,
        "profile": {"row_count": 1, "column_count": 1, "columns": []},
    })
    repository.save_run({
        "id": run_id,
        "dataset_id": dataset_id,
        "job_id": None,
        "analysis_mode": "automatic",
        "config": {},
        "result": {"summary": {}},
        "created_at": created_at,
    })
    report_dir = Path(app.config["REPORT_FOLDER"]) / run_id
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "report.html").write_text(
        "<!doctype html><html><head><style>.report{color:white}</style></head>"
        "<body><main class='report'>Report</main>"
        "<script>document.documentElement.dataset.reportReady='true';</script></body></html>",
        encoding="utf-8",
    )

    response = app.test_client().get(f"/api/v1/reports/{run_id}/download/html")

    assert response.status_code == 200
    csp = response.headers["Content-Security-Policy"]
    script_nonce = re.search(r"script-src 'self' 'nonce-([^']+)'", csp).group(1)
    style_nonce = re.search(r"style-src 'self' 'nonce-([^']+)'", csp).group(1)
    html = response.get_data(as_text=True)
    assert f'<style nonce="{style_nonce}">' in html
    assert f'<script nonce="{script_nonce}">' in html
    assert style_nonce == script_nonce
    assert "unsafe-inline" not in csp
    assert response.headers["Cache-Control"].startswith("private, no-store")
