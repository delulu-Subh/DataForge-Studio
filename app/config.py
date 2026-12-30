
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

    INSTANCE_DIR = Path(
        os.environ.get("DATAFORGE_INSTANCE_DIR", str(BASE_DIR / "instance"))
    ).expanduser()

    PERSISTENT_STORAGE_ROOT = os.environ.get("DATAFORGE_PERSISTENT_STORAGE_ROOT")
    REQUIRE_PERSISTENT_STORAGE = _env_bool("DATAFORGE_REQUIRE_PERSISTENT_STORAGE", False)
    VOLATILE_STORAGE_WARNING = _env_bool("DATAFORGE_VOLATILE_STORAGE_WARNING", False)

    ENVIRONMENT = os.environ.get(
        "DATAFORGE_ENV", "development"
    ).strip().lower()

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

    # Compatibility storage locations.
    MODEL_REGISTRY_FOLDER = str(INSTANCE_DIR / "model_registry")
    BATCH_INFERENCE_FOLDER = str(INSTANCE_DIR / "batch_inference")
    ADVANCED_WORKSPACE_FOLDER = str(INSTANCE_DIR / "advanced_workspaces")

    MAX_CONTENT_LENGTH = _env_int(
        "DATAFORGE_MAX_UPLOAD_BYTES", 250 * 1024 * 1024
    )
    MAX_SORTED_EXPORT_SPOOL_BYTES = _env_int(
        "DATAFORGE_MAX_SORTED_EXPORT_SPOOL_BYTES", 512 * 1024 * 1024
    )
    MAX_ROWS = _env_int("DATAFORGE_MAX_ROWS", 250_000)
    MAX_COLUMNS = _env_int("DATAFORGE_MAX_COLUMNS", 500)
    MAX_TOTAL_CELLS = _env_int("DATAFORGE_MAX_TOTAL_CELLS", 5_000_000)
    MAX_FIELD_CHARS = _env_int("DATAFORGE_MAX_FIELD_CHARS", 1_048_576)
    MAX_RECORD_BYTES = _env_int("DATAFORGE_MAX_RECORD_BYTES", 8_388_608)
    MAX_ARCHIVE_ENTRIES = _env_int("DATAFORGE_MAX_ARCHIVE_ENTRIES", 10_000)
    MAX_EXPANDED_BYTES = _env_int("DATAFORGE_MAX_EXPANDED_BYTES", 268_435_456)
    MAX_COMPRESSION_RATIO = _env_int("DATAFORGE_MAX_COMPRESSION_RATIO", 1_000)
    PUBLIC_GUEST_CREATIONS_PER_HOUR = _env_int("DATAFORGE_PUBLIC_GUEST_CREATIONS_PER_HOUR", 30)
    PUBLIC_API_REQUESTS_PER_MINUTE = _env_int("DATAFORGE_PUBLIC_API_REQUESTS_PER_MINUTE", 240)
    MAX_DATASETS_PER_GUEST = _env_int("DATAFORGE_MAX_DATASETS_PER_GUEST", 10)
    MAX_STORAGE_BYTES_PER_GUEST = _env_int("DATAFORGE_MAX_STORAGE_BYTES_PER_GUEST", 100 * 1024 * 1024)
    MAX_TOTAL_STORAGE_BYTES = _env_int("DATAFORGE_MAX_TOTAL_STORAGE_BYTES", 10 * 1024 * 1024 * 1024)
    MAX_ANALYSIS_RUNS_PER_GUEST = _env_int("DATAFORGE_MAX_ANALYSIS_RUNS_PER_GUEST", 30)
    MAX_TOTAL_ANALYSIS_RUNS = _env_int("DATAFORGE_MAX_TOTAL_ANALYSIS_RUNS", 10_000)
    GUEST_RETENTION_DAYS = _env_int("DATAFORGE_GUEST_RETENTION_DAYS", 30)
    MAINTENANCE_WORKER_ENABLED = _env_bool("DATAFORGE_MAINTENANCE_WORKER_ENABLED", False)
    MAINTENANCE_INITIAL_DELAY_SECONDS = _env_int(
        "DATAFORGE_MAINTENANCE_INITIAL_DELAY_SECONDS", 300
    )
    MAINTENANCE_INTERVAL_SECONDS = _env_int(
        "DATAFORGE_MAINTENANCE_INTERVAL_SECONDS", 86_400
    )
    MAINTENANCE_BATCH_LIMIT = _env_int("DATAFORGE_MAINTENANCE_BATCH_LIMIT", 100)
    PREVIEW_ROWS = 50
    MAX_CHART_POINTS = 1500

    JOB_WORKERS = _env_int("DATAFORGE_JOB_WORKERS", 2)
    MAX_ACTIVE_JOBS = _env_int("DATAFORGE_MAX_ACTIVE_JOBS", 4)
    JOB_TIMEOUT_SECONDS = _env_int("DATAFORGE_JOB_TIMEOUT_SECONDS", 900)

    HOST = os.environ.get("DATAFORGE_HOST", "127.0.0.1")
    PORT = _env_int("DATAFORGE_PORT", 5000)
    DEBUG = _env_bool("DATAFORGE_DEBUG", False)

    # Supported access modes:
    # local  - loopback clients only
    # basic  - HTTPS Basic Authentication
    # public - anonymous access; application security controls remain enabled
    ACCESS_MODE = os.environ.get(
        "DATAFORGE_ACCESS_MODE", "local"
    ).strip().lower()

    ACCESS_USERNAME = os.environ.get(
        "DATAFORGE_ACCESS_USERNAME", "dataforge"
    )
    ACCESS_PASSWORD = os.environ.get("DATAFORGE_ACCESS_PASSWORD")

    # Permit only GET /ready to bypass Basic auth when explicitly enabled.
    HEALTHCHECK_AUTH_EXEMPT = _env_bool(
        "DATAFORGE_HEALTHCHECK_AUTH_EXEMPT", False
    )

    TRUSTED_PROXY_COUNT = _env_int(
        "DATAFORGE_TRUSTED_PROXY_COUNT", 0
    )
    USE_PROXY_FIX = _env_bool("DATAFORGE_USE_PROXY_FIX", True)
    PROXY_TRUSTED_BY_WAITRESS = _env_bool(
        "DATAFORGE_PROXY_TRUSTED_BY_WAITRESS", False
    )

    CSRF_ENABLED = _env_bool("DATAFORGE_CSRF_ENABLED", True)

    SESSION_COOKIE_SECURE = _env_bool(
        "DATAFORGE_COOKIE_SECURE", False
    )
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_PERMANENT = True
    PERMANENT_SESSION_LIFETIME = 8 * 60 * 60
    REMEMBER_COOKIE_HTTPONLY = True

    ALLOWED_EXTENSIONS = {
        "csv", "tsv", "txt", "json", "jsonl", "ndjson",
        "xlsx", "xlsm", "xls", "parquet", "feather", "arrow",
    }
