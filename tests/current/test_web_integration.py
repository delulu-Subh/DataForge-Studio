import io
import json
import time

import pytest



@pytest.fixture
def web_app(isolated_app_factory):
    return isolated_app_factory()


def csrf_headers(client):
    client.get("/datasets")
    with client.session_transaction() as session:
        token = session["_dataforge_csrf_token"]
    return {"X-CSRFToken": token}


def upload_sales(client):
    from pathlib import Path
    sample_path = Path(__file__).resolve().parents[2] / "examples" / "sales_demo.csv"
    with sample_path.open("rb") as source:
        response = client.post(
            "/api/v1/datasets/upload",
            data={"file": (io.BytesIO(source.read()), "sales_demo.csv")},
            content_type="multipart/form-data",
            headers=csrf_headers(client),
        )
    assert response.status_code == 201
    return response.get_json()["dataset"]


def wait_for_job(client, job_id, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/jobs/{job_id}")
        assert response.status_code == 200
        job = response.get_json()["job"]
        if job["status"] in {"completed", "failed", "cancelled", "timed_out"}:
            return job
        time.sleep(0.05)
    pytest.fail("Analysis job did not finish before the test timeout.")


def test_pages_and_dataset_explorer_are_integrated(web_app):
    client = web_app.test_client()
    for route in ("/", "/datasets", "/reports", "/history", "/settings", "/health"):
        assert client.get(route).status_code == 200

    dataset = upload_sales(client)
    dataset_id = dataset["id"]
    for route in (
        f"/datasets/{dataset_id}",
        f"/datasets/{dataset_id}/explorer",
        f"/datasets/{dataset_id}/analysis",
    ):
        assert client.get(route).status_code == 200

    response = client.get(f"/api/v1/datasets/{dataset_id}/records?limit=5")
    assert response.status_code == 200
    payload = response.get_json()
    assert len(payload["rows"]) == 5
    assert payload["total_rows"] == dataset["row_count"]

    invalid = client.get(
        f"/api/v1/datasets/{dataset_id}/records?sort_by=missing_column"
    )
    assert invalid.status_code == 400


def test_upload_rejects_unsupported_and_missing_files(web_app):
    client = web_app.test_client()
    assert client.post("/api/v1/datasets/upload").status_code == 400
    response = client.post(
        "/api/v1/datasets/upload",
        data={"file": (io.BytesIO(b"not a dataset"), "malware.exe")},
        content_type="multipart/form-data",
        headers=csrf_headers(client),
    )
    assert response.status_code == 415


def test_automatic_analysis_report_exports_and_history_round_trip(web_app):
    client = web_app.test_client()
    dataset = upload_sales(client)
    dataset_id = dataset["id"]

    config_response = client.get(
        f"/api/v1/datasets/{dataset_id}/default-config"
    )
    assert config_response.status_code == 200
    config = config_response.get_json()["config"]

    started = client.post(
        "/api/v1/analysis",
        json={"dataset_id": dataset_id, "config": config},
        headers=csrf_headers(client),
    )
    assert started.status_code == 202
    job = wait_for_job(client, started.get_json()["job_id"])
    assert job["status"] == "completed", job.get("error")

    run_id = job["run_id"]
    report_api = client.get(f"/api/v1/reports/{run_id}")
    assert report_api.status_code == 200
    report = report_api.get_json()["report"]
    assert report["run_id"] == run_id
    assert report["sections"]

    report_page = client.get(f"/reports/{run_id}")
    assert report_page.status_code == 200
    assert b"chart-viewport" in report_page.data
    assert b"REPORT SECTION" in report_page.data

    expected_types = {
        "html": "text/html",
        "pdf": "application/pdf",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "json": "application/json",
        "findings-csv": "text/csv",
        "numeric-summary-csv": "text/csv",
        "correlations-csv": "text/csv",
    }
    for kind, content_type in expected_types.items():
        response = client.get(
            f"/api/v1/reports/{run_id}/download/{kind}"
        )
        assert response.status_code == 200, kind
        assert response.content_type.startswith(content_type), (
            kind,
            response.content_type,
        )
        assert len(response.data) > 0
        # File-backed report downloads expose an open file wrapper. Close the
        # test response explicitly, matching the WSGI server's normal lifecycle.
        response.close()

    history = client.get("/api/v1/history")
    assert history.status_code == 200
    assert any(item["id"] == run_id for item in history.get_json()["runs"])


def test_browser_origin_protection_rejects_cross_origin_state_changes(web_app):
    client = web_app.test_client()
    response = client.post(
        "/api/v1/analysis",
        json={},
        headers={"Origin": "https://untrusted.example"},
    )
    assert response.status_code == 403


def test_analysis_submission_returns_429_when_atomic_capacity_is_full(isolated_app_factory, monkeypatch):
    app = isolated_app_factory({"MAX_ACTIVE_JOBS": 1})
    client = app.test_client()
    dataset = upload_sales(client)
    manager = app.extensions["dataforge_jobs"]

    class HoldingExecutor:
        def submit(self, *_args, **_kwargs):
            return object()

    monkeypatch.setattr(manager, "executor", HoldingExecutor())
    config = client.get(
        f"/api/v1/datasets/{dataset['id']}/default-config"
    ).get_json()["config"]
    first = client.post(
        "/api/v1/analysis",
        json={"dataset_id": dataset["id"], "config": config},
        headers=csrf_headers(client),
    )
    second = client.post(
        "/api/v1/analysis",
        json={"dataset_id": dataset["id"], "config": config},
        headers=csrf_headers(client),
    )

    assert first.status_code == 202
    assert second.status_code == 429
    assert second.get_json()["error"] == "too_many_active_jobs"
    assert second.get_json()["limit"] == 1
    assert app.extensions["dataforge_jobs"].repository.count_active_jobs() == 1



def test_job_can_be_cancelled_while_queued_and_terminal_status_is_visible(
    isolated_app_factory, monkeypatch
):
    app = isolated_app_factory()
    client = app.test_client()
    dataset = upload_sales(client)

    class HoldingExecutor:
        def submit(self, *_args, **_kwargs):
            return object()

    monkeypatch.setattr(app.extensions["dataforge_jobs"], "executor", HoldingExecutor())
    config = client.get(
        f"/api/v1/datasets/{dataset['id']}/default-config"
    ).get_json()["config"]
    started = client.post(
        "/api/v1/analysis",
        json={"dataset_id": dataset["id"], "config": config},
        headers=csrf_headers(client),
    )
    assert started.status_code == 202
    job_id = started.get_json()["job_id"]

    cancelled = client.post(
        f"/api/v1/jobs/{job_id}/cancel",
        headers=csrf_headers(client),
    )
    assert cancelled.status_code == 202
    assert cancelled.get_json()["status"] == "cancelled"
    job = client.get(f"/api/v1/jobs/{job_id}").get_json()["job"]
    assert job["status"] == "cancelled"
    assert job["stage"] == "cancelled"


def test_failed_job_can_be_resubmitted_with_its_saved_configuration(
    isolated_app_factory, monkeypatch
):
    from app.repositories import Repository

    app = isolated_app_factory()
    client = app.test_client()
    dataset = upload_sales(client)

    class HoldingExecutor:
        def submit(self, *_args, **_kwargs):
            return object()

    manager = app.extensions["dataforge_jobs"]
    monkeypatch.setattr(manager, "executor", HoldingExecutor())
    config = client.get(
        f"/api/v1/datasets/{dataset['id']}/default-config"
    ).get_json()["config"]
    started = client.post(
        "/api/v1/analysis",
        json={"dataset_id": dataset["id"], "config": config},
        headers=csrf_headers(client),
    )
    previous_id = started.get_json()["job_id"]
    Repository(app.config["DATABASE_PATH"]).update_job(
        previous_id,
        status="failed",
        progress=100,
        stage="failed",
        error="simulated failure",
        finished_at="2026-12-20T00:00:00+00:00",
    )

    retried = client.post(
        f"/api/v1/jobs/{previous_id}/retry",
        headers=csrf_headers(client),
    )
    assert retried.status_code == 202
    new_id = retried.get_json()["job_id"]
    assert new_id != previous_id
    assert retried.get_json()["retry_of"] == previous_id
    new_job = client.get(f"/api/v1/jobs/{new_id}").get_json()["job"]
    assert new_job["status"] == "queued"
    assert new_job["config"] == config



def test_csv_data_explorer_preview_records_and_export_use_bounded_readers(
    web_app, monkeypatch
):
    import csv

    client = web_app.test_client()
    dataset = upload_sales(client)
    dataset_id = dataset["id"]

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError(
            "Unfiltered CSV preview, records and export must use bounded chunk readers."
        )

    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)

    preview = client.get(
        f"/api/v1/datasets/{dataset_id}/preview?offset=2&limit=3"
    )
    assert preview.status_code == 200
    preview_payload = preview.get_json()
    assert len(preview_payload["rows"]) == 3
    assert preview_payload["offset"] == 2
    assert preview_payload["total_rows"] == dataset["row_count"]

    records = client.get(
        f"/api/v1/datasets/{dataset_id}/records?offset=2&limit=3"
    )
    assert records.status_code == 200
    records_payload = records.get_json()
    assert records_payload["rows"] == preview_payload["rows"]
    assert records_payload["total_rows"] == dataset["row_count"]

    exported = client.get(f"/api/v1/datasets/{dataset_id}/export")
    assert exported.status_code == 200
    assert exported.mimetype == "text/csv"
    assert exported.data.startswith(b"\xef\xbb\xbf")
    assert exported.data.count(b"\xef\xbb\xbf") == 1

    table = list(csv.reader(io.StringIO(exported.data.decode("utf-8-sig"))))
    assert len(table) == dataset["row_count"] + 1
    assert table[0] == [
        column["name"] for column in dataset["profile"]["columns"]
    ]


