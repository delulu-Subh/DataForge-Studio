from __future__ import annotations

from pathlib import Path


def test_non_testing_app_writes_minimal_request_log(
    tmp_path, isolated_app_factory
):
    log_directory = tmp_path / "logs"
    app = isolated_app_factory({
        "TESTING": False,
        "ENVIRONMENT": "development",
        "LOG_FOLDER": str(log_directory),
        "LOG_DIRECTORY": str(log_directory),
    })
    response = app.test_client().get("/health?token=do-not-log-this")

    assert response.status_code == 200
    assert len(response.headers["X-Request-ID"]) == 16
    log_path = log_directory / "dataforge.log"
    assert log_path.is_file()
    content = log_path.read_text(encoding="utf-8")
    assert "method=GET path=/health status=200" in content
    assert "request_id=" in content
    assert "Authorization" not in content
    assert "do-not-log-this" not in content

    for handler in list(app.logger.handlers):
        if getattr(handler, "baseFilename", None) == str(log_path.resolve()):
            handler.close()
            app.logger.removeHandler(handler)
