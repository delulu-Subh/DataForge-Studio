from __future__ import annotations

import gc
import os
import warnings
from pathlib import Path

import pytest


def test_readiness_endpoint_confirms_writable_storage(isolated_app_factory):
    client = isolated_app_factory().test_client()

    response = client.get("/ready")

    assert response.status_code == 200
    assert response.get_json() == {
        "status": "ready",
        "checks": {"storage": "ok", "database": "ok"},
    }


def test_health_is_liveness_and_ready_is_separate(isolated_app_factory):
    client = isolated_app_factory().test_client()

    assert client.get("/health").status_code == 200
    assert client.get("/ready").status_code == 200


def test_readiness_fails_closed_when_storage_probe_fails(
    isolated_app_factory, monkeypatch
):
    def fail_probe(*args, **kwargs):
        raise OSError("simulated storage failure")

    monkeypatch.setattr("tempfile.NamedTemporaryFile", fail_probe)
    client = isolated_app_factory().test_client()

    response = client.get("/ready")

    assert response.status_code == 503
    assert response.get_json() == {
        "status": "not_ready",
        "checks": {"storage": "failed", "database": "not_checked"},
    }


def test_waitress_runner_refuses_to_start_outside_production(monkeypatch):
    from run_waitress import main

    monkeypatch.delenv("DATAFORGE_ENV", raising=False)
    with pytest.raises(SystemExit, match="DATAFORGE_ENV=production"):
        main()


def test_waitress_runner_requires_basic_auth_and_trusted_proxy(monkeypatch):
    from run_waitress import main

    monkeypatch.setenv("DATAFORGE_ENV", "production")
    monkeypatch.setenv("DATAFORGE_ACCESS_MODE", "basic")
    monkeypatch.setenv("DATAFORGE_TRUSTED_PROXY_COUNT", "0")
    with pytest.raises(SystemExit, match="TRUSTED_PROXY_COUNT >= 1"):
        main()


def test_readiness_fails_when_sqlite_database_is_corrupt(isolated_app_factory):
    app = isolated_app_factory()
    database_path = Path(app.config["DATABASE_PATH"])
    database_path.write_bytes(b"not a sqlite database")

    response = app.test_client().get("/ready")

    assert response.status_code == 503
    assert response.get_json() == {
        "status": "not_ready",
        "checks": {"storage": "ok", "database": "failed"},
    }


def test_repeated_readiness_calls_close_sqlite_connections(isolated_app_factory):
    app = isolated_app_factory()
    client = app.test_client()

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ResourceWarning)
        for _ in range(120):
            response = client.get("/ready")
            assert response.status_code == 200
        gc.collect()

    leaked = [
        str(item.message)
        for item in caught
        if issubclass(item.category, ResourceWarning)
        and "unclosed database" in str(item.message).lower()
    ]
    assert not leaked, leaked


def test_readiness_corrupt_database_path_does_not_leak_connection(
    isolated_app_factory,
):
    app = isolated_app_factory()
    Path(app.config["DATABASE_PATH"]).write_bytes(b"not a sqlite database")
    client = app.test_client()

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ResourceWarning)
        for _ in range(5):
            assert client.get("/ready").status_code == 503
        gc.collect()

    leaked = [
        str(item.message)
        for item in caught
        if issubclass(item.category, ResourceWarning)
        and "unclosed database" in str(item.message).lower()
    ]
    assert not leaked, leaked



def test_wsgi_entrypoint_accepts_individual_accounts_mode(monkeypatch):
    import runpy
    import app as app_package

    monkeypatch.setenv("DATAFORGE_ENV", "production")
    monkeypatch.setenv("DATAFORGE_ACCESS_MODE", "accounts")
    monkeypatch.setenv("DATAFORGE_TRUSTED_PROXY_COUNT", "1")
    monkeypatch.setenv("DATAFORGE_USE_PROXY_FIX", "1")
    monkeypatch.setattr(app_package, "create_app", lambda: "test-application")

    namespace = runpy.run_path(str(Path(__file__).resolve().parents[2] / "wsgi.py"))

    assert namespace["app"] == "test-application"


def test_wsgi_entrypoint_accepts_anonymous_public_mode(monkeypatch):
    import runpy
    import app as app_package

    monkeypatch.setenv("DATAFORGE_ENV", "production")
    monkeypatch.setenv("DATAFORGE_ACCESS_MODE", "public")
    monkeypatch.setenv("DATAFORGE_TRUSTED_PROXY_COUNT", "1")
    monkeypatch.setenv("DATAFORGE_USE_PROXY_FIX", "1")
    monkeypatch.setattr(app_package, "create_app", lambda: "public-test-application")

    namespace = runpy.run_path(str(Path(__file__).resolve().parents[2] / "wsgi.py"))

    assert namespace["app"] == "public-test-application"



def test_account_provisioning_cli_uses_application_database_path(
    monkeypatch, tmp_path
):
    import getpass
    import runpy
    import sys

    database_path = tmp_path / "production-instance" / "database.sqlite3"
    monkeypatch.setenv("DATAFORGE_DATABASE", str(database_path))
    monkeypatch.setattr(getpass, "getpass", lambda _prompt: "a-secure-password-123")
    script = Path(__file__).resolve().parents[2] / "ops" / "create_dataforge_user.py"
    monkeypatch.setattr(
        sys,
        "argv",
        [str(script), "--email", "admin@example.test", "--role", "admin"],
    )

    namespace = runpy.run_path(str(script), run_name="dataforge_account_provision_test")
    assert namespace["main"]() == 0

    from app.database import connect

    with connect(database_path) as connection:
        row = connection.execute(
            "SELECT email,role,auth_provider FROM users WHERE email=?",
            ("admin@example.test",),
        ).fetchone()
    assert row["email"] == "admin@example.test"
    assert row["role"] == "admin"
    assert row["auth_provider"] == "password"



def test_waitress_runner_starts_accounts_mode_with_waitress_proxy_trust(monkeypatch):
    import sys
    import types
    from types import SimpleNamespace
    import app as app_package
    from run_waitress import main

    monkeypatch.setenv("DATAFORGE_ENV", "production")
    monkeypatch.setenv("DATAFORGE_ACCESS_MODE", "accounts")
    monkeypatch.setenv("DATAFORGE_TRUSTED_PROXY_COUNT", "1")
    monkeypatch.setenv("DATAFORGE_PORT", "8080")

    served = {}
    fake_app = SimpleNamespace(
        config={"MAX_CONTENT_LENGTH": 26 * 1024 * 1024},
        logger=SimpleNamespace(info=lambda *_args, **_kwargs: None),
    )
    waitress_module = types.ModuleType("waitress")
    waitress_module.serve = lambda application, **kwargs: served.update(
        {"application": application, **kwargs}
    )
    monkeypatch.setitem(sys.modules, "waitress", waitress_module)
    monkeypatch.setattr(app_package, "create_app", lambda: fake_app)

    assert main() == 0
    assert os.environ["DATAFORGE_USE_PROXY_FIX"] == "0"
    assert os.environ["DATAFORGE_PROXY_TRUSTED_BY_WAITRESS"] == "1"
    assert served["application"] is fake_app
    assert served["host"] == "127.0.0.1"
    assert served["trusted_proxy"] == "127.0.0.1"
    assert served["trusted_proxy_count"] == 1
    assert served["trusted_proxy_headers"] == {"x-forwarded-for", "x-forwarded-proto"}