def test_csv_data_explorer_empty_page_preserves_schema(web_app):
    client = web_app.test_client()
    dataset = upload_sales(client)
    dataset_id = dataset["id"]

    response = client.get(
        f"/api/v1/datasets/{dataset_id}/records?offset=100000&limit=10"
    )
    assert response.status_code == 200
    payload = response.get_json()
    assert payload["rows"] == []
    assert payload["total_rows"] == dataset["row_count"]
    assert payload["columns"] == [
        column["name"] for column in dataset["profile"]["columns"]
    ]



def test_csv_data_explorer_streams_search_and_filters_without_full_dataframe(
    web_app, monkeypatch
):
    import csv
    from urllib.parse import urlencode

    client = web_app.test_client()
    dataset = upload_sales(client)
    dataset_id = dataset["id"]

    baseline = client.get(
        f"/api/v1/datasets/{dataset_id}/records?limit=200"
    )
    assert baseline.status_code == 200
    all_rows = baseline.get_json()["rows"]
    expected_amount = [
        row for row in all_rows
        if float(row["Amount"]) > 30
    ]

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("Filtered CSV routes must use chunked readers.")

    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)

    filters = json.dumps([
        {"column": "Amount", "operator": "gt", "value": 30}
    ])
    query = urlencode({"filters": filters, "offset": 1, "limit": 3})
    filtered = client.get(
        f"/api/v1/datasets/{dataset_id}/records?{query}"
    )
    assert filtered.status_code == 200
    payload = filtered.get_json()
    assert payload["total_rows"] == len(expected_amount)
    assert payload["rows"] == expected_amount[1:4]

    search = client.get(
        f"/api/v1/datasets/{dataset_id}/records?q=Cash&limit=200"
    )
    assert search.status_code == 200
    expected_cash = [
        row for row in all_rows
        if any("cash" in str(value).casefold() for value in row.values())
    ]
    assert search.get_json()["rows"] == expected_cash
    assert search.get_json()["total_rows"] == len(expected_cash)

    export = client.get(
        f"/api/v1/datasets/{dataset_id}/export?{urlencode({'filters': filters})}"
    )
    assert export.status_code == 200
    table = list(csv.reader(io.StringIO(export.data.decode("utf-8-sig"))))
    assert table[0] == [
        column["name"] for column in dataset["profile"]["columns"]
    ]
    assert len(table) == len(expected_amount) + 1


