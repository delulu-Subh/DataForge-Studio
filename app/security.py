
"""Application-wide access boundaries, CSRF validation and security headers.

DataForge supports three access modes:
- local: loopback clients only.
- basic: HTTPS HTTP Basic Authentication.
- public: anonymous access with application security controls retained.
"""
from __future__ import annotations

import hmac
import ipaddress
import secrets
from typing import Any

from flask import (
    abort,
    current_app,
    g,
    jsonify,
    make_response,
    request,
    session,
)


_CSRF_SESSION_KEY = "_dataforge_csrf_token"
_CSRF_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})


def _csp_nonce() -> str:
    """Return a cryptographically random nonce scoped to the current request."""
    nonce = getattr(g, "_dataforge_csp_nonce", None)
    if not isinstance(nonce, str):
        nonce = secrets.token_urlsafe(18)
        g._dataforge_csp_nonce = nonce
    return nonce


def _csrf_token() -> str:
    """Return a stable, session-bound synchronizer token."""
    token = session.get(_CSRF_SESSION_KEY)
    if not isinstance(token, str) or len(token) < 32:
        token = secrets.token_urlsafe(32)
        session[_CSRF_SESSION_KEY] = token
    return token


def _is_loopback(remote_addr: str | None) -> bool:
    if not remote_addr:
        return False
    try:
        address = ipaddress.ip_address(remote_addr)
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
        return address.is_loopback
    except ValueError:
        return False


def _constant_time_text_compare(left: str, right: str) -> bool:
    """Compare UTF-8 text without leaking credential length/content timing."""
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def _unauthorized() -> Any:
    response = make_response("Authentication required.", 401)
    response.headers["WWW-Authenticate"] = (
        'Basic realm="DataForge Studio", charset="UTF-8"'
    )
    return response


def init_security(app: Any) -> None:
    """Attach request-level security controls to a Flask application."""

    @app.context_processor
    def inject_security_helpers() -> dict[str, Any]:
        return {"csrf_token": _csrf_token, "csp_nonce": _csp_nonce}

    @app.before_request
    def enforce_access_and_csrf() -> Any:
        # Reject cross-origin browser API mutations before the CSRF check.
        origin = request.headers.get("Origin")
        if (
            origin
            and request.path.startswith("/api/")
            and request.method not in _CSRF_SAFE_METHODS
        ):
            from urllib.parse import urlsplit

            supplied_origin = urlsplit(origin)
            expected_origin = urlsplit(request.host_url)
            if (
                supplied_origin.scheme.lower() != expected_origin.scheme.lower()
                or supplied_origin.netloc.lower() != expected_origin.netloc.lower()
            ):
                return jsonify({
                    "error": "cross_origin_request",
                    "message": "Cross-origin state-changing requests are not accepted.",
                }), 403

        access_mode = str(
            current_app.config.get("ACCESS_MODE", "local")
        ).strip().lower()

        # Do not trust forwarded headers here. Proxy trust must be configured
        # separately at the application boundary.
        if access_mode == "local":
            if not _is_loopback(request.remote_addr):
                abort(
                    403,
                    description="DataForge is configured for loopback-only access.",
                )

        elif access_mode == "basic":
            # The platform readiness probe is the sole opt-in auth exception.
            healthcheck_auth_exempt = (
                current_app.config.get("HEALTHCHECK_AUTH_EXEMPT", False) is True
                and request.method == "GET"
                and request.path == "/ready"
            )

            if not healthcheck_auth_exempt:
                # Authenticate every application request, including loopback requests.
                if not request.is_secure:
                    return make_response(
                        "HTTPS is required when ACCESS_MODE=basic.",
                        400,
                    )

                username = str(
                    current_app.config.get("ACCESS_USERNAME", "dataforge")
                )
                password = current_app.config.get("ACCESS_PASSWORD")
                auth = request.authorization
                supplied_username = auth.username if auth and auth.username else ""
                supplied_password = auth.password if auth and auth.password else ""

                if (
                    not isinstance(password, str)
                    or not _constant_time_text_compare(supplied_username, username)
                    or not _constant_time_text_compare(supplied_password, password)
                ):
                    return _unauthorized()

        elif access_mode == "public":
            # No application-level login is required.
            # CSRF, origin validation and response security headers remain active.
            pass

        else:
            current_app.logger.error(
                "Unsupported ACCESS_MODE=%r", access_mode
            )
            return make_response(
                "Invalid access-control configuration.",
                503,
            )

        if request.method in _CSRF_SAFE_METHODS:
            return None

        disabled_prediction_endpoint = bool(
            request.method == "POST"
            and request.path.startswith("/api/v1/models/")
            and request.path.endswith("/predict")
        )
        if disabled_prediction_endpoint:
            # Side-effect-free 503 compatibility endpoint in this release.
            return None

        if not current_app.config.get("CSRF_ENABLED", True):
            return None

        expected = session.get(_CSRF_SESSION_KEY, "")
        supplied = (
            request.form.get("csrf_token", "")
            or request.headers.get("X-CSRFToken", "")
            or request.headers.get("X-CSRF-Token", "")
        )

        if (
            not isinstance(expected, str)
            or not expected
            or not isinstance(supplied, str)
            or not supplied
            or not hmac.compare_digest(expected, supplied)
        ):
            message = (
                "CSRF token missing or invalid. "
                "Reload the page and submit the form again."
            )
            if request.is_json or request.path.startswith("/api/"):
                return jsonify({"error": message}), 400
            abort(400, description=message)

        return None

    @app.after_request
    def add_security_headers(response: Any) -> Any:
        """Apply restrictive browser policies and prevent caching of private data."""
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Referrer-Policy",
            "strict-origin-when-cross-origin",
        )
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=()",
        )
        response.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")

        nonce = _csp_nonce()
        response.headers["Content-Security-Policy"] = "; ".join((
            "default-src 'self'",
            "base-uri 'self'",
            "object-src 'none'",
            "frame-ancestors 'none'",
            "frame-src 'none'",
            "form-action 'self'",
            f"script-src 'self' 'nonce-{nonce}'",
            "script-src-attr 'none'",
            f"style-src 'self' 'nonce-{nonce}'",
            "style-src-attr 'none'",
            "img-src 'self' data: blob:",
            "font-src 'self' data:",
            "connect-src 'self'",
            "manifest-src 'self'",
            "worker-src 'self'",
            "media-src 'self'",
        ))

        response.headers["Cache-Control"] = (
            "private, no-store, no-cache, max-age=0, must-revalidate"
        )
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "Thu, 01 Jan 1970 00:00:00 GMT"
        response.headers["Surrogate-Control"] = "no-store"
        response.vary.add("Cookie")
        response.vary.add("Authorization")

        if request.is_secure:
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000",
            )

        return response
