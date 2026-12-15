"""Low-noise operational logging for DataForge Studio.

The request log intentionally excludes query strings, form values, headers,
client IPs and uploaded content. It records only method, route path, status,
duration and a server-generated correlation identifier.
"""
from __future__ import annotations

import logging
import secrets
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from flask import g, request


def configure_observability(app: Any) -> None:
    """Configure a rotating application log and minimal request telemetry."""
    if app.testing:
        return

    log_directory = Path(app.config.get("LOG_DIRECTORY", Path(app.instance_path) / "logs"))
    log_directory.mkdir(parents=True, exist_ok=True)
    log_path = (log_directory / "dataforge.log").resolve()

    already_configured = any(
        isinstance(handler, RotatingFileHandler)
        and Path(getattr(handler, "baseFilename", "")).resolve() == log_path
        for handler in app.logger.handlers
    )
    if not already_configured:
        handler = RotatingFileHandler(
            log_path,
            maxBytes=max(1_048_576, int(app.config.get("LOG_MAX_BYTES", 10 * 1024 * 1024))),
            backupCount=max(1, int(app.config.get("LOG_BACKUP_COUNT", 10))),
            encoding="utf-8",
            delay=True,
        )
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s %(name)s %(message)s",
                datefmt="%Y-%m-%dT%H:%M:%S%z",
            )
        )
        handler.setLevel(logging.INFO)
        app.logger.addHandler(handler)

    app.logger.setLevel(min(app.logger.level or logging.INFO, logging.INFO))

    @app.before_request
    def _begin_request_telemetry() -> None:
        g.dataforge_request_id = secrets.token_hex(8)
        g.dataforge_started_at = time.perf_counter()

    @app.after_request
    def _write_request_telemetry(response: Any) -> Any:
        request_id = getattr(g, "dataforge_request_id", "unavailable")
        started = getattr(g, "dataforge_started_at", None)
        elapsed_ms = (
            max(0.0, (time.perf_counter() - started) * 1000.0)
            if isinstance(started, (int, float))
            else 0.0
        )
        # request.path excludes the query string; no body or header values are logged.
        app.logger.info(
            "request_id=%s method=%s path=%s status=%s duration_ms=%.2f",
            request_id,
            request.method,
            request.path,
            response.status_code,
            elapsed_ms,
        )
        response.headers.setdefault("X-Request-ID", str(request_id))
        return response