def test_csv_streamed_export_with_no_filter_matches_returns_header_only(
    web_app, monkeypatch
):
    import csv
    from urllib.parse import urlencode

    client = web_app.test_client()
    dataset = upload_sales(client)
    dataset_id = dataset["id"]

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("Chunked CSV export must not load the full DataFrame.")

    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)
    filters = json.dumps([
        {"column": "Amount", "operator": "gt", "value": 10_000_000}
    ])
    response = client.get(
        f"/api/v1/datasets/{dataset_id}/export?"
        + urlencode({"filters": filters})
    )
    assert response.status_code == 200
    table = list(csv.reader(io.StringIO(response.data.decode("utf-8-sig"))))
    assert len(table) == 1
    assert table[0] == [
        column["name"] for column in dataset["profile"]["columns"]
    ]



def test_csv_explorer_chunked_routes_preserve_mixed_column_dtype(web_app, monkeypatch):
    client = web_app.test_client()
    response = client.post(
        "/api/v1/datasets/upload",
        data={
            "file": (
                io.BytesIO(b"mixed,amount\n1,2\nword,3\n"),
                "mixed-values.csv",
            )
        },
        content_type="multipart/form-data",
        headers=csrf_headers(client),
    )
    assert response.status_code == 201
    dataset = response.get_json()["dataset"]
    assert next(
        column["dtype"]
        for column in dataset["profile"]["columns"]
        if column["name"] == "mixed"
    ) == "object"

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("Chunked CSV routes must not use full DataFrame loading.")

    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)
    page = client.get(
        f"/api/v1/datasets/{dataset['id']}/records?offset=0&limit=1"
    )
    assert page.status_code == 200
    assert page.get_json()["rows"][0]["mixed"] == "1"
    assert page.get_json()["rows"][0]["amount"] == 2

    export = client.get(f"/api/v1/datasets/{dataset['id']}/export")
    assert export.status_code == 200
    assert b"1,2" in export.data
    assert b"word,3" in export.data



def test_csv_data_explorer_numeric_sort_uses_disk_backed_page_reader(
    web_app, monkeypatch
):
    client = web_app.test_client()
    response = client.post(
        "/api/v1/datasets/upload",
        data={
            "file": (
                io.BytesIO(
                    b"customer,amount,segment\n"
                    b"A,2,retail\n"
                    b"B,1,online\n"
                    b"C,2,retail\n"
                    b"D,,online\n"
                ),
                "sortable-sales.csv",
            )
        },
        content_type="multipart/form-data",
        headers=csrf_headers(client),
    )
    assert response.status_code == 201
    dataset = response.get_json()["dataset"]

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("Numeric CSV sorting must use the disk-backed page reader.")

    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)
    sorted_page = client.get(
        f"/api/v1/datasets/{dataset['id']}/records"
        "?sort_by=amount&sort_dir=asc&offset=1&limit=2"
    )
    assert sorted_page.status_code == 200, sorted_page.get_json()
    payload = sorted_page.get_json()
    assert payload["total_rows"] == 4
    assert [row["customer"] for row in payload["rows"]] == ["A", "C"]

    descending = client.get(
        f"/api/v1/datasets/{dataset['id']}/records"
        "?sort_by=amount&sort_dir=desc&offset=0&limit=3"
    )
    assert descending.status_code == 200, descending.get_json()
    assert [row["customer"] for row in descending.get_json()["rows"]] == [
        "A", "C", "B"
    ]



def test_csv_data_explorer_numeric_sorted_export_streams_without_full_dataframe(
    web_app, monkeypatch
):
    import csv

    client = web_app.test_client()
    dataset = upload_sales(client)
    dataset_id = dataset["id"]

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("Numeric sorted CSV export must use the disk-backed path.")

    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)
    response = client.get(
        f"/api/v1/datasets/{dataset_id}/export?sort_by=Amount&sort_dir=asc"
    )
    assert response.status_code == 200
    table = list(csv.reader(io.StringIO(response.data.decode("utf-8-sig"))))
    assert table[0] == [
        column["name"] for column in dataset["profile"]["columns"]
    ]
    amounts = [float(row[table[0].index("Amount")]) for row in table[1:]]
    assert amounts == sorted(amounts)
    assert len(table) == dataset["row_count"] + 1



def test_csv_data_explorer_text_sorted_export_streams_without_full_dataframe(
    web_app, monkeypatch
):
    import csv

    client = web_app.test_client()
    dataset = upload_sales(client)

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("String-only sorted CSV export must use the disk-backed path.")

    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)
    response = client.get(
        f"/api/v1/datasets/{dataset['id']}/export?sort_by=Region&sort_dir=asc"
    )
    assert response.status_code == 200
    table = list(csv.reader(io.StringIO(response.data.decode("utf-8-sig"))))
    region_index = table[0].index("Region")
    regions = [row[region_index] for row in table[1:]]
    assert regions == sorted(regions)
    assert len(table) == dataset["row_count"] + 1



