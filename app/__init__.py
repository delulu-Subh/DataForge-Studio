
"""Flask application factory for DataForge Studio."""
from __future__ import annotations

import secrets
import sqlite3
import tempfile
from contextlib import closing
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

from .config import Config
from .database import init_db, mark_interrupted_jobs, ensure_basic_user, connect
from .jobs import JobManager
from .observability import configure_observability
from .security import init_security
from .web import register_blueprints


_STORAGE_FOLDER_KEYS = (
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


def _apply_configuration(app: Flask, config: Any) -> None:
    """Accept a mapping, class, or object as the app-factory configuration."""
    if config is None:
        return
    if isinstance(config, Mapping):
        app.config.update(config)
        return
    try:
        app.config.from_object(config)
    except (TypeError, AttributeError) as exc:
        raise TypeError(
            "test_config must be a mapping, configuration class, or configuration object."
        ) from exc


def _validate_runtime_configuration(app: Flask) -> None:
    # Preserve defaults when tests or embedding applications provide partial
    # configuration mappings rather than importing the Config class.
    app.config.setdefault("MAX_COLUMNS", 500)
    app.config.setdefault("MAX_TOTAL_CELLS", 5_000_000)
    app.config.setdefault("MAX_FIELD_CHARS", 1_048_576)
    app.config.setdefault("MAX_RECORD_BYTES", 8_388_608)
    app.config.setdefault("MAX_ARCHIVE_ENTRIES", 10_000)
    app.config.setdefault("MAX_EXPANDED_BYTES", 268_435_456)
    app.config.setdefault("MAX_COMPRESSION_RATIO", 1_000)
    app.config.setdefault("PUBLIC_GUEST_CREATIONS_PER_HOUR", 30)
    app.config.setdefault("PUBLIC_API_REQUESTS_PER_MINUTE", 240)
    app.config.setdefault("MAX_DATASETS_PER_GUEST", 10)
    app.config.setdefault("MAX_STORAGE_BYTES_PER_GUEST", 100 * 1024 * 1024)
    app.config.setdefault("MAX_TOTAL_STORAGE_BYTES", 10 * 1024 * 1024 * 1024)
    app.config.setdefault("MAX_ANALYSIS_RUNS_PER_GUEST", 30)
    app.config.setdefault("MAX_TOTAL_ANALYSIS_RUNS", 10_000)
    app.config.setdefault("GUEST_RETENTION_DAYS", 30)
    app.config.setdefault("MAINTENANCE_WORKER_ENABLED", False)
    app.config.setdefault("MAINTENANCE_INITIAL_DELAY_SECONDS", 300)
    app.config.setdefault("MAINTENANCE_INTERVAL_SECONDS", 86_400)
    app.config.setdefault("MAINTENANCE_BATCH_LIMIT", 100)
    environment = str(app.config.get("ENVIRONMENT", "development")).strip().lower()
    app.config["ENVIRONMENT"] = environment

    access_mode = str(
        app.config.get("ACCESS_MODE", "local")
    ).strip().lower()
    app.config["ACCESS_MODE"] = access_mode

    if access_mode not in {"local", "basic", "accounts", "public"}:
        raise RuntimeError(
            "DATAFORGE_ACCESS_MODE must be 'local', 'basic', 'accounts', or 'public'."
        )

    if access_mode == "basic":
        username = app.config.get("ACCESS_USERNAME")
        password = app.config.get("ACCESS_PASSWORD")

        if not isinstance(username, str) or not username.strip():
            raise RuntimeError(
                "DATAFORGE_ACCESS_USERNAME must be configured for Basic authentication."
            )

        if not isinstance(password, str) or not password:
            raise RuntimeError(
                "DATAFORGE_ACCESS_PASSWORD must be configured for Basic authentication."
            )

        if len(password) < 24:
            raise RuntimeError(
                "DATAFORGE_ACCESS_PASSWORD must contain at least 24 characters."
            )

    if environment in {"production", "prod"}:
        secret = app.config.get("SECRET_KEY")

        if (
            not isinstance(secret, str)
            or len(secret) < 32
            or secret.strip().lower() in {
                "change-me",
                "changeme",
                "secret",
                "replace-this-for-your-local-installation",
            }
        ):
            raise RuntimeError(
                "Production requires a strong DATAFORGE_SECRET_KEY "
                "with at least 32 characters."
            )

        if not app.config.get("SESSION_COOKIE_SECURE", False):
            raise RuntimeError(
                "Production requires SESSION_COOKIE_SECURE=True "
                "(set DATAFORGE_COOKIE_SECURE=1)."
            )

        if app.config.get("DEBUG", False):
            raise RuntimeError("DEBUG must be disabled in production.")

        if access_mode not in {"basic", "accounts", "public"}:
            raise RuntimeError(
                "Production requires DATAFORGE_ACCESS_MODE=basic, accounts, or public."
            )

        if int(app.config.get("TRUSTED_PROXY_COUNT", 0)) < 1:
            raise RuntimeError(
                "Production requires DATAFORGE_TRUSTED_PROXY_COUNT >= 1."
            )

        use_proxy_fix = bool(app.config.get("USE_PROXY_FIX", True))
        waitress_owns_proxy_trust = bool(
            app.config.get("PROXY_TRUSTED_BY_WAITRESS", False)
        )
        if use_proxy_fix == waitress_owns_proxy_trust:
            raise RuntimeError(
                "Production requires exactly one trusted-proxy handler: "
                "Werkzeug ProxyFix or Waitress trusted-proxy handling."
            )

        if not app.config.get("CSRF_ENABLED", True):
            raise RuntimeError(
                "Production requires DATAFORGE_CSRF_ENABLED=1."
            )

    if int(app.config.get("MAX_CONTENT_LENGTH", 0)) <= 0:
        raise RuntimeError("MAX_CONTENT_LENGTH must be a positive integer.")

    if int(app.config.get("MAX_ROWS", 0)) <= 0:
        raise RuntimeError("MAX_ROWS must be a positive integer.")

    if int(app.config.get("MAX_COLUMNS", 0)) <= 0:
        raise RuntimeError("MAX_COLUMNS must be a positive integer.")

    if int(app.config.get("MAX_TOTAL_CELLS", 0)) <= 0:
        raise RuntimeError("MAX_TOTAL_CELLS must be a positive integer.")

    for limit_name in (
        "PUBLIC_GUEST_CREATIONS_PER_HOUR",
        "PUBLIC_API_REQUESTS_PER_MINUTE",
        "MAX_DATASETS_PER_GUEST",
        "MAX_STORAGE_BYTES_PER_GUEST",
        "MAX_TOTAL_STORAGE_BYTES",
        "MAX_FIELD_CHARS",
        "MAX_RECORD_BYTES",
        "MAX_ARCHIVE_ENTRIES",
        "MAX_EXPANDED_BYTES",
        "MAX_COMPRESSION_RATIO",
        "MAX_ANALYSIS_RUNS_PER_GUEST",
        "MAX_TOTAL_ANALYSIS_RUNS",
        "GUEST_RETENTION_DAYS",
        "MAINTENANCE_INITIAL_DELAY_SECONDS",
        "MAINTENANCE_INTERVAL_SECONDS",
        "MAINTENANCE_BATCH_LIMIT",
    ):
        if int(app.config.get(limit_name, 0)) <= 0:
            raise RuntimeError(f"{limit_name} must be a positive integer.")

    if int(app.config.get("JOB_WORKERS", 0)) <= 0:
        raise RuntimeError("JOB_WORKERS must be a positive integer.")

    if int(app.config.get("MAX_ACTIVE_JOBS", 0)) <= 0:
        raise RuntimeError("MAX_ACTIVE_JOBS must be a positive integer.")

    if int(app.config.get("JOB_TIMEOUT_SECONDS", 900)) <= 0:
        raise RuntimeError("JOB_TIMEOUT_SECONDS must be a positive integer.")

    if app.config.get("REQUIRE_PERSISTENT_STORAGE") and not app.config.get("PERSISTENT_STORAGE_ROOT"):
        raise RuntimeError(
            "DATAFORGE_PERSISTENT_STORAGE_ROOT is required when "
            "DATAFORGE_REQUIRE_PERSISTENT_STORAGE=1."
        )

    if app.config.get("MAINTENANCE_WORKER_ENABLED"):
        if environment not in {"production", "prod"}:
            raise RuntimeError(
                "The in-process maintenance worker can only be enabled in production."
            )
        if access_mode != "public":
            raise RuntimeError(
                "The guest-retention maintenance worker requires ACCESS_MODE=public."
            )
        if not app.config.get("REQUIRE_PERSISTENT_STORAGE"):
            raise RuntimeError(
                "The in-process maintenance worker requires persistent storage."
            )
        if app.config.get("DEBUG", False):
            raise RuntimeError(
                "The in-process maintenance worker cannot run with DEBUG enabled."
            )


def _prepare_storage(app: Flask) -> None:
    base_dir = Path(
        app.config.get("BASE_DIR", Path.cwd())
    ).expanduser().resolve()
    persistent_root: Path | None = None

    if app.config.get("REQUIRE_PERSISTENT_STORAGE"):
        import os

        persistent_root = Path(app.config["PERSISTENT_STORAGE_ROOT"]).expanduser()
        if not persistent_root.is_absolute():
            persistent_root = base_dir / persistent_root
        persistent_root = persistent_root.resolve()
        instance_candidate = Path(app.config["INSTANCE_DIR"]).expanduser()
        if not instance_candidate.is_absolute():
            instance_candidate = base_dir / instance_candidate
        instance_candidate = instance_candidate.resolve()
        if not instance_candidate.is_relative_to(persistent_root):
            raise RuntimeError(
                "DATAFORGE_INSTANCE_DIR must be located underneath "
                "DATAFORGE_PERSISTENT_STORAGE_ROOT."
            )
        # Render sets RENDER=true in its runtime. Do not start a production
        # instance on an ordinary ephemeral directory when the disk is required.
        if not os.path.ismount(str(persistent_root)):
            raise RuntimeError(
                "The required persistent storage mount is not attached. "
                "Refusing to start with ephemeral application data storage."
            )
        app.config["PERSISTENT_STORAGE_ROOT"] = str(persistent_root)

    for key in _STORAGE_FOLDER_KEYS:
        configured = app.config.get(key)
        path = (
            Path(configured).expanduser()
            if configured
            else Path("instance") / key.lower().replace("_folder", "")
        )

        if not path.is_absolute():
            path = base_dir / path

        resolved_path = path.resolve()
        if persistent_root and not resolved_path.is_relative_to(persistent_root):
            raise RuntimeError(
                f"{key} must be located underneath "
                "DATAFORGE_PERSISTENT_STORAGE_ROOT when persistent storage is required."
            )
        resolved_path.mkdir(parents=True, exist_ok=True)
        app.config[key] = str(resolved_path)

    database_path = Path(app.config["DATABASE_PATH"]).expanduser()
    if not database_path.is_absolute():
        database_path = base_dir / database_path

    resolved_database_path = database_path.resolve()
    if persistent_root and not resolved_database_path.is_relative_to(persistent_root):
        raise RuntimeError(
            "DATABASE_PATH must be located underneath "
            "DATAFORGE_PERSISTENT_STORAGE_ROOT when persistent storage is required."
        )
    resolved_database_path.parent.mkdir(parents=True, exist_ok=True)
    app.config["DATABASE_PATH"] = str(resolved_database_path)


def _configure_trusted_proxy(app: Flask) -> None:
    """Trust forwarded headers only when the operator explicitly configures hops."""
    count = int(app.config.get("TRUSTED_PROXY_COUNT", 0))

    if count < 0:
        raise RuntimeError(
            "DATAFORGE_TRUSTED_PROXY_COUNT cannot be negative."
        )

    if not count or not app.config.get("USE_PROXY_FIX", True):
        return

    from werkzeug.middleware.proxy_fix import ProxyFix

    app.wsgi_app = ProxyFix(
        app.wsgi_app,
        x_for=count,
        x_proto=count,
        x_host=0,
        x_port=0,
        x_prefix=0,
    )


def create_app(test_config: Any = None) -> Flask:
    """Create and configure the DataForge Flask application.

    ``test_config`` may be a dictionary, a Config subclass, or an instance.
    This supports isolated test storage and explicit test security settings.
    """
    app = Flask(
        __name__,
        instance_relative_config=True,
        template_folder="web/templates",
        static_folder="web/static",
    )

    app.config.from_object(Config)
    _apply_configuration(app, test_config)

    # A random, process-local key is acceptable for local development only.
    # Production is validated before any fallback can be generated.
    environment = str(
        app.config.get("ENVIRONMENT", "development")
    ).strip().lower()

    if environment not in {"production", "prod"} and not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = secrets.token_urlsafe(48)

    _validate_runtime_configuration(app)
    _prepare_storage(app)
    _configure_trusted_proxy(app)

    init_db(app.config["DATABASE_PATH"])
    from .maintenance import process_pending_file_cleanup
    cleanup_result = process_pending_file_cleanup(
        app.config["DATABASE_PATH"],
        {
            "uploads": app.config["UPLOAD_FOLDER"],
            "reports": app.config["REPORT_FOLDER"],
            "runs": app.config["RUN_FOLDER"],
        },
        logger=app.logger,
    )
    if cleanup_result["failed"]:
        app.logger.warning(
            "Filesystem cleanup has %s failed item(s) pending retry.",
            cleanup_result["failed"],
        )
    access_mode = str(app.config.get("ACCESS_MODE", "local")).strip().lower()
    if access_mode == "basic":
        ensure_basic_user(
            app.config["DATABASE_PATH"],
            app.config.get("ACCESS_USERNAME", "dataforge"),
        )
    elif access_mode == "accounts":
        with connect(app.config["DATABASE_PATH"]) as connection:
            admin_count = connection.execute(
                "SELECT COUNT(*) FROM users WHERE role='admin' AND is_active=1"
            ).fetchone()[0]
        if admin_count < 1:
            raise RuntimeError(
                "DATAFORGE_ACCESS_MODE=accounts requires at least one active admin. "
                "Provision one with ops/create_dataforge_user.py --role admin."
            )

    mark_interrupted_jobs(app.config["DATABASE_PATH"])
    job_manager = JobManager(app)
    app.extensions["dataforge_jobs"] = job_manager
    recovered_jobs = job_manager.recover_queued_jobs()
    if recovered_jobs:
        app.logger.info("Redispatched %s durable queued analysis job(s) after startup.", recovered_jobs)

    app.add_template_filter(
        lambda value: f"{int(value):,}" if value is not None else "—",
        "number_format",
    )

    def display_value(value: Any) -> str:
        """Format report values for humans without changing stored results."""
        import math
        from numbers import Integral, Real

        if value is None:
            return "—"

        if isinstance(value, bool):
            return "Yes" if value else "No"

        if isinstance(value, Integral):
            return f"{int(value):,}"

        if isinstance(value, Real):
            number = float(value)

            if not math.isfinite(number):
                return "—"

            if abs(number - round(number)) < 1e-10:
                return f"{int(round(number)):,}"

            if 0 < abs(number) < 0.001:
                return format(number, ".3g")

            return f"{number:,.3f}".rstrip("0").rstrip(".")

        if isinstance(value, (list, tuple)):
            return "[" + ", ".join(
                display_value(item) for item in value
            ) + "]"

        if isinstance(value, dict):
            return "; ".join(
                f"{key}: {display_value(item)}"
                for key, item in value.items()
            )

        return str(value)

    app.add_template_filter(display_value, "display_value")

    # Configure minimal request telemetry before access control so rejected
    # requests are also logged without recording sensitive request data.
    configure_observability(app)

    init_security(app)
    register_blueprints(app)

    @app.get("/health")
    def health():
        return jsonify(
            {
                "status": "ok",
                "application": app.config.get(
                    "APP_NAME", "DataForge Studio"
                ),
            }
        )

    @app.get("/ready")
    def ready():
        """Probe writable storage without revealing local filesystem paths."""
        paths = [
            Path(app.config[key])
            for key in _STORAGE_FOLDER_KEYS
        ]
        if app.config.get("REQUIRE_PERSISTENT_STORAGE"):
            import os
            persistent_root = Path(app.config["PERSISTENT_STORAGE_ROOT"])
            if not persistent_root.is_dir() or (
                os.environ.get("RENDER") and not os.path.ismount(str(persistent_root))
            ):
                app.logger.warning("Readiness persistent-storage mount probe failed.")
                return jsonify({
                    "status": "not_ready",
                    "checks": {
                        "storage": "failed",
                        "persistent_storage": "failed",
                        "database": "not_checked",
                    },
                }), 503

        paths.append(Path(app.config["DATABASE_PATH"]).parent)

        try:
            for directory in paths:
                with tempfile.NamedTemporaryFile(
                    prefix=".dataforge-ready-",
                    dir=directory,
                    delete=True,
                ):
                    pass

        except OSError:
            app.logger.warning("Readiness storage probe failed.")
            return jsonify(
                {
                    "status": "not_ready",
                    "checks": {
                        "storage": "failed",
                        "database": "not_checked",
                    },
                }
            ), 503

        try:
            with closing(
                sqlite3.connect(
                    app.config["DATABASE_PATH"],
                    timeout=2,
                )
            ) as connection:
                with connection:
                    quick_check = connection.execute(
                        "PRAGMA quick_check(1)"
                    ).fetchone()

                    if not quick_check or quick_check[0] != "ok":
                        raise sqlite3.DatabaseError(
                            "SQLite quick_check did not return 'ok'."
                        )

                    probe_table = f"_dataforge_ready_{uuid.uuid4().hex}"

                    connection.execute(
                        f'CREATE TABLE "{probe_table}" (value INTEGER NOT NULL)'
                    )
                    connection.execute(
                        f'INSERT INTO "{probe_table}" (value) VALUES (1)'
                    )
                    connection.execute(
                        f'DROP TABLE "{probe_table}"'
                    )

        except (OSError, sqlite3.Error):
            app.logger.warning("Readiness database probe failed.")
            return jsonify(
                {
                    "status": "not_ready",
                    "checks": {
                        "storage": "ok",
                        "database": "failed",
                    },
                }
            ), 503

        return jsonify(
            {
                "status": "ready",
                "checks": {
                    "storage": "ok",
                    **({"persistent_storage": "ok"} if app.config.get("REQUIRE_PERSISTENT_STORAGE") else {}),
                    "database": "ok",
                },
            }
        )

    @app.errorhandler(413)
    def too_large(_error):
        return (
            jsonify(
                {
                    "error": "upload_too_large",
                    "message": (
                        "The uploaded file exceeds the configured size limit."
                    ),
                }
            ),
            413,
        )

    @app.errorhandler(404)
    def not_found(_error):
        if request.path.startswith("/api/"):
            return jsonify(
                {
                    "error": "not_found",
                    "message": "The requested resource was not found.",
                }
            ), 404

        return render_template("errors/404.html"), 404

    @app.errorhandler(HTTPException)
    def http_error(error):
        if request.path.startswith("/api/"):
            return jsonify(
                {
                    "error": error.name.lower().replace(" ", "_"),
                    "message": error.description,
                }
            ), error.code

        return error

    @app.errorhandler(Exception)
    def unexpected_error(error):
        app.logger.exception("Unhandled application error")

        if request.path.startswith("/api/"):
            return jsonify(
                {
                    "error": "internal_error",
                    "message": (
                        "An unexpected error occurred. Check the application log."
                    ),
                }
            ), 500

        return render_template("errors/500.html"), 500

    if app.config.get("MAINTENANCE_WORKER_ENABLED") and not app.testing:
        from .maintenance import start_guest_retention_worker
        start_guest_retention_worker(app)

    return app
