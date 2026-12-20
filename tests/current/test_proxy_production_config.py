"""Production proxy configuration must fail closed when ProxyFix is disabled."""
from __future__ import annotations

import pytest
from flask import Flask

from app import _validate_runtime_configuration


@pytest.fixture
def valid_production_config() -> dict[str, object]:
    return {
        "ENVIRONMENT": "production",
        "ACCESS_MODE": "basic",
        "ACCESS_USERNAME": "dataforge-admin",
        "ACCESS_PASSWORD": "a" * 36,
        "SECRET_KEY": "s" * 48,
        "SESSION_COOKIE_SECURE": True,
        "DEBUG": False,
        "TRUSTED_PROXY_COUNT": 1,
        "USE_PROXY_FIX": True,
        "CSRF_ENABLED": True,
        "MAX_CONTENT_LENGTH": 26 * 1024 * 1024,
        "MAX_ROWS": 100_000,
        "JOB_WORKERS": 1,
        "MAX_ACTIVE_JOBS": 1,
    }


def test_production_configuration_accepts_enabled_trusted_proxy(
    valid_production_config: dict[str, object],
) -> None:
    app = Flask(__name__)
    app.config.update(valid_production_config)

    _validate_runtime_configuration(app)

    assert app.config["USE_PROXY_FIX"] is True


def test_production_configuration_rejects_disabled_proxy_fix(
    valid_production_config: dict[str, object],
) -> None:
    app = Flask(__name__)
    app.config.update(valid_production_config)
    app.config["USE_PROXY_FIX"] = False

    with pytest.raises(RuntimeError, match="exactly one trusted-proxy handler"):
        _validate_runtime_configuration(app)



def test_production_configuration_accepts_waitress_native_proxy_handling(
    valid_production_config: dict[str, object],
) -> None:
    app = Flask(__name__)
    app.config.update(valid_production_config)
    app.config["USE_PROXY_FIX"] = False
    app.config["PROXY_TRUSTED_BY_WAITRESS"] = True

    _validate_runtime_configuration(app)

    assert app.config["USE_PROXY_FIX"] is False
    assert app.config["PROXY_TRUSTED_BY_WAITRESS"] is True


def test_production_configuration_rejects_missing_proxy_handler(
    valid_production_config: dict[str, object],
) -> None:
    app = Flask(__name__)
    app.config.update(valid_production_config)
    app.config["USE_PROXY_FIX"] = False
    app.config["PROXY_TRUSTED_BY_WAITRESS"] = False

    with pytest.raises(RuntimeError, match="exactly one trusted-proxy handler"):
        _validate_runtime_configuration(app)


def test_production_configuration_rejects_double_proxy_handler(
    valid_production_config: dict[str, object],
) -> None:
    app = Flask(__name__)
    app.config.update(valid_production_config)
    app.config["USE_PROXY_FIX"] = True
    app.config["PROXY_TRUSTED_BY_WAITRESS"] = True

    with pytest.raises(RuntimeError, match="exactly one trusted-proxy handler"):
        _validate_runtime_configuration(app)