def test_parquet_preview_and_unfiltered_records_use_bounded_page_reader(
    web_app, monkeypatch
):
    import pandas as pd

    client = web_app.test_client()
    uploaded = upload_sales(client)
    dataset_id = uploaded["id"]
    original_repo_factory = __import__("app.web", fromlist=["repo"]).repo
    observed = []

    def parquet_repo_factory():
        repository = original_repo_factory()

        class ParquetDatasetRepository:
            def get_dataset(self, identifier):
                dataset = repository.get_dataset(identifier)
                if dataset is not None:
                    dataset["extension"] = "parquet"
                return dataset

        return ParquetDatasetRepository()

    def bounded_page_reader(path, **kwargs):
        observed.append((path, kwargs))
        values = {
            column["name"]: [None, None]
            for column in uploaded["profile"]["columns"]
        }
        values["OrderID"] = [1003, 1004]
        values["Region"] = ["East", "South"]
        return pd.DataFrame(values), int(uploaded["row_count"])

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("Parquet preview and plain records pagination must use bounded batches.")

    monkeypatch.setattr("app.web.repo", parquet_repo_factory)
    monkeypatch.setattr("app.web.read_parquet_page", bounded_page_reader)
    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)

    preview = client.get(
        f"/api/v1/datasets/{dataset_id}/preview?offset=2&limit=2"
    )
    assert preview.status_code == 200
    preview_payload = preview.get_json()
    assert preview_payload["offset"] == 2
    assert preview_payload["total_rows"] == uploaded["row_count"]
    assert [row["OrderID"] for row in preview_payload["rows"]] == [1003, 1004]

    records = client.get(
        f"/api/v1/datasets/{dataset_id}/records?offset=2&limit=2"
    )
    assert records.status_code == 200
    records_payload = records.get_json()
    assert records_payload["offset"] == 2
    assert records_payload["total_rows"] == uploaded["row_count"]
    assert records_payload["rows"] == preview_payload["rows"]
    assert len(observed) == 2
    assert all(kwargs["offset"] == 2 and kwargs["limit"] == 2 for _, kwargs in observed)



@pytest.mark.parametrize("extension", ["arrow", "feather"])
def test_ipc_preview_and_unfiltered_records_use_bounded_page_reader(
    web_app, monkeypatch, extension
):
    import pandas as pd

    client = web_app.test_client()
    uploaded = upload_sales(client)
    dataset_id = uploaded["id"]
    original_repo_factory = __import__("app.web", fromlist=["repo"]).repo
    observed = []

    def ipc_repo_factory():
        repository = original_repo_factory()

        class IpcDatasetRepository:
            def get_dataset(self, identifier):
                dataset = repository.get_dataset(identifier)
                if dataset is not None:
                    dataset["extension"] = extension
                return dataset

        return IpcDatasetRepository()

    def bounded_page_reader(path, **kwargs):
        observed.append((path, kwargs))
        values = {
            column["name"]: [None, None]
            for column in uploaded["profile"]["columns"]
        }
        values["OrderID"] = [1003, 1004]
        values["Region"] = ["East", "South"]
        return pd.DataFrame(values), int(uploaded["row_count"])

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("IPC/Feather preview and plain records must use bounded batches.")

    monkeypatch.setattr("app.web.repo", ipc_repo_factory)
    monkeypatch.setattr("app.web.read_ipc_page", bounded_page_reader)
    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)

    preview = client.get(f"/api/v1/datasets/{dataset_id}/preview?offset=2&limit=2")
    assert preview.status_code == 200
    preview_payload = preview.get_json()
    records = client.get(f"/api/v1/datasets/{dataset_id}/records?offset=2&limit=2")
    assert records.status_code == 200
    records_payload = records.get_json()
    assert records_payload["rows"] == preview_payload["rows"]
    assert records_payload["total_rows"] == preview_payload["total_rows"]
    assert len(observed) == 2



def test_jsonl_preview_and_unfiltered_records_use_bounded_page_reader(
    web_app, monkeypatch
):
    import pandas as pd

    client = web_app.test_client()
    response = client.post(
        "/api/v1/datasets/upload",
        data={
            "file": (
                io.BytesIO(
                    b'{"label":"10","amount":10}\n'
                    b'{"label":"2","amount":2}\n'
                    b'{"label":"1","amount":1}\n'
                    b'{"label":"20","amount":20}\n'
                ),
                "amounts.jsonl",
            )
        },
        content_type="multipart/form-data",
        headers=csrf_headers(client),
    )
    assert response.status_code == 201, response.get_json()
    dataset = response.get_json()["dataset"]
    assert dataset["extension"] in {"jsonl", "ndjson"}

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("JSONL preview and records must use the bounded page reader.")

    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)
    preview = client.get(
        f"/api/v1/datasets/{dataset['id']}/preview?offset=1&limit=2"
    )
    assert preview.status_code == 200, preview.get_json()
    records = client.get(
        f"/api/v1/datasets/{dataset['id']}/records?offset=1&limit=2"
    )
    assert records.status_code == 200, records.get_json()
    assert records.get_json()["rows"] == preview.get_json()["rows"]
    assert records.get_json()["total_rows"] == 4



@pytest.mark.parametrize("wrapped", [False, True])
def test_json_preview_and_unfiltered_records_use_bounded_page_reader(
    web_app, monkeypatch, wrapped
):
    client = web_app.test_client()
    payload = (
        b'{"metadata":{"source":"demo"},"data":'
        b'[{"name":"A","amount":1},{"name":"B","amount":2},{"name":"C","amount":3}]}'
        if wrapped
        else b'[{"name":"A","amount":1},{"name":"B","amount":2},{"name":"C","amount":3}]'
    )
    response = client.post(
        "/api/v1/datasets/upload",
        data={
            "file": (
                io.BytesIO(payload),
                "wrapped.json" if wrapped else "records.json",
            )
        },
        content_type="multipart/form-data",
        headers=csrf_headers(client),
    )
    assert response.status_code == 201, response.get_json()
    dataset = response.get_json()["dataset"]
    assert dataset["extension"] == "json"

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("JSON page endpoints must not load the full DataFrame.")

    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)
    preview = client.get(
        f"/api/v1/datasets/{dataset['id']}/preview?offset=1&limit=1"
    )
    assert preview.status_code == 200, preview.get_json()
    records = client.get(
        f"/api/v1/datasets/{dataset['id']}/records?offset=1&limit=1"
    )
    assert records.status_code == 200, records.get_json()
    assert records.get_json()["rows"] == preview.get_json()["rows"]
    assert records.get_json()["total_rows"] == 3



