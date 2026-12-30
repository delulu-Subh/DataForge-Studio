from pathlib import Path


def test_render_free_profile_omits_persistent_and_paid_services():
    project_root = Path(__file__).resolve().parents[2]
    blueprint = (project_root / "render.yaml").read_text(encoding="utf-8")

    assert "    plan: free" in blueprint
    assert "disk:" not in blueprint
    assert "DATAFORGE_PERSISTENT_STORAGE_ROOT" not in blueprint
    assert "DATAFORGE_REQUIRE_PERSISTENT_STORAGE" not in blueprint
    assert "DATAFORGE_VOLATILE_STORAGE_WARNING" in blueprint
    assert '        value: "1"' in blueprint
    assert "type: postgres" not in blueprint
    assert "type: keyvalue" not in blueprint
    assert "DATAFORGE_MAINTENANCE_WORKER_ENABLED" in blueprint
    assert '        value: "0"' in blueprint


def test_application_is_created(isolated_app_factory):
    app = isolated_app_factory()

    assert app is not None
    assert app.name == "app"


def test_application_uses_config(isolated_app_factory):
    app = isolated_app_factory()

    assert app.config["APP_NAME"] == "DataForge Studio"
    assert app.config["MAX_CONTENT_LENGTH"] == 250 * 1024 * 1024
    assert app.config["MAINTENANCE_WORKER_ENABLED"] is False
    assert "dataforge_guest_retention_worker" not in app.extensions


def test_volatile_storage_warning_is_rendered_only_when_enabled(isolated_app_factory):
    enabled = isolated_app_factory({"VOLATILE_STORAGE_WARNING": True})
    enabled_response = enabled.test_client().get("/")
    assert enabled_response.status_code == 200
    assert b"Temporary demo hosting" in enabled_response.data
    assert b"Do not upload confidential or irreplaceable data." in enabled_response.data

    disabled = isolated_app_factory({"VOLATILE_STORAGE_WARNING": False})
    disabled_response = disabled.test_client().get("/")
    assert disabled_response.status_code == 200
    assert b"Temporary demo hosting" not in disabled_response.data


def test_health_endpoint_returns_success(isolated_app_factory):
    client = isolated_app_factory().test_client()

    response = client.get("/health")

    assert response.status_code == 200
    assert response.get_json() == {
        "status": "ok",
        "application": "DataForge Studio",
    }


def test_upload_and_export_directories_are_created(isolated_app_factory, tmp_path):
    app = isolated_app_factory({
        "UPLOAD_FOLDER": tmp_path / "custom-uploads",
        "EXPORT_FOLDER": tmp_path / "custom-exports",
        "DATASET_FOLDER": tmp_path / "custom-datasets",
    })

    assert Path(app.config["UPLOAD_FOLDER"]).is_dir()
    assert Path(app.config["EXPORT_FOLDER"]).is_dir()
    assert Path(app.config["DATASET_FOLDER"]).is_dir()
    assert Path(app.config["MODEL_REGISTRY_FOLDER"]).is_dir()
    assert Path(app.config["BATCH_INFERENCE_FOLDER"]).is_dir()


def test_custom_configuration_is_applied(isolated_app_factory):
    app = isolated_app_factory({"TESTING": True, "APP_NAME": "DataForge Test"})

    assert app.config["TESTING"] is True
    assert app.config["APP_NAME"] == "DataForge Test"


def test_every_persistent_app_path_is_isolated(isolated_app_factory, tmp_path):
    app = isolated_app_factory()
    storage_keys = (
        "DATABASE_PATH",
        "UPLOAD_FOLDER",
        "DATASET_FOLDER",
        "PROFILE_FOLDER",
        "RUN_FOLDER",
        "REPORT_FOLDER",
        "EXPORT_FOLDER",
        "CHART_FOLDER",
        "TEMP_FOLDER",
        "LOG_FOLDER",
        "MODEL_REGISTRY_FOLDER",
        "BATCH_INFERENCE_FOLDER",
        "ADVANCED_WORKSPACE_FOLDER",
    )
    test_root = tmp_path.resolve()

    for key in storage_keys:
        path = Path(app.config[key]).resolve()
        assert path.is_relative_to(test_root), (key, path, test_root)



def test_instance_directory_environment_override_is_respected(monkeypatch, tmp_path):
    import importlib
    import app.config as config_module

    instance_dir = tmp_path / "persistent-dataforge"
    monkeypatch.setenv("DATAFORGE_INSTANCE_DIR", str(instance_dir))
    monkeypatch.delenv("DATAFORGE_DATABASE", raising=False)
    reloaded = importlib.reload(config_module)
    try:
        assert reloaded.Config.INSTANCE_DIR == instance_dir
        assert Path(reloaded.Config.DATABASE_PATH) == instance_dir / "database" / "dataforge.sqlite3"
        assert Path(reloaded.Config.UPLOAD_FOLDER) == instance_dir / "uploads"
        assert Path(reloaded.Config.REPORT_FOLDER) == instance_dir / "reports"
        assert Path(reloaded.Config.LOG_FOLDER) == instance_dir / "logs"
    finally:
        monkeypatch.undo()
        importlib.reload(config_module)



