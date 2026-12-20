
"""Fail-closed WSGI application entry point for a production server."""
from __future__ import annotations

import os


environment = os.environ.get(
    "DATAFORGE_ENV", ""
).strip().lower()

if environment not in {"production", "prod"}:
    raise RuntimeError(
        "wsgi.py requires DATAFORGE_ENV=production."
    )


access_mode = os.environ.get(
    "DATAFORGE_ACCESS_MODE", "local"
).strip().lower()

if access_mode not in {"basic", "accounts"}:
    raise RuntimeError(
        "Production WSGI mode requires "
        "DATAFORGE_ACCESS_MODE=basic or accounts. "
        "Anonymous public mode is not supported."
    )


try:
    trusted_proxy_count = int(
        os.environ.get("DATAFORGE_TRUSTED_PROXY_COUNT", "0")
    )
except ValueError as exc:
    raise RuntimeError(
        "DATAFORGE_TRUSTED_PROXY_COUNT must be an integer."
    ) from exc

if trusted_proxy_count < 1:
    raise RuntimeError(
        "Production WSGI mode requires at least one trusted HTTPS proxy."
    )


use_proxy_fix = (
    os.environ.get(
        "DATAFORGE_USE_PROXY_FIX", "1"
    ).strip().lower()
    in {"1", "true", "yes", "on"}
)

if not use_proxy_fix:
    raise RuntimeError(
        "Production WSGI mode requires DATAFORGE_USE_PROXY_FIX=1."
    )


from app import create_app  # noqa: E402


app = create_app()
