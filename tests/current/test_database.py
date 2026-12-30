import gc
import sqlite3
import warnings

import pytest

from app.database import (\n    PublicGuestRateLimitError,\n    ensure_public_guest,\n    init_db,\n    mark_interrupted_jobs,\n)
from app.repositories import Repository


def test_dataset_run_report_and_job_persist(tmp_path):
    database = tmp_path / "dataforge.sqlite3"
    init_db(database)
    repo = Repository(database)
    dataset = {
        "id": "d1", "filename": "sales.csv", "stored_name": "d1.csv", "extension": "csv",
        "file_size": 10, "sha256": "abc", "row_count": 2, "column_count": 1,
        "created_at": "2026-01-01T00:00:00+00:00", "profile": {"row_count": 2, "columns": []},
    }
    repo.create_dataset(dataset)
    assert repo.get_dataset("d1")["profile"]["row_count"] == 2
    job = {"id":"j1", "dataset_id":"d1", "status":"queued", "progress":0, "stage":"queued", "config":{}, "created_at":"2026-01-01T00:00:00+00:00", "updated_at":"2026-01-01T00:00:00+00:00"}
    repo.create_job(job)
    assert repo.get_job("j1")["status"] == "queued"
    repo.save_run({"id":"r1", "dataset_id":"d1", "job_id":"j1", "analysis_mode":"automatic", "config":{}, "result":{"summary":{"analysed_rows":2}}, "created_at":"2026-01-01T00:00:00+00:00"})
    repo.save_report({"id":"r1", "run_id":"r1", "dataset_id":"d1", "title":"Sales report", "html_path":"report.html", "pdf_path":"report.pdf", "xlsx_path":"report.xlsx", "created_at":"2026-01-01T00:00:00+00:00"})
    assert repo.get_run("r1")["result"]["summary"]["analysed_rows"] == 2
    assert repo.get_report_by_run("r1")["title"] == "Sales report"


def test_restart_marks_inflight_jobs_failed(tmp_path):
    database = tmp_path / "dataforge.sqlite3"
    init_db(database)
    repo = Repository(database)
    repo.create_dataset({"id":"d1", "filename":"s.csv", "stored_name":"d.csv", "extension":"csv", "file_size":1, "sha256":"x", "row_count":1, "column_count":1, "created_at":"now", "profile":{}})
    repo.create_job({"id":"j1", "dataset_id":"d1", "status":"running", "progress":20, "stage":"analysis", "config":{}, "created_at":"now", "updated_at":"now"})
    mark_interrupted_jobs(database)
    job = repo.get_job("j1")
    assert job["status"] == "failed"
    assert job["stage"] == "interrupted"
    assert job["finished_at"]


def test_restart_marks_running_jobs_failed_but_preserves_queued_jobs(tmp_path):
    database = tmp_path / "queued-recovery.sqlite3"
    init_db(database)
    repo = Repository(database)
    repo.create_dataset({
        "id": "d1", "filename": "s.csv", "stored_name": "d.csv",
        "extension": "csv", "file_size": 1, "sha256": "x",
        "row_count": 1, "column_count": 1, "created_at": "now", "profile": {},
    })
    for job_id, status in (("queued-job", "queued"), ("running-job", "running")):
        repo.create_job({
            "id": job_id, "dataset_id": "d1", "status": status,
            "progress": 20, "stage": status, "config": {},
            "created_at": "now", "updated_at": "now",
        })

    mark_interrupted_jobs(database)

    queued = repo.get_job("queued-job")
    running = repo.get_job("running-job")
    assert queued["status"] == "queued"
    assert running["status"] == "failed"
    assert running["stage"] == "interrupted"
    assert running["finished_at"]


