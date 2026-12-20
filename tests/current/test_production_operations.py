from __future__ import annotations

import gc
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


def test_wsgi_entrypoint_rejects_anonymous_public_mode(monkeypatch):
    import runpy

    monkeypatch.setenv("DATAFORGE_ENV", "production")
    monkeypatch.setenv("DATAFORGE_ACCESS_MODE", "public")
    monkeypatch.setenv("DATAFORGE_TRUSTED_PROXY_COUNT", "1")
    monkeypatch.setenv("DATAFORGE_USE_PROXY_FIX", "1")

    with pytest.raises(RuntimeError, match="basic or accounts"):
        runpy.run_path(str(Path(__file__).resolve().parents[2] / "wsgi.py"))
