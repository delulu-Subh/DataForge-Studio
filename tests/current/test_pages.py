from pathlib import Path

from app.repositories import Repository


def test_homepage_returns_success(isolated_app_factory):
    client = isolated_app_factory().test_client()

    response = client.get("/")

    assert response.status_code == 200
    assert b"DataForge Studio" in response.data
    assert b"API Health" not in response.data


def test_settings_diagnostics_exposes_accessible_live_status(isolated_app_factory):
    app = isolated_app_factory()
    response = app.test_client().get("/settings")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'id="diagnostics-status"' in html
    assert 'role="status"' in html
    assert 'aria-live="polite"' in html
    assert 'aria-atomic="true"' in html
    assert 'aria-label="Storage diagnostic details"' in html

    script = (Path(__file__).resolve().parents[2] / "app" / "web" / "static" / "js" / "settings.js").read_text(encoding="utf-8")
    assert 'status.textContent = "Storage diagnostics are running."' in script
    assert 'status.textContent = "Storage diagnostics completed successfully."' in script
    assert "Storage diagnostics failed:" in script


def test_dataset_html_and_api_listings_are_paginated(isolated_app_factory):
    app = isolated_app_factory()
    repository = Repository(app.config["DATABASE_PATH"])

    for index in range(27):
        repository.create_dataset({
            "id": f"{index + 1:032x}",
            "filename": f"dataset-{index:02d}.csv",
            "stored_name": f"{index}.csv",
            "extension": "csv",
            "file_size": 1024,
            "sha256": "test-digest",
            "row_count": 10,
            "column_count": 2,
            "created_at": f"2026-12-14T00:00:{index:02d}+00:00",
            "profile": {"columns": [], "column_roles": {}},
        })

    client = app.test_client()
    first_page = client.get("/datasets")
    assert first_page.status_code == 200
    assert b"27 dataset(s) in this workspace" in first_page.data
    assert b"Page 1 of 2" in first_page.data
    assert b"dataset-26.csv" in first_page.data
    assert b"dataset-01.csv" not in first_page.data

    second_page = client.get("/datasets?page=2")
    assert second_page.status_code == 200
    assert b"Page 2 of 2" in second_page.data
    assert b"dataset-01.csv" in second_page.data
    assert b"dataset-00.csv" in second_page.data
    assert b"dataset-26.csv" not in second_page.data

    api_page = client.get("/api/v1/datasets?page=2&per_page=10")
    assert api_page.status_code == 200
    payload = api_page.get_json()
    assert len(payload["datasets"]) == 10
    assert payload["pagination"] == {
        "page": 2,
        "per_page": 10,
        "total": 27,
        "total_pages": 3,
        "has_previous": True,
        "has_next": True,
    }

    invalid_page = client.get("/api/v1/datasets?page=0")
    assert invalid_page.status_code == 400
    assert invalid_page.get_json()["error"] == "invalid_pagination"

    invalid_size = client.get("/api/v1/datasets?per_page=101")
    assert invalid_size.status_code == 400



def test_standalone_workspace_route_renders_live_empty_states(isolated_app_factory):
    client = isolated_app_factory().test_client()
    response = client.get("/workspace")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Workspace overview" in html
    assert "UPLOADED DATASETS" in html
    assert "No datasets yet" in html
    assert "No reports generated" in html
    assert "Data quality overview" in html
    assert "No analysis activity yet" in html
