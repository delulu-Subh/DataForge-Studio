from __future__ import annotations

from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[2]


def _requirements_line(path: Path, package: str) -> str:
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and re.match(
            rf"(?i)^{re.escape(package)}\s*", stripped
        ):
            return stripped
    raise AssertionError(f"{package} is missing from {path}")


def test_runtime_requirements_enforce_patched_flask_floor() -> None:
    line = _requirements_line(ROOT / "requirements.txt", "Flask")
    assert line == "Flask>=3.1.3,<4.0"


def test_runtime_requirements_enforce_patched_werkzeug_floor() -> None:
    line = _requirements_line(ROOT / "requirements.txt", "Werkzeug")
    assert line == "Werkzeug>=3.1.9,<4.0"


def test_pyproject_declares_security_minimums() -> None:
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert '"Flask>=3.1.3,<4.0"' in text
    assert '"Werkzeug>=3.1.9,<4.0"' in text


def test_windows_runtime_pins_do_not_pin_vulnerable_flask_or_werkzeug() -> None:
    path = ROOT / "requirements-win-py313-pins.txt"
    assert _requirements_line(path, "Flask") == "Flask==3.1.3"
    assert _requirements_line(path, "Werkzeug") == "Werkzeug==3.1.9"


def test_optional_pyarrow_ranges_are_aligned() -> None:
    optional = (ROOT / "requirements-optional.txt").read_text(encoding="utf-8")
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "pyarrow>=16.0,<30.0" in optional
    assert '"pyarrow>=16.0,<30.0"' in pyproject


def test_optional_security_tools_are_declared() -> None:
    path = ROOT / "requirements-security.txt"
    text = path.read_text(encoding="utf-8").lower()
    assert "pip-audit" in text
    assert "bandit" in text
    assert "ruff" in text


def test_python_310_runtime_declares_tomli_for_release_audit() -> None:
    line = _requirements_line(ROOT / "requirements.txt", "tomli")
    assert line == 'tomli>=2.0,<3.0; python_version < "3.11"'
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "\"tomli>=2.0,<3.0; python_version < '3.11'\"" in pyproject