def test_xlsx_preview_and_unfiltered_records_use_bounded_page_reader(
    web_app, monkeypatch
):
    from openpyxl import Workbook

    client = web_app.test_client()
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["customer", "amount"])
    sheet.append(["A", 10])
    sheet.append(["B", 20])
    sheet.append(["C", 30])
    buffer = io.BytesIO()
    workbook.save(buffer)
    workbook.close()
    buffer.seek(0)
    response = client.post(
        "/api/v1/datasets/upload",
        data={"file": (buffer, "sales.xlsx")},
        content_type="multipart/form-data",
        headers=csrf_headers(client),
    )
    assert response.status_code == 201, response.get_json()
    dataset = response.get_json()["dataset"]

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("XLSX preview and records must use the bounded page reader.")

    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)
    preview = client.get(
        f"/api/v1/datasets/{dataset['id']}/preview?offset=1&limit=1"
    )
    assert preview.status_code == 200, preview.get_json()
    records = client.get(
        f"/api/v1/datasets/{dataset['id']}/records?offset=1&limit=1"
    )
    assert records.status_code == 200, records.get_json()
    assert records.get_json()["rows"] == preview.get_json()["rows"]
    assert records.get_json()["total_rows"] == 3



@pytest.mark.parametrize("extension,reader_name", [
    ("parquet", "read_parquet_page"),
    ("arrow", "read_ipc_page"),
])
def test_columnar_records_apply_search_and_filters_with_bounded_pages(
    web_app, monkeypatch, extension, reader_name
):
    import pandas as pd
    from urllib.parse import urlencode

    client = web_app.test_client()
    dataset = upload_sales(client)
    dataset_id = dataset["id"]
    original_repo_factory = __import__("app.web", fromlist=["repo"]).repo
    observed = []

    def columnar_repo_factory():
        repository = original_repo_factory()

        class ColumnarRepository:
            def get_dataset(self, identifier):
                item = repository.get_dataset(identifier)
                if item is not None:
                    item["extension"] = extension
                return item

        return ColumnarRepository()

    def bounded_reader(path, **kwargs):
        observed.append(kwargs)
        frame = pd.DataFrame({
            "Region": ["East", "West", "East", "North"],
            "Amount": [10, 20, 30, 40],
        })
        filtered = kwargs["transform"](frame)
        start = kwargs["offset"]
        limit = kwargs["limit"]
        return filtered.iloc[start:start + limit].copy(), len(filtered)

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("Columnar search/filter should use bounded record batches.")

    monkeypatch.setattr("app.web.repo", columnar_repo_factory)
    monkeypatch.setattr(f"app.web.{reader_name}", bounded_reader)
    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)

    filters = json.dumps([
        {"column": "Amount", "operator": "gt", "value": 10}
    ])
    query = urlencode({"q": "East", "filters": filters, "offset": 0, "limit": 5})
    response = client.get(f"/api/v1/datasets/{dataset_id}/records?{query}")
    assert response.status_code == 200, response.get_json()
    payload = response.get_json()
    assert [row["Region"] for row in payload["rows"]] == ["East"]
    assert [row["Amount"] for row in payload["rows"]] == [30]
    assert payload["total_rows"] == 1
    assert len(observed) == 1



@pytest.mark.parametrize("extension,filename", [
    ("json", "regions.json"),
    ("jsonl", "regions.jsonl"),
])
def test_json_records_search_and_supported_filters_use_bounded_page_reader(
    web_app, monkeypatch, extension, filename
):
    from urllib.parse import urlencode

    client = web_app.test_client()
    rows = [
        {"region": "East", "amount": 5},
        {"region": "East", "amount": 20},
        {"region": "East", "amount": 30},
        {"region": "North", "amount": 40},
    ]
    if extension == "json":
        payload = json.dumps(rows).encode("utf-8")
    else:
        payload = "".join(json.dumps(row) + "\n" for row in rows).encode("utf-8")
    uploaded = client.post(
        "/api/v1/datasets/upload",
        data={"file": (io.BytesIO(payload), filename)},
        content_type="multipart/form-data",
        headers=csrf_headers(client),
    )
    assert uploaded.status_code == 201, uploaded.get_json()
    dataset = uploaded.get_json()["dataset"]

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("JSON/JSONL search and filters must use bounded page readers.")

    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)
    filters = json.dumps([
        {"column": "amount", "operator": "gt", "value": 10}
    ])
    query = urlencode({"q": "East", "filters": filters, "offset": 1, "limit": 1})
    response = client.get(f"/api/v1/datasets/{dataset['id']}/records?{query}")
    assert response.status_code == 200, response.get_json()
    result = response.get_json()
    assert result["rows"] == [{"region": "East", "amount": 30}]
    assert result["total_rows"] == 2

def test_xlsx_data_explorer_search_and_filters_use_bounded_reader(
    web_app, monkeypatch
):
    from openpyxl import Workbook
    from urllib.parse import urlencode

    client = web_app.test_client()
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["region", "amount"])
    sheet.append(["East", 5])
    sheet.append(["East", 20])
    sheet.append(["East", 30])
    sheet.append(["North", 40])
    buffer = io.BytesIO()
    workbook.save(buffer)
    workbook.close()
    buffer.seek(0)

    uploaded = client.post(
        "/api/v1/datasets/upload",
        data={"file": (buffer, "regions.xlsx")},
        content_type="multipart/form-data",
        headers=csrf_headers(client),
    )
    assert uploaded.status_code == 201, uploaded.get_json()
    dataset = uploaded.get_json()["dataset"]
    assert dataset["extension"] == "xlsx"

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("Filtered XLSX records must use read-only bounded iteration.")

    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)
    filters = json.dumps([
        {"column": "amount", "operator": "gt", "value": 10}
    ])
    query = urlencode({
        "q": "East",
        "filters": filters,
        "offset": 1,
        "limit": 1,
    })
    response = client.get(
        f"/api/v1/datasets/{dataset['id']}/records?{query}"
    )
    assert response.status_code == 200, response.get_json()
    result = response.get_json()
    assert result["rows"] == [{"region": "East", "amount": 30}]
    assert result["total_rows"] == 2
    assert result["offset"] == 1
    assert result["limit"] == 1

