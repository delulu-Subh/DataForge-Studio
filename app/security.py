
"""Application-wide access boundaries, CSRF validation and security headers.

DataForge supports loopback-only local mode, shared HTTPS Basic authentication,
and individual HTTPS account sessions. Anonymous public access is development-only
and rejected by the production entry point.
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
    redirect,
    url_for,
)

from .database import (
    PublicApiRateLimitError,
    PublicGuestRateLimitError,
    check_public_api_rate_limit,
    connect,
    get_user_by_id,
    ensure_public_guest,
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
        principal = getattr(g, "dataforge_user", None)
        return {
            "csrf_token": _csrf_token,
            "csp_nonce": _csp_nonce,
            "current_user": principal,
            "dataforge_access_mode": current_app.config.get("ACCESS_MODE", "local"),
        }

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
            healthcheck_auth_exempt = (
                current_app.config.get("HEALTHCHECK_AUTH_EXEMPT", False) is True
                and request.method == "GET"
                and request.path == "/ready"
            )
            if not healthcheck_auth_exempt:
                if not request.is_secure:
                    return make_response(
                        "HTTPS is required when ACCESS_MODE=basic.",
                        400,
                    )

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

                with connect(current_app.config["DATABASE_PATH"]) as connection:
                    row = connection.execute(
                        """SELECT id,email,display_name,role,session_version
                           FROM users WHERE auth_provider='basic' AND auth_subject=?
                           AND is_active=1""",
                        (username.strip().lower(),),
                    ).fetchone()
                if not row:
                    current_app.logger.error("Basic-auth owner principal is not provisioned.")
                    return make_response("Authentication principal is not provisioned.", 503)
                g.dataforge_user_id = row["id"]
                g.dataforge_user = dict(row)

        elif access_mode == "accounts":
            healthcheck_auth_exempt = (
                current_app.config.get("HEALTHCHECK_AUTH_EXEMPT", False) is True
                and request.method == "GET"
                and request.path == "/ready"
            )
            production_environment = str(
                current_app.config.get("ENVIRONMENT", "development")
            ).strip().lower() in {"production", "prod"}
            if production_environment and not request.is_secure and not healthcheck_auth_exempt:
                return make_response(
                    "HTTPS is required when ACCESS_MODE=accounts.",
                    400,
                )

            exempt = (
                request.path == "/login"
                or request.path.startswith("/static/")
                or (
                    current_app.config.get("HEALTHCHECK_AUTH_EXEMPT", False) is True
                    and request.method == "GET"
                    and request.path == "/ready"
                )
            )
            if not exempt:
                user_id = session.get("_dataforge_user_id")
                session_version = session.get("_dataforge_session_version")
                user = get_user_by_id(current_app.config["DATABASE_PATH"], user_id) if user_id else None
                if (
                    not user
                    or not session_version
                    or not hmac.compare_digest(
                        str(user.get("session_version", "")),
                        str(session_version),
                    )
                ):
                    session.clear()
                    if request.path.startswith("/api/") or request.is_json:
                        return jsonify({
                            "error": "authentication_required",
                            "message": "Sign in to access this workspace.",
                        }), 401
                    return redirect(url_for("pages.login"))
                g.dataforge_user_id = user["id"]
                g.dataforge_user = user

        elif access_mode == "public":
            healthcheck_auth_exempt = (
                current_app.config.get("HEALTHCHECK_AUTH_EXEMPT", False) is True
                and request.method == "GET"
                and request.path == "/ready"
            )
            if healthcheck_auth_exempt:
                return None

            production_environment = str(
                current_app.config.get("ENVIRONMENT", "development")
            ).strip().lower() in {"production", "prod"}
            if production_environment and not request.is_secure:
                return make_response(
                    "HTTPS is required when ACCESS_MODE=public.",
                    400,
                )

            # Public means no login prompt, not a shared workspace. A random
            # identity is stored in Flask's signed, secure session cookie and
            # every repository request is scoped to that visitor's owner ID.
            if request.path.startswith("/api/") or request.method not in _CSRF_SAFE_METHODS:
                try:
                    check_public_api_rate_limit(
                        current_app.config["DATABASE_PATH"],
                        remote_addr=request.remote_addr,
                        max_requests_per_minute=current_app.config.get(
                            "PUBLIC_API_REQUESTS_PER_MINUTE", 240
                        ),
                    )
                except PublicApiRateLimitError:
                    response = jsonify({
                        "error": "public_request_rate_limited",
                        "message": "This network has exceeded the public request budget. Retry shortly.",
                    })
                    response.headers["Retry-After"] = "60"
                    return response, 429

            guest_user_id = session.get("_dataforge_guest_user_id")
            guest_token = (
                guest_user_id.removeprefix("guest_")
                if isinstance(guest_user_id, str) and guest_user_id.startswith("guest_")
                else ""
            )
            if (
                len(guest_token) != 32
                or any(character not in "0123456789abcdef" for character in guest_token)
            ):
                guest_user_id = f"guest_{secrets.token_hex(16)}"
                session["_dataforge_guest_user_id"] = guest_user_id
                session.permanent = True

            try:
                owner_id = ensure_public_guest(
                    current_app.config["DATABASE_PATH"],
                    guest_user_id,
                    remote_addr=request.remote_addr,
                    max_per_hour=current_app.config.get("PUBLIC_GUEST_CREATIONS_PER_HOUR", 30),
                )
                principal = get_user_by_id(
                    current_app.config["DATABASE_PATH"],
                    owner_id,
                )
            except PublicGuestRateLimitError:
                response = jsonify({
                    "error": "guest_creation_rate_limited",
                    "message": "Too many new anonymous workspaces were created from this network. Try again later.",
                })
                response.headers["Retry-After"] = "3600"
                return response, 429
            except (OSError, ValueError):
                current_app.logger.exception("Could not initialise anonymous public workspace.")
                return make_response("Public workspace could not be initialised.", 503)

            if not principal:
                current_app.logger.error("Anonymous public workspace principal is unavailable.")
                return make_response("Public workspace could not be initialised.", 503)

            g.dataforge_user_id = owner_id
            g.dataforge_user = principal

        else:
            current_app.logger.error("Unsupported ACCESS_MODE=%r", access_mode)
            return make_response("Invalid access-control configuration.", 503)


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