def test_deleting_analysis_run_cascades_report_metadata_only(tmp_path):
    database = tmp_path / "dataforge.sqlite3"
    init_db(database)
    repo = Repository(database)
    repo.create_dataset({"id":"d1", "filename":"s.csv", "stored_name":"d.csv", "extension":"csv", "file_size":1, "sha256":"x", "row_count":1, "column_count":1, "created_at":"now", "profile":{}})
    repo.save_run({"id":"r1", "dataset_id":"d1", "analysis_mode":"custom", "config":{}, "result":{}, "created_at":"now"})
    repo.save_report({"id":"r1", "run_id":"r1", "dataset_id":"d1", "title":"Report", "created_at":"now"})
    assert repo.delete_run("r1") is True
    assert repo.get_run("r1") is None
    assert repo.get_report_by_run("r1") is None
    assert repo.get_dataset("d1") is not None


def test_json_safe_handles_pandas_na_and_nat():
    import pandas as pd
    from app.utils import json_safe

    assert json_safe(pd.NA) is None
    assert json_safe(pd.NaT) is None
    assert json_safe({"missing": pd.NA}) == {"missing": None}



def test_init_db_closes_connections_on_success_and_failure(tmp_path, monkeypatch):
    import app.database as database_module

    success_path = tmp_path / "success.sqlite3"
    failure_path = tmp_path / "failure.sqlite3"

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", ResourceWarning)
        database_module.init_db(success_path)

        monkeypatch.setattr(database_module, "SCHEMA", "THIS IS NOT VALID SQL;")
        with pytest.raises(sqlite3.Error):
            database_module.init_db(failure_path)

        gc.collect()

    leaked = [
        str(item.message)
        for item in caught
        if issubclass(item.category, ResourceWarning)
        and "unclosed database" in str(item.message).lower()
    ]
    assert not leaked, leaked


def test_dataset_listing_pages_are_bounded_and_counted_consistently(tmp_path):
    database = tmp_path / "dataforge.sqlite3"
    init_db(database)
    repo = Repository(database)

    for index in range(6):
        repo.create_dataset({
            "id": f"{index + 1:032x}",
            "filename": f"dataset-{index}.csv",
            "stored_name": f"{index}.csv",
            "extension": "csv",
            "file_size": 10,
            "sha256": "test",
            "row_count": 1,
            "column_count": 1,
            "created_at": f"2026-12-14T00:00:{index:02d}+00:00",
            "profile": {"columns": [], "column_roles": {}},
        })

    first = repo.list_datasets_page(page=1, per_page=2)
    second = repo.list_datasets_page(page=2, per_page=2)
    final = repo.list_datasets_page(page=99, per_page=2)

    assert len(first["items"]) == 2
    assert first["total"] == 6
    assert first["total_pages"] == 3
    assert first["has_next"] is True
    assert first["has_previous"] is False
    assert second["page"] == 2
    assert len(second["items"]) == 2
    assert second["has_previous"] is True
    assert second["has_next"] is True
    assert final["page"] == 3
    assert len(final["items"]) == 2
    assert repo.list_datasets(limit=2, offset=2) == second["items"]

    with pytest.raises(ValueError, match="between 1 and 100"):
        repo.list_datasets_page(page=1, per_page=101)
    with pytest.raises(ValueError, match="positive integer"):
        repo.list_datasets_page(page=0, per_page=25)


def test_public_guest_creation_is_rate_limited_per_ip(tmp_path):
    database = tmp_path / "guest-limit.sqlite3"
    init_db(database)

    first = "guest_" + "a" * 32
    second = "guest_" + "b" * 32
    assert ensure_public_guest(database, first, remote_addr="203.0.113.10", max_per_hour=1) == first
    # Reusing an existing signed-session identity does not consume another slot.
    assert ensure_public_guest(database, first, remote_addr="203.0.113.10", max_per_hour=1) == first

    with pytest.raises(PublicGuestRateLimitError):
        ensure_public_guest(database, second, remote_addr="203.0.113.10", max_per_hour=1)


def test_public_guest_creation_limit_is_separate_per_ip(tmp_path):
    database = tmp_path / "guest-ip-limit.sqlite3"
    init_db(database)

    first = "guest_" + "c" * 32
    second = "guest_" + "d" * 32
    ensure_public_guest(database, first, remote_addr="203.0.113.11", max_per_hour=1)
    assert ensure_public_guest(database, second, remote_addr="203.0.113.12", max_per_hour=1) == second