@pytest.mark.parametrize(
    "extension,filename",
    [("json", "sorted-regions.json"), ("jsonl", "sorted-regions.jsonl")],
)
def test_json_and_jsonl_sorted_records_use_disk_backed_pages(
    web_app, monkeypatch, extension, filename
):
    from urllib.parse import urlencode

    client = web_app.test_client()
    rows = [
        {"region": "East", "amount": 5},
        {"region": "North", "amount": 20},
        {"region": "East", "amount": 30},
        {"region": "South", "amount": 10},
    ]
    if extension == "json":
        payload = json.dumps(rows).encode("utf-8")
    else:
        payload = "".join(json.dumps(row) + "\n" for row in rows).encode("utf-8")
    uploaded = client.post(
        "/api/v1/datasets/upload",
        data={"file": (io.BytesIO(payload), filename)},
        content_type="multipart/form-data",
        headers=csrf_headers(client),
    )
    assert uploaded.status_code == 201, uploaded.get_json()
    dataset = uploaded.get_json()["dataset"]

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("JSON/JSONL global sorting must use disk-backed bounded readers.")

    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)
    filters = json.dumps([
        {"column": "amount", "operator": "gt", "value": 10}
    ])
    query = urlencode({
        "filters": filters,
        "sort_by": "amount",
        "sort_dir": "asc",
        "offset": 1,
        "limit": 1,
    })
    response = client.get(
        f"/api/v1/datasets/{dataset['id']}/records?{query}"
    )
    assert response.status_code == 200, response.get_json()
    result = response.get_json()
    assert result["rows"] == [{"region": "East", "amount": 30}]
    assert result["total_rows"] == 2
    assert result["offset"] == 1
    assert result["limit"] == 1

@pytest.mark.parametrize(
    "extension,filename",
    [("json", "sorted-export-regions.json"), ("jsonl", "sorted-export-regions.jsonl")],
)
def test_json_and_jsonl_sorted_export_streams_with_bounded_spools(
    web_app, monkeypatch, extension, filename
):
    import csv
    from urllib.parse import urlencode

    client = web_app.test_client()
    rows = [
        {"region": "East", "amount": 5},
        {"region": "North", "amount": 20},
        {"region": "East", "amount": 30},
        {"region": "East", "amount": 20},
    ]
    if extension == "json":
        payload = json.dumps(rows).encode("utf-8")
    else:
        payload = "".join(json.dumps(row) + "\n" for row in rows).encode("utf-8")
    uploaded = client.post(
        "/api/v1/datasets/upload",
        data={"file": (io.BytesIO(payload), filename)},
        content_type="multipart/form-data",
        headers=csrf_headers(client),
    )
    assert uploaded.status_code == 201, uploaded.get_json()
    dataset = uploaded.get_json()["dataset"]

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("Sorted JSON/JSONL exports must use disk-backed bounded readers.")

    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)
    filters = json.dumps([
        {"column": "amount", "operator": "gt", "value": 10}
    ])
    query = urlencode({
        "q": "East",
        "filters": filters,
        "sort_by": "amount",
        "sort_dir": "asc",
    })
    response = client.get(
        f"/api/v1/datasets/{dataset['id']}/export?{query}"
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.mimetype == "text/csv"
    table = list(csv.reader(io.StringIO(response.get_data(as_text=True).lstrip("\ufeff"))))
    assert table[0] == ["region", "amount"]
    assert [row[1] for row in table[1:]] == ["20", "30"]
    response.close()

@pytest.mark.parametrize("extension", ["parquet", "arrow"])
def test_columnar_sorted_records_use_disk_backed_page_reader(
    web_app, monkeypatch, extension
):
    import pandas as pd
    from pathlib import Path
    from urllib.parse import urlencode

    client = web_app.test_client()
    dataset = upload_sales(client)
    dataset_id = dataset["id"]
    sample_path = Path(__file__).resolve().parents[2] / "examples" / "sales_demo.csv"
    source_frame = pd.read_csv(sample_path)
    original_repo_factory = __import__("app.web", fromlist=["repo"]).repo

    def columnar_repo_factory():
        repository = original_repo_factory()

        class ColumnarRepository:
            def get_dataset(self, identifier):
                item = repository.get_dataset(identifier)
                if item is not None:
                    item["extension"] = extension
                return item

        return ColumnarRepository()

    def bounded_columnar_frames(path, selected_extension, **kwargs):
        assert selected_extension == extension
        assert kwargs["columns"] == list(source_frame.columns)
        yield source_frame.iloc[:20].copy()
        yield source_frame.iloc[20:].copy()

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("Sorted columnar records must not load a full DataFrame.")

    monkeypatch.setattr("app.web.repo", columnar_repo_factory)
    monkeypatch.setattr("app.web.iter_columnar_frames", bounded_columnar_frames)
    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)

    filters = json.dumps([
        {"column": "Amount", "operator": "gt", "value": 30}
    ])
    query = urlencode({
        "filters": filters,
        "sort_by": "Amount",
        "sort_dir": "asc",
        "offset": 2,
        "limit": 3,
    })
    response = client.get(f"/api/v1/datasets/{dataset_id}/records?{query}")
    assert response.status_code == 200, response.get_json()
    payload = response.get_json()
    expected = (
        source_frame.loc[source_frame["Amount"] > 30]
        .sort_values("Amount", ascending=True, kind="mergesort")
        .iloc[2:5]
    )
    assert payload["total_rows"] == int((source_frame["Amount"] > 30).sum())
    assert [row["Amount"] for row in payload["rows"]] == expected["Amount"].tolist()
    assert payload["offset"] == 2
    assert payload["limit"] == 3

