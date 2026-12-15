"""Runtime configuration for DataForge Studio."""
from __future__ import annotations

import os
from pathlib import Path


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None or not value.strip():
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer.") from exc


class Config:
    """Base configuration. Production secrets must be supplied by the operator."""

    APP_NAME = "DataForge Studio"
    BASE_DIR = Path(__file__).resolve().parent.parent
    # Keep all mutable uploads, SQLite state, generated reports and logs under
    # one configurable root so hosted deployments can mount persistent storage.
    INSTANCE_DIR = Path(
        os.environ.get("DATAFORGE_INSTANCE_DIR", str(BASE_DIR / "instance"))
    ).expanduser()
    ENVIRONMENT = os.environ.get("DATAFORGE_ENV", "development").strip().lower()

    # A missing secret is replaced only for local development/testing. Production
    # validation in create_app() rejects missing, short, or placeholder secrets.
    SECRET_KEY = os.environ.get("DATAFORGE_SECRET_KEY")
    DATABASE_PATH = os.environ.get(
        "DATAFORGE_DATABASE",
        str(INSTANCE_DIR / "database" / "dataforge.sqlite3"),
    )

    UPLOAD_FOLDER = str(INSTANCE_DIR / "uploads")
    DATASET_FOLDER = str(INSTANCE_DIR / "datasets")
    PROFILE_FOLDER = str(INSTANCE_DIR / "profiles")
    RUN_FOLDER = str(INSTANCE_DIR / "analysis_runs")
    REPORT_FOLDER = str(INSTANCE_DIR / "reports")
    EXPORT_FOLDER = str(INSTANCE_DIR / "exports")
    CHART_FOLDER = str(INSTANCE_DIR / "charts")
    TEMP_FOLDER = str(INSTANCE_DIR / "temporary")
    LOG_FOLDER = str(INSTANCE_DIR / "logs")
    LOG_DIRECTORY = LOG_FOLDER
    LOG_MAX_BYTES = 10 * 1024 * 1024
    LOG_BACKUP_COUNT = 10

    # Compatibility storage locations retained for operational tooling and
    # migration from earlier releases. The reporting-only UI does not expose
    # model-training or deployment workspaces.
    MODEL_REGISTRY_FOLDER = str(INSTANCE_DIR / "model_registry")
    BATCH_INFERENCE_FOLDER = str(INSTANCE_DIR / "batch_inference")
    ADVANCED_WORKSPACE_FOLDER = str(INSTANCE_DIR / "advanced_workspaces")

    MAX_CONTENT_LENGTH = _env_int("DATAFORGE_MAX_UPLOAD_BYTES", 250 * 1024 * 1024)
    MAX_ROWS = _env_int("DATAFORGE_MAX_ROWS", 250_000)
    PREVIEW_ROWS = 50
    MAX_CHART_POINTS = 1500
    JOB_WORKERS = _env_int("DATAFORGE_JOB_WORKERS", 2)
    MAX_ACTIVE_JOBS = _env_int("DATAFORGE_MAX_ACTIVE_JOBS", 4)

    HOST = os.environ.get("DATAFORGE_HOST", "127.0.0.1")
    PORT = _env_int("DATAFORGE_PORT", 5000)
    DEBUG = _env_bool("DATAFORGE_DEBUG", False)

    ACCESS_MODE = os.environ.get("DATAFORGE_ACCESS_MODE", "local").strip().lower()
    ACCESS_USERNAME = os.environ.get("DATAFORGE_ACCESS_USERNAME", "dataforge")
    ACCESS_PASSWORD = os.environ.get("DATAFORGE_ACCESS_PASSWORD")
    TRUSTED_PROXY_COUNT = _env_int("DATAFORGE_TRUSTED_PROXY_COUNT", 0)
    USE_PROXY_FIX = _env_bool("DATAFORGE_USE_PROXY_FIX", True)
    CSRF_ENABLED = _env_bool("DATAFORGE_CSRF_ENABLED", True)

    SESSION_COOKIE_SECURE = _env_bool("DATAFORGE_COOKIE_SECURE", False)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_HTTPONLY = True

    ALLOWED_EXTENSIONS = {
        "csv", "tsv", "txt", "json", "jsonl", "ndjson",
        "xlsx", "xlsm", "xls", "parquet", "feather", "arrow",
    }