def test_required_persistent_storage_refuses_an_unmounted_directory(isolated_app_factory, tmp_path):
    import pytest

    storage_root = tmp_path / "persistent-volume"
    storage_root.mkdir()
    instance = storage_root / "instance"
    with pytest.raises(RuntimeError, match="persistent storage mount is not attached"):
        isolated_app_factory({
            "PERSISTENT_STORAGE_ROOT": str(storage_root),
            "INSTANCE_DIR": str(instance),
            "REQUIRE_PERSISTENT_STORAGE": True,
        })


def test_required_persistent_storage_rejects_instance_outside_volume(isolated_app_factory, tmp_path):
    import pytest

    storage_root = tmp_path / "persistent-volume"
    storage_root.mkdir()
    with pytest.raises(RuntimeError, match="located underneath"):
        isolated_app_factory({
            "PERSISTENT_STORAGE_ROOT": str(storage_root),
            "INSTANCE_DIR": str(tmp_path / "ephemeral-instance"),
            "REQUIRE_PERSISTENT_STORAGE": True,
        })



def _mounted_volume_app_config(storage_root, **overrides):
    instance = storage_root / "instance"
    configuration = {
        "PERSISTENT_STORAGE_ROOT": str(storage_root),
        "INSTANCE_DIR": str(instance),
        "DATABASE_PATH": str(instance / "database" / "dataforge.sqlite3"),
        "REQUIRE_PERSISTENT_STORAGE": True,
        "UPLOAD_FOLDER": str(instance / "uploads"),
        "DATASET_FOLDER": str(instance / "datasets"),
        "PROFILE_FOLDER": str(instance / "profiles"),
        "RUN_FOLDER": str(instance / "analysis_runs"),
        "REPORT_FOLDER": str(instance / "reports"),
        "EXPORT_FOLDER": str(instance / "exports"),
        "CHART_FOLDER": str(instance / "charts"),
        "TEMP_FOLDER": str(instance / "temporary"),
        "LOG_FOLDER": str(instance / "logs"),
        "MODEL_REGISTRY_FOLDER": str(instance / "model_registry"),
        "BATCH_INFERENCE_FOLDER": str(instance / "batch_inference"),
        "ADVANCED_WORKSPACE_FOLDER": str(instance / "advanced_workspaces"),
    }
    configuration.update(overrides)
    return configuration


def test_required_persistent_storage_rejects_database_outside_volume(
    isolated_app_factory, tmp_path, monkeypatch
):
    import pytest
    import os

    storage_root = tmp_path / "mounted-volume"
    storage_root.mkdir()
    monkeypatch.setattr(os.path, "ismount", lambda _path: True)

    with pytest.raises(RuntimeError, match="DATABASE_PATH must be located underneath"):
        isolated_app_factory(_mounted_volume_app_config(
            storage_root,
            DATABASE_PATH=str(tmp_path / "ephemeral" / "database.sqlite3"),
        ))


def test_required_persistent_storage_rejects_folder_outside_volume(
    isolated_app_factory, tmp_path, monkeypatch
):
    import pytest
    import os

    storage_root = tmp_path / "mounted-volume"
    storage_root.mkdir()
    monkeypatch.setattr(os.path, "ismount", lambda _path: True)

    with pytest.raises(RuntimeError, match="UPLOAD_FOLDER must be located underneath"):
        isolated_app_factory(_mounted_volume_app_config(
            storage_root,
            UPLOAD_FOLDER=str(tmp_path / "ephemeral-uploads"),
        ))



def test_maintenance_worker_is_rejected_outside_production(isolated_app_factory):
    import pytest

    with pytest.raises(RuntimeError, match="only be enabled in production"):
        isolated_app_factory({"MAINTENANCE_WORKER_ENABLED": True})


def test_maintenance_worker_requires_public_persistent_production_config(
    isolated_app_factory,
):
    import pytest

    with pytest.raises(RuntimeError, match="requires persistent storage"):
        isolated_app_factory({
            "ENVIRONMENT": "production",
            "SECRET_KEY": "a" * 48,
            "SESSION_COOKIE_SECURE": True,
            "DEBUG": False,
            "ACCESS_MODE": "public",
            "TRUSTED_PROXY_COUNT": 1,
            "USE_PROXY_FIX": True,
            "PROXY_TRUSTED_BY_WAITRESS": False,
            "CSRF_ENABLED": True,
            "MAINTENANCE_WORKER_ENABLED": True,
            "REQUIRE_PERSISTENT_STORAGE": False,
        })