@pytest.mark.parametrize("extension", ["parquet", "arrow"])
def test_columnar_sorted_export_streams_with_bounded_disk_spools(
    web_app, monkeypatch, extension
):
    import csv
    import pandas as pd
    from pathlib import Path
    from urllib.parse import urlencode

    client = web_app.test_client()
    dataset = upload_sales(client)
    dataset_id = dataset["id"]
    sample_path = Path(__file__).resolve().parents[2] / "examples" / "sales_demo.csv"
    source_frame = pd.read_csv(sample_path)
    original_repo_factory = __import__("app.web", fromlist=["repo"]).repo

    def columnar_repo_factory():
        repository = original_repo_factory()

        class ColumnarRepository:
            def get_dataset(self, identifier):
                item = repository.get_dataset(identifier)
                if item is not None:
                    item["extension"] = extension
                return item

        return ColumnarRepository()

    def bounded_columnar_frames(path, selected_extension, **kwargs):
        assert selected_extension == extension
        yield source_frame.iloc[:20].copy()
        yield source_frame.iloc[20:].copy()

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("Sorted columnar exports must use disk-backed bounded readers.")

    monkeypatch.setattr("app.web.repo", columnar_repo_factory)
    monkeypatch.setattr("app.web.iter_columnar_frames", bounded_columnar_frames)
    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)

    filters = json.dumps([
        {"column": "Amount", "operator": "gt", "value": 30}
    ])
    query = urlencode({
        "filters": filters,
        "sort_by": "Amount",
        "sort_dir": "asc",
    })
    response = client.get(f"/api/v1/datasets/{dataset_id}/export?{query}")
    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.mimetype == "text/csv"
    text_data = response.get_data(as_text=True)
    assert text_data.startswith("\ufeff")
    table = list(csv.reader(io.StringIO(text_data.lstrip("\ufeff"))))
    amount_index = table[0].index("Amount")
    actual = [float(row[amount_index]) for row in table[1:]]
    expected = (
        source_frame.loc[source_frame["Amount"] > 30, "Amount"]
        .sort_values(kind="mergesort")
        .astype(float)
        .tolist()
    )
    assert actual == expected
    response.close()

def test_xlsx_sorted_records_and_export_use_bounded_disk_readers(
    web_app, monkeypatch
):
    import csv
    import pandas as pd
    from openpyxl import Workbook
    from urllib.parse import urlencode

    client = web_app.test_client()
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["region", "amount"])
    sheet.append(["East", 5])
    sheet.append(["East", 20])
    sheet.append(["North", 30])
    sheet.append(["East", 40])
    buffer = io.BytesIO()
    workbook.save(buffer)
    workbook.close()
    buffer.seek(0)
    uploaded = client.post(
        "/api/v1/datasets/upload",
        data={"file": (buffer, "sorted-regions.xlsx")},
        content_type="multipart/form-data",
        headers=csrf_headers(client),
    )
    assert uploaded.status_code == 201, uploaded.get_json()
    dataset = uploaded.get_json()["dataset"]
    source_frame = pd.DataFrame({
        "region": ["East", "East", "North", "East"],
        "amount": [5, 20, 30, 40],
    })

    def bounded_excel_frames(path, extension, **kwargs):
        assert extension == "xlsx"
        assert kwargs["columns"] == ["region", "amount"]
        yield source_frame.iloc[:2].copy()
        yield source_frame.iloc[2:].copy()

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("Sorted Excel operations must use bounded read-only batches.")

    monkeypatch.setattr("app.web.iter_excel_frames", bounded_excel_frames)
    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)
    filters = json.dumps([
        {"column": "amount", "operator": "gt", "value": 10}
    ])
    query = urlencode({
        "filters": filters,
        "sort_by": "amount",
        "sort_dir": "asc",
        "offset": 1,
        "limit": 1,
    })
    page = client.get(f"/api/v1/datasets/{dataset['id']}/records?{query}")
    assert page.status_code == 200, page.get_json()
    assert page.get_json()["total_rows"] == 3
    assert page.get_json()["rows"] == [{"region": "North", "amount": 30}]

    export_query = urlencode({
        "filters": filters,
        "sort_by": "amount",
        "sort_dir": "asc",
    })
    exported = client.get(
        f"/api/v1/datasets/{dataset['id']}/export?{export_query}"
    )
    assert exported.status_code == 200, exported.get_data(as_text=True)
    table = list(csv.reader(io.StringIO(exported.get_data(as_text=True).lstrip("\ufeff"))))
    assert table[0] == ["region", "amount"]
    assert [int(row[1]) for row in table[1:]] == [20, 30, 40]
    page.close()
    exported.close()

