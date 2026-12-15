"""Application-wide access boundaries, CSRF validation and security headers.

DataForge is local-first. The default access mode accepts loopback clients only.
An operator may opt into HTTP Basic authentication for direct HTTPS deployments
by setting DATAFORGE_ACCESS_MODE=basic and a strong DATAFORGE_ACCESS_PASSWORD.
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
    response.headers["WWW-Authenticate"] = 'Basic realm="DataForge Studio", charset="UTF-8"'
    return response


def init_security(app: Any) -> None:
    """Attach request-level security controls to a Flask application."""

    @app.context_processor
    def inject_security_helpers() -> dict[str, Any]:
        return {"csrf_token": _csrf_token, "csp_nonce": _csp_nonce}

    @app.before_request
    def enforce_access_and_csrf() -> Any:
        # Reject cross-origin browser API mutations before the CSRF check so
        # clients receive a clear 403 instead of a missing-token response.
        origin = request.headers.get("Origin")
        if origin and request.path.startswith("/api/") and request.method not in _CSRF_SAFE_METHODS:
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

        access_mode = str(current_app.config.get("ACCESS_MODE", "local")).strip().lower()
        is_local = _is_loopback(request.remote_addr)

        # Do not trust X-Forwarded-For or X-Forwarded-Proto here. They are
        # attacker-controlled unless a separately configured trusted-proxy
        # boundary has been established.
        if access_mode == "local":
            if not is_local:
                abort(403, description="DataForge is configured for loopback-only access.")
        elif access_mode == "basic":
            # In basic mode authenticate every request, including loopback.
            # This avoids a reverse-proxy connection being mistaken for the
            # original remote client merely because the proxy is on localhost.
            if not request.is_secure:
                return make_response("HTTPS is required when ACCESS_MODE=basic.", 400)
            username = str(current_app.config.get("ACCESS_USERNAME", "dataforge"))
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
        else:
            current_app.logger.error("Unsupported ACCESS_MODE=%r", access_mode)
            return make_response("Invalid access-control configuration.", 503)

        if request.method in _CSRF_SAFE_METHODS:
            return None

        # Browser session-authenticated mutations require a synchronizer token.
        disabled_prediction_endpoint = bool(
            request.method == "POST"
            and request.path.startswith("/api/v1/models/")
            and request.path.endswith("/predict")
        )
        if disabled_prediction_endpoint:
            # This endpoint is a side-effect-free 503 compatibility response in
            # the reporting-only release. Any future bearer endpoint must add
            # its own token validation before being exempted from browser CSRF.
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
            message = "CSRF token missing or invalid. Reload the page and submit the form again."
            if request.is_json or request.path.startswith("/api/"):
                return jsonify({"error": message}), 400
            abort(400, description=message)
        return None

    @app.after_request
    def add_security_headers(response: Any) -> Any:
        """Apply restrictive browser policies and prevent caching of private data.

        DataForge pages, APIs, reports and downloads can contain user datasets.
        The application therefore opts out of browser and intermediary storage
        for every response, including error responses and authentication failures.
        """
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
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

        # No-store is intentional: even authenticated responses must not be
        # retained by a shared proxy, browser cache, or back/forward cache layer.
        response.headers["Cache-Control"] = "private, no-store, no-cache, max-age=0, must-revalidate"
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
