"""Start DataForge Studio with Waitress on a loopback-only WSGI listener.

TLS must terminate at a separately configured reverse proxy on the same host.
Waitress itself is intentionally not exposed directly to the network.
"""
from __future__ import annotations

import os
import sys


def main() -> int:
    environment = os.environ.get("DATAFORGE_ENV", "").strip().lower()
    if environment not in {"production", "prod"}:
        raise SystemExit("Set DATAFORGE_ENV=production before starting Waitress.")

    access_mode = os.environ.get("DATAFORGE_ACCESS_MODE", "local").strip().lower()
    if access_mode not in {"basic", "accounts", "public"}:
        raise SystemExit(
            "Production Waitress mode requires DATAFORGE_ACCESS_MODE=basic, accounts, or public. "
            "Use HTTPS at a reverse proxy; accounts mode also requires a provisioned admin."
        )

    try:
        proxy_count = int(os.environ.get("DATAFORGE_TRUSTED_PROXY_COUNT", "0"))
    except ValueError as exc:
        raise SystemExit("DATAFORGE_TRUSTED_PROXY_COUNT must be an integer.") from exc
    if proxy_count < 1:
        raise SystemExit(
            "Production Waitress mode requires DATAFORGE_TRUSTED_PROXY_COUNT >= 1 "
            "for the trusted HTTPS reverse proxy."
        )

    try:
        from waitress import serve
    except ImportError as exc:
        raise SystemExit(
            "Waitress is not installed. Run: python -m pip install 'waitress==3.0.2'"
        ) from exc

    # Waitress validates and applies the trusted proxy headers itself. Disable
    # the generic Werkzeug ProxyFix layer to avoid interpreting those headers
    # twice. Other WSGI servers can retain the app-level ProxyFix default.
    os.environ["DATAFORGE_USE_PROXY_FIX"] = "0"
    os.environ["DATAFORGE_PROXY_TRUSTED_BY_WAITRESS"] = "1"

    # Waitress owns the forwarded-header trust boundary in this topology.
    # Do not import wsgi.py: that entry point intentionally requires the
    # Werkzeug ProxyFix layer used by Gunicorn and other generic WSGI servers.
    from app import create_app
    app = create_app()

    port = int(os.environ.get("DATAFORGE_PORT", "8080"))
    threads = max(2, min(32, int(os.environ.get("DATAFORGE_WAITRESS_THREADS", "8"))))
    max_request_bytes = int(app.config.get("MAX_CONTENT_LENGTH", 250 * 1024 * 1024))

    app.logger.info(
        "Starting Waitress on 127.0.0.1:%s; reverse_proxy_count=%s; threads=%s",
        port,
        proxy_count,
        threads,
    )
    serve(
        app,
        host="127.0.0.1",
        port=port,
        threads=threads,
        connection_limit=100,
        channel_timeout=120,
        max_request_body_size=max_request_bytes,
        trusted_proxy="127.0.0.1",
        trusted_proxy_count=proxy_count,
        trusted_proxy_headers={"x-forwarded-for", "x-forwarded-proto"},
        clear_untrusted_proxy_headers=True,
        ident="DataForge Studio",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