@pytest.mark.parametrize("extension", ["json", "jsonl", "xlsx"])
def test_non_sorted_json_and_excel_exports_stream_bounded_filtered_rows(
    web_app, monkeypatch, extension
):
    import csv
    from openpyxl import Workbook
    from urllib.parse import urlencode

    client = web_app.test_client()
    rows = [
        {"Region": "East", "Amount": 5},
        {"Region": "East", "Amount": 20},
        {"Region": "East", "Amount": 30},
        {"Region": "North", "Amount": 40},
    ]
    if extension in {"json", "jsonl"}:
        payload = (
            json.dumps(rows).encode("utf-8")
            if extension == "json"
            else "".join(json.dumps(row) + "\n" for row in rows).encode("utf-8")
        )
        uploaded = client.post(
            "/api/v1/datasets/upload",
            data={"file": (io.BytesIO(payload), f"bounded.{extension}")},
            content_type="multipart/form-data",
            headers=csrf_headers(client),
        )
    else:
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(["Region", "Amount"])
        for row in rows:
            sheet.append([row["Region"], row["Amount"]])
        buffer = io.BytesIO()
        workbook.save(buffer)
        workbook.close()
        buffer.seek(0)
        uploaded = client.post(
            "/api/v1/datasets/upload",
            data={"file": (buffer, "bounded.xlsx")},
            content_type="multipart/form-data",
            headers=csrf_headers(client),
        )
    assert uploaded.status_code == 201, uploaded.get_json()
    dataset = uploaded.get_json()["dataset"]

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("Filtered non-sorted export must not load a full DataFrame.")

    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)
    filters = json.dumps([
        {"column": "Amount", "operator": "gt", "value": 10}
    ])
    query = urlencode({"q": "East", "filters": filters})
    response = client.get(
        f"/api/v1/datasets/{dataset['id']}/export?{query}"
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    data = response.get_data(as_text=True)
    assert data.startswith("\ufeff")
    assert data.count("\ufeff") == 1
    table = list(csv.reader(io.StringIO(data.lstrip("\ufeff"))))
    assert table[0] == ["Region", "Amount"]
    assert [int(row[1]) for row in table[1:]] == [20, 30]
    response.close()


@pytest.mark.parametrize("extension", ["parquet", "arrow"])
def test_non_sorted_columnar_exports_stream_bounded_filtered_rows(
    web_app, monkeypatch, extension
):
    import csv
    import pandas as pd
    from pathlib import Path
    from urllib.parse import urlencode

    client = web_app.test_client()
    dataset = upload_sales(client)
    dataset_id = dataset["id"]
    sample_path = Path(__file__).resolve().parents[2] / "examples" / "sales_demo.csv"
    source_frame = pd.read_csv(sample_path)
    original_repo_factory = __import__("app.web", fromlist=["repo"]).repo

    def columnar_repo_factory():
        repository = original_repo_factory()

        class ColumnarRepository:
            def get_dataset(self, identifier):
                item = repository.get_dataset(identifier)
                if item is not None:
                    item["extension"] = extension
                return item

        return ColumnarRepository()

    def bounded_columnar_frames(path, selected_extension, **kwargs):
        assert selected_extension == extension
        yield source_frame.iloc[:20].copy()
        yield source_frame.iloc[20:].copy()

    def full_dataframe_reader_must_not_run(*args, **kwargs):
        raise AssertionError("Filtered non-sorted columnar export must not load a full DataFrame.")

    monkeypatch.setattr("app.web.repo", columnar_repo_factory)
    monkeypatch.setattr("app.web.iter_columnar_frames", bounded_columnar_frames)
    monkeypatch.setattr("app.web.read_dataset", full_dataframe_reader_must_not_run)
    filters = json.dumps([
        {"column": "Amount", "operator": "gt", "value": 30}
    ])
    query = urlencode({"q": "East", "filters": filters})
    response = client.get(f"/api/v1/datasets/{dataset_id}/export?{query}")
    assert response.status_code == 200, response.get_data(as_text=True)
    data = response.get_data(as_text=True)
    assert data.startswith("\ufeff")
    table = list(csv.reader(io.StringIO(data.lstrip("\ufeff"))))
    index = table[0].index("Amount")
    expected = source_frame.loc[
        source_frame["Amount"].gt(30)
        & source_frame.astype("string").apply(
            lambda column: column.str.contains("East", case=False, na=False, regex=False)
        ).any(axis=1),
        "Amount",
    ].tolist()
    assert [float(row[index]) for row in table[1:]] == [float(value) for value in expected]
    response.close()

def test_bounded_non_sorted_export_spool_is_removed_on_early_response_close(
    web_app, tmp_path, monkeypatch
):
    import pandas as pd
    from pathlib import Path
    from app.web import _bounded_frame_csv_response

    monkeypatch.setitem(web_app.config, "TEMP_FOLDER", str(tmp_path))
    with web_app.test_request_context("/"):
        response = _bounded_frame_csv_response(
            {"id": "early-close-export"},
            [pd.DataFrame({"customer": ["A", "B"], "amount": [10, 20]})],
            ["customer", "amount"],
            "",
            [],
        )
        spools = list(Path(tmp_path).glob("dataforge-bounded-export-*"))
        assert len(spools) == 1
        assert (spools[0] / "export.csv").is_file()
        response.close()
        assert not spools[0].exists()

def test_normalized_csv_chunk_writer_enforces_byte_cap_before_writing():
    import io
    import pandas as pd
    from app.data.readers import DatasetReadError
    from app.web import _write_bounded_frame_csv

    output = io.StringIO()
    frame = pd.DataFrame({"customer": ["A customer row that is too large"]})
    with pytest.raises(DatasetReadError, match="configured 8-byte temporary limit"):
        _write_bounded_frame_csv(
            output,
            frame,
            include_header=True,
            current_size=0,
            max_bytes=8,
            label="The normalized test file",
        )
    assert output.getvalue() == ""


def test_filtered_export_spool_rejects_oversized_chunk_and_cleans_up(
    web_app, tmp_path, monkeypatch
):
    import pandas as pd
    from app.data.readers import DatasetReadError
    from app.web import _bounded_frame_csv_response

    monkeypatch.setitem(web_app.config, "TEMP_FOLDER", str(tmp_path))
    monkeypatch.setitem(web_app.config, "MAX_SORTED_EXPORT_SPOOL_BYTES", 8)
    with web_app.test_request_context("/"):
        with pytest.raises(DatasetReadError, match="would exceed the configured 8-byte"):
            _bounded_frame_csv_response(
                {"id": "spool-limit-export"},
                [pd.DataFrame({"customer": ["A customer row that is too large"]})],
                ["customer"],
                "",
                [],
            )
    assert list(tmp_path.glob("dataforge-bounded-export-*")) == []
