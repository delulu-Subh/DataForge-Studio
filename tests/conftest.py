from itertools import count
from pathlib import Path

import pandas as pd
import pytest

from app import create_app


@pytest.fixture
def isolated_app_factory(tmp_path):
    """Create every test app with *all* persistent state under tmp_path.

    This is intentionally the only app-construction fixture used by active
    tests.  Each app receives a distinct root so multiple app instances cannot
    share databases, logs, uploads, reports, or background job state.
    """
    created_apps = []
    app_number = count()

    def make_app(overrides=None):
        instance = tmp_path / f"dataforge-test-app-{next(app_number)}" / "instance"
        configuration = {
            "TESTING": True,
            "BASE_DIR": str(instance.parent),
            "DATABASE_PATH": str(instance / "database" / "dataforge.sqlite3"),
            "UPLOAD_FOLDER": str(instance / "uploads"),
            "DATASET_FOLDER": str(instance / "datasets"),
            "PROFILE_FOLDER": str(instance / "profiles"),
            "RUN_FOLDER": str(instance / "analysis_runs"),
            "REPORT_FOLDER": str(instance / "reports"),
            "EXPORT_FOLDER": str(instance / "exports"),
            "CHART_FOLDER": str(instance / "charts"),
            "TEMP_FOLDER": str(instance / "temporary"),
            "LOG_FOLDER": str(instance / "logs"),
            "LOG_DIRECTORY": str(instance / "logs"),
            "MODEL_REGISTRY_FOLDER": str(instance / "model_registry"),
            "BATCH_INFERENCE_FOLDER": str(instance / "batch_inference"),
            "ADVANCED_WORKSPACE_FOLDER": str(instance / "advanced_workspaces"),
        }
        if overrides:
            configuration.update(dict(overrides))

        app = create_app(configuration)
        created_apps.append(app)
        return app

    yield make_app

    for app in reversed(created_apps):
        job_manager = app.extensions.get("dataforge_jobs")
        if job_manager is not None:
            job_manager.executor.shutdown(wait=True, cancel_futures=True)

        # Non-testing observability tests may install a rotating file handler.
        # Close only handlers owned by temporary test storage.
        for handler in list(app.logger.handlers):
            filename = getattr(handler, "baseFilename", None)
            if filename and Path(filename).resolve().is_relative_to(tmp_path.resolve()):
                handler.close()
                app.logger.removeHandler(handler)
from app.data.profiling import build_profile


@pytest.fixture
def sales_frame():
    return pd.DataFrame({
        "Amount": [10, 20, 30, 40, 1000, 60, 70, 80, 90, 100],
        "Profit": [2, 4, 6, 8, 200, 12, 14, 16, 18, 20],
        "Category": ["A", "A", "B", "B", "A", "C", "C", "B", "A", "C"],
        "PaymentMode": ["Card", "Cash", "Card", "Cash", "Card", "UPI", "UPI", "Cash", "Card", "UPI"],
        "OrderDate": ["2026-01-01", "2026-01-05", "2026-02-01", "2026-02-03", "2026-03-01", "2026-03-06", "2026-04-01", "2026-04-02", "2026-05-01", "2026-05-02"],
        "OrderID": list(range(1001, 1011)),
    })


@pytest.fixture
def sales_profile(sales_frame):
    return build_profile(sales_frame)


@pytest.fixture
def auto_config(sales_profile):
    return {
        "analysis_mode": "automatic",
        "selected_columns": {
            "numeric": ["Amount", "Profit"],
            "categorical": ["Category", "PaymentMode"],
            "datetime": ["OrderDate"],
            "identifier": ["OrderID"],
            "text": [],
            "ignored": ["OrderID"],
        },
        "analysis_modules": {k: True for k in ["data_quality", "descriptive", "distributions", "correlations", "group_analysis", "outliers", "statistical_tests", "date_analysis"]},
        "metrics": ["count", "sum", "mean", "median", "minimum", "maximum", "standard_deviation"],
        "group_by": ["Category"], "filters": [], "charts": [], "report_sections": [], "custom_metrics": [], "question": "",
    }
