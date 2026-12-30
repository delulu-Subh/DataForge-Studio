import gc
import sqlite3
import warnings
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import uuid

import pytest

from app.database import (
    PublicApiRateLimitError,
    PublicGuestRateLimitError,
    check_public_api_rate_limit,
    ensure_public_guest,
    init_db,
    mark_interrupted_jobs,
)
from app.repositories import Repository, WorkspaceQuotaExceeded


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


def test_public_api_rate_limit_is_per_ip_and_windowed(tmp_path):
    database = tmp_path / "public-api-limit.sqlite3"
    init_db(database)

    assert check_public_api_rate_limit(database, "203.0.113.20", 2) is True
    assert check_public_api_rate_limit(database, "203.0.113.20", 2) is True
    with pytest.raises(PublicApiRateLimitError):
        check_public_api_rate_limit(database, "203.0.113.20", 2)

    # A different IP receives an independent budget.
    assert check_public_api_rate_limit(database, "203.0.113.21", 2) is True


def test_dataset_count_and_storage_quotas_are_transactional(tmp_path):
    database = tmp_path / "workspace-quota.sqlite3"
    init_db(database)
    repo = Repository(database, owner_id="guest_owner")

    def record(dataset_id, file_size):
        return {
            "id": dataset_id, "filename": f"{dataset_id}.csv",
            "stored_name": f"{dataset_id}.csv", "extension": "csv",
            "file_size": file_size, "sha256": "hash", "row_count": 1,
            "column_count": 1, "created_at": "2026-01-01T00:00:00+00:00",
            "profile": {"row_count": 1, "columns": []},
        }

    # Create the principal required by the ownership FK.
    from app.database import connect
    with connect(database) as connection:
        connection.execute(
            "INSERT INTO users(id,email,created_at) VALUES(?,?,?)",
            ("guest_owner", "guest-owner@example.invalid", "now"),
        )

    repo.create_dataset(record("d1", 40), max_datasets=2, max_storage_bytes=100)
    repo.create_dataset(record("d2", 50), max_datasets=2, max_storage_bytes=100)

    with pytest.raises(WorkspaceQuotaExceeded, match="limited to 2 datasets"):
        repo.create_dataset(record("d3", 1), max_datasets=2, max_storage_bytes=100)

    with pytest.raises(WorkspaceQuotaExceeded, match="storage limit"):
        Repository(database, owner_id="guest_owner").create_dataset(
            record("d3", 20), max_datasets=3, max_storage_bytes=100
        )


def test_saved_analysis_run_quota_is_checked_before_job_insert(tmp_path):
    database = tmp_path / "report-quota.sqlite3"
    init_db(database)
    from app.database import connect

    with connect(database) as connection:
        connection.execute(
            "INSERT INTO users(id,email,created_at) VALUES(?,?,?)",
            ("owner", "owner@example.invalid", "now"),
        )
        connection.execute(
            """INSERT INTO datasets
               (id,owner_id,filename,stored_name,extension,file_size,sha256,
                row_count,column_count,created_at,profile_json)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            ("d1", "owner", "data.csv", "d1.csv", "csv", 1, "hash",
             1, 1, "now", "{}"),
        )
        connection.execute(
            """INSERT INTO analysis_runs
               (id,dataset_id,owner_id,analysis_mode,config_json,result_json,created_at)
               VALUES(?,?,?,?,?,?,?)""",
            ("r1", "d1", "owner", "automatic", "{}", "{}", "now"),
        )

    repo = Repository(database)
    with pytest.raises(WorkspaceQuotaExceeded, match="saved or queued analysis reports"):
        repo.create_job(
            {
                "id": "job1", "dataset_id": "d1", "status": "queued",
                "progress": 0, "stage": "queued", "config": {},
                "created_at": "now", "updated_at": "now",
            },
            max_active_jobs=2,
            max_analysis_runs=1,
        )
    assert repo.get_job("job1") is None


def test_dataset_deletion_requests_cancellation_for_all_active_jobs(tmp_path):
    database = tmp_path / "delete-active-jobs.sqlite3"
    init_db(database)
    from app.database import connect

    with connect(database) as connection:
        connection.execute(
            "INSERT INTO users(id,email,created_at) VALUES(?,?,?)",
            ("owner", "owner@example.invalid", "now"),
        )
        connection.execute(
            """INSERT INTO datasets
               (id,owner_id,filename,stored_name,extension,file_size,sha256,
                row_count,column_count,created_at,profile_json)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            ("d1", "owner", "data.csv", "d1.csv", "csv", 1, "hash",
             1, 1, "now", "{}"),
        )

    repo = Repository(database, owner_id="owner")
    for job_id, status in (("queued", "queued"), ("running", "running")):
        repo.create_job({
            "id": job_id, "dataset_id": "d1", "status": status,
            "progress": 10, "stage": status, "config": {},
            "created_at": "now", "updated_at": "now",
        })

    result = repo.cancel_active_jobs_for_dataset("d1")
    assert result["queued_cancelled"] == ["queued"]
    assert result["running_cancelling"] == ["running"]
    assert repo.get_job("queued")["status"] == "cancelled"
    assert repo.get_job("running")["cancel_requested"] == 1


def test_dataset_delete_atomically_journals_upload_report_and_run_files(tmp_path):
    database = tmp_path / "deletion-journal.sqlite3"
    init_db(database)
    repo = Repository(database)
    from app.database import connect

    with connect(database) as connection:
        connection.execute(
            "INSERT INTO users(id,email,created_at) VALUES(?,?,?)",
            ("owner", "owner@example.invalid", "now"),
        )
    repo = Repository(database, owner_id="owner")
    repo.create_dataset({
        "id": "d1", "filename": "data.csv", "stored_name": "d1.csv",
        "extension": "csv", "file_size": 10, "sha256": "hash",
        "row_count": 1, "column_count": 1, "created_at": "now",
        "profile": {},
    })
    repo.save_run({
        "id": "a" * 32, "dataset_id": "d1", "analysis_mode": "automatic",
        "config": {}, "result": {}, "created_at": "now",
    })
    repo.save_report({
        "id": "a" * 32, "run_id": "a" * 32, "dataset_id": "d1",
        "title": "Report", "created_at": "now",
    })

    result = repo.delete_dataset_and_enqueue_cleanup("d1")
    assert result == {"deleted_analysis_runs": 1, "cleanup_items": 3}
    assert repo.get_dataset("d1") is None
    with connect(database) as connection:
        queued = connection.execute(
            "SELECT path_key,relative_path FROM pending_file_cleanup ORDER BY path_key"
        ).fetchall()
    assert {(row["path_key"], row["relative_path"]) for row in queued} == {
        ("uploads", "d1.csv"),
        ("reports", "a" * 32),
        ("runs", "a" * 32 + ".json"),
    }


def test_pending_file_cleanup_removes_only_files_under_configured_roots(tmp_path):
    from app.maintenance import process_pending_file_cleanup
    from app.database import connect

    database = tmp_path / "cleanup.sqlite3"
    init_db(database)
    roots = {
        "uploads": tmp_path / "uploads",
        "reports": tmp_path / "reports",
        "runs": tmp_path / "runs",
    }
    for root in roots.values():
        root.mkdir(parents=True)
    (roots["uploads"] / "d1.csv").write_text("x\\n1\\n", encoding="utf-8")
    report_dir = roots["reports"] / ("b" * 32)
    report_dir.mkdir()
    (report_dir / "report.pdf").write_bytes(b"pdf")
    (roots["runs"] / ("b" * 32 + ".json")).write_text("{}", encoding="utf-8")

    with connect(database) as connection:
        for path_key, relative_path in (
            ("uploads", "d1.csv"),
            ("reports", "b" * 32),
            ("runs", "b" * 32 + ".json"),
        ):
            connection.execute(
                """INSERT INTO pending_file_cleanup
                   (id,path_key,relative_path,created_at)
                   VALUES(?,?,?,?)""",
                (path_key + relative_path, path_key, relative_path, "now"),
            )

    result = process_pending_file_cleanup(database, roots)
    assert result == {"processed": 3, "removed": 3, "failed": 0}
    assert not (roots["uploads"] / "d1.csv").exists()
    assert not report_dir.exists()
    assert not (roots["runs"] / ("b" * 32 + ".json")).exists()
    with connect(database) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM pending_file_cleanup"
        ).fetchone()[0] == 0


def test_inactive_guest_expiry_queues_upload_and_report_cleanup(tmp_path):
    from datetime import datetime, timezone
    from app.maintenance import enqueue_inactive_public_guest_cleanup
    from app.database import connect

    database = tmp_path / "guest-retention.sqlite3"
    init_db(database)
    now = datetime(2026, 12, 30, tzinfo=timezone.utc)
    guest_id = "guest_" + "e" * 32
    run_id = "f" * 32

    with connect(database) as connection:
        connection.execute(
            """INSERT INTO users(id,email,auth_provider,role,created_at,last_seen_at)
               VALUES(?,?,'anonymous','member',?,?)""",
            (guest_id, "old-guest@example.invalid", "2026-10-01T00:00:00+00:00",
             "2026-10-01T00:00:00+00:00"),
        )
        connection.execute(
            """INSERT INTO datasets
               (id,owner_id,filename,stored_name,extension,file_size,sha256,
                row_count,column_count,created_at,profile_json)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            ("d1", guest_id, "data.csv", "d1.csv", "csv", 1, "hash",
             1, 1, "2026-10-01T00:00:00+00:00", "{}"),
        )
        connection.execute(
            """INSERT INTO analysis_runs
               (id,dataset_id,owner_id,analysis_mode,config_json,result_json,created_at)
               VALUES(?,?,?,?,?,?,?)""",
            (run_id, "d1", guest_id, "automatic", "{}", "{}",
             "2026-10-01T00:00:00+00:00"),
        )
        connection.execute(
            """INSERT INTO reports
               (id,run_id,dataset_id,owner_id,title,created_at)
               VALUES(?,?,?,?,?,?)""",
            (run_id, run_id, "d1", guest_id, "Old report",
             "2026-10-01T00:00:00+00:00"),
        )

    result = enqueue_inactive_public_guest_cleanup(
        database, retention_days=30, now=now
    )
    assert result == {
        "expired_workspaces": 1,
        "deferred_active_workspaces": 0,
        "cleanup_items_queued": 3,
    }
    with connect(database) as connection:
        assert connection.execute(
            "SELECT id FROM users WHERE id=?", (guest_id,)
        ).fetchone() is None
        queued = connection.execute(
            "SELECT path_key,relative_path FROM pending_file_cleanup"
        ).fetchall()
    assert {(row["path_key"], row["relative_path"]) for row in queued} == {
        ("uploads", "d1.csv"),
        ("reports", run_id),
        ("runs", run_id + ".json"),
    }


def test_inactive_guest_with_running_job_is_cancelled_then_deferred(tmp_path):
    from datetime import datetime, timezone
    from app.maintenance import enqueue_inactive_public_guest_cleanup
    from app.database import connect

    database = tmp_path / "guest-retention-active.sqlite3"
    init_db(database)
    now = datetime(2026, 12, 30, tzinfo=timezone.utc)
    guest_id = "guest_" + "9" * 32

    with connect(database) as connection:
        connection.execute(
            """INSERT INTO users(id,email,auth_provider,role,created_at,last_seen_at)
               VALUES(?,?,'anonymous','member',?,?)""",
            (guest_id, "active-old-guest@example.invalid",
             "2026-10-01T00:00:00+00:00", "2026-10-01T00:00:00+00:00"),
        )
        connection.execute(
            """INSERT INTO datasets
               (id,owner_id,filename,stored_name,extension,file_size,sha256,
                row_count,column_count,created_at,profile_json)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            ("d1", guest_id, "data.csv", "d1.csv", "csv", 1, "hash",
             1, 1, "2026-10-01T00:00:00+00:00", "{}"),
        )
        connection.execute(
            """INSERT INTO jobs
               (id,dataset_id,owner_id,status,config_json,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?)""",
            ("job1", "d1", guest_id, "running", "{}", "now", "now"),
        )

    result = enqueue_inactive_public_guest_cleanup(
        database, retention_days=30, now=now
    )
    assert result == {
        "expired_workspaces": 0,
        "deferred_active_workspaces": 1,
        "cleanup_items_queued": 0,
    }
    with connect(database) as connection:
        job = connection.execute("SELECT cancel_requested FROM jobs WHERE id='job1'").fetchone()
        guest = connection.execute("SELECT id FROM users WHERE id=?", (guest_id,)).fetchone()
    assert job["cancel_requested"] == 1
    assert guest is not None


def test_guest_last_seen_updates_at_a_throttled_interval(tmp_path):
    from datetime import datetime, timedelta, timezone
    from app.database import connect, ensure_public_guest

    database = tmp_path / "guest-last-seen.sqlite3"
    init_db(database)
    guest_id = "guest_" + "8" * 32
    ensure_public_guest(database, guest_id, remote_addr="203.0.113.30")
    with connect(database) as connection:
        original = connection.execute(
            "SELECT last_seen_at FROM users WHERE id=?", (guest_id,)
        ).fetchone()["last_seen_at"]
        old = (datetime.now(timezone.utc) - timedelta(minutes=16)).isoformat()
        connection.execute(
            "UPDATE users SET last_seen_at=? WHERE id=?", (old, guest_id)
        )

    ensure_public_guest(database, guest_id, remote_addr="203.0.113.30")
    with connect(database) as connection:
        refreshed = connection.execute(
            "SELECT last_seen_at FROM users WHERE id=?", (guest_id,)
        ).fetchone()["last_seen_at"]
    assert refreshed > old
    assert refreshed != original


def test_pending_analysis_job_reserves_anonymous_report_quota(tmp_path):
    database = tmp_path / "reserved-report-quota.sqlite3"
    init_db(database)
    from app.database import connect

    with connect(database) as connection:
        connection.execute(
            "INSERT INTO users(id,email,created_at) VALUES(?,?,?)",
            ("owner", "reserved-owner@example.invalid", "now"),
        )
        connection.execute(
            """INSERT INTO datasets
               (id,owner_id,filename,stored_name,extension,file_size,sha256,
                row_count,column_count,created_at,profile_json)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            ("d1", "owner", "data.csv", "d1.csv", "csv", 1, "hash",
             1, 1, "now", "{}"),
        )

    repo = Repository(database)
    repo.create_job({
        "id": "job1", "dataset_id": "d1", "status": "queued",
        "progress": 0, "stage": "queued", "config": {},
        "created_at": "now", "updated_at": "now",
    }, max_active_jobs=3, max_analysis_runs=1)

    with pytest.raises(WorkspaceQuotaExceeded, match="saved or queued analysis reports"):
        repo.create_job({
            "id": "job2", "dataset_id": "d1", "status": "queued",
            "progress": 0, "stage": "queued", "config": {},
            "created_at": "now", "updated_at": "now",
        }, max_active_jobs=3, max_analysis_runs=1)
    assert repo.get_job("job2") is None


def test_service_wide_storage_quota_spans_multiple_guest_workspaces(tmp_path):
    database = tmp_path / "global-storage-quota.sqlite3"
    init_db(database)
    from app.database import connect

    with connect(database) as connection:
        connection.execute(
            "INSERT INTO users(id,email,created_at) VALUES(?,?,?)",
            ("guest_a", "guest-a@example.invalid", "now"),
        )
        connection.execute(
            "INSERT INTO users(id,email,created_at) VALUES(?,?,?)",
            ("guest_b", "guest-b@example.invalid", "now"),
        )

    def record(dataset_id, owner_id, size):
        return {
            "id": dataset_id, "owner_id": owner_id,
            "filename": f"{dataset_id}.csv", "stored_name": f"{dataset_id}.csv",
            "extension": "csv", "file_size": size, "sha256": "hash",
            "row_count": 1, "column_count": 1, "created_at": "now",
            "profile": {},
        }

    Repository(database, owner_id="guest_a").create_dataset(
        record("d1", "guest_a", 60), max_total_storage_bytes=100
    )
    with pytest.raises(WorkspaceQuotaExceeded, match="service-wide"):
        Repository(database, owner_id="guest_b").create_dataset(
            record("d2", "guest_b", 50), max_total_storage_bytes=100
        )
    assert Repository(database, owner_id="guest_b").get_dataset("d2") is None


def test_service_wide_report_quota_reserves_jobs_across_guest_owners(tmp_path):
    database = tmp_path / "global-report-quota.sqlite3"
    init_db(database)
    from app.database import connect

    with connect(database) as connection:
        for owner in ("guest_a", "guest_b"):
            connection.execute(
                "INSERT INTO users(id,email,created_at) VALUES(?,?,?)",
                (owner, f"{owner}@example.invalid", "now"),
            )
            connection.execute(
                """INSERT INTO datasets
                   (id,owner_id,filename,stored_name,extension,file_size,sha256,
                    row_count,column_count,created_at,profile_json)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (f"d-{owner}", owner, "data.csv", f"{owner}.csv", "csv", 1,
                 "hash", 1, 1, "now", "{}"),
            )

    def job(job_id, dataset_id):
        return {
            "id": job_id, "dataset_id": dataset_id, "status": "queued",
            "progress": 0, "stage": "queued", "config": {},
            "created_at": "now", "updated_at": "now",
        }

    Repository(database, owner_id="guest_a").create_job(
        job("job-a", "d-guest_a"),
        max_active_jobs=5,
        max_total_analysis_runs=1,
    )
    with pytest.raises(WorkspaceQuotaExceeded, match="service-wide limit"):
        Repository(database, owner_id="guest_b").create_job(
            job("job-b", "d-guest_b"),
            max_active_jobs=5,
            max_total_analysis_runs=1,
        )
    assert Repository(database, owner_id="guest_b").get_job("job-b") is None



def test_concurrent_dataset_quota_reservations_never_exceed_guest_limits(tmp_path):
    database = tmp_path / "concurrent-guest-quota.sqlite3"
    init_db(database)
    from app.database import connect

    with connect(database) as connection:
        connection.execute(
            "INSERT INTO users(id,email,created_at) VALUES(?,?,?)",
            ("guest-owner", "guest-owner@example.invalid", "now"),
        )

    callers = 24
    limit = 4
    barrier = Barrier(callers)

    def upload_one(index):
        dataset_id = uuid.uuid4().hex
        record = {
            "id": dataset_id,
            "filename": f"{dataset_id}.csv",
            "stored_name": f"{dataset_id}.csv",
            "extension": "csv",
            "file_size": 10,
            "sha256": "test",
            "row_count": 1,
            "column_count": 1,
            "created_at": "now",
            "profile": {},
        }
        repository = Repository(database, owner_id="guest-owner")
        barrier.wait(timeout=15)
        try:
            repository.create_dataset(
                record,
                max_datasets=limit,
                max_storage_bytes=limit * 10,
            )
            return "accepted"
        except WorkspaceQuotaExceeded:
            return "rejected"

    with ThreadPoolExecutor(max_workers=callers) as pool:
        outcomes = list(pool.map(upload_one, range(callers)))

    assert outcomes.count("accepted") == limit
    assert outcomes.count("rejected") == callers - limit
    with connect(database) as connection:
        usage = connection.execute(
            "SELECT COUNT(*),SUM(file_size) FROM datasets WHERE owner_id=?",
            ("guest-owner",),
        ).fetchone()
    assert usage[0] == limit
    assert usage[1] == limit * 10


def test_concurrent_global_storage_quota_spans_guest_owners(tmp_path):
    database = tmp_path / "concurrent-global-storage.sqlite3"
    init_db(database)
    from app.database import connect

    owners = [f"guest-{index}" for index in range(8)]
    with connect(database) as connection:
        for owner in owners:
            connection.execute(
                "INSERT INTO users(id,email,created_at) VALUES(?,?,?)",
                (owner, f"{owner}@example.invalid", "now"),
            )

    callers = 24
    limit_bytes = 40
    barrier = Barrier(callers)

    def upload_one(index):
        owner = owners[index % len(owners)]
        dataset_id = uuid.uuid4().hex
        record = {
            "id": dataset_id,
            "filename": f"{dataset_id}.csv",
            "stored_name": f"{dataset_id}.csv",
            "extension": "csv",
            "file_size": 10,
            "sha256": "test",
            "row_count": 1,
            "column_count": 1,
            "created_at": "now",
            "profile": {},
        }
        repository = Repository(database, owner_id=owner)
        barrier.wait(timeout=15)
        try:
            repository.create_dataset(record, max_total_storage_bytes=limit_bytes)
            return "accepted"
        except WorkspaceQuotaExceeded:
            return "rejected"

    with ThreadPoolExecutor(max_workers=callers) as pool:
        outcomes = list(pool.map(upload_one, range(callers)))

    assert outcomes.count("accepted") == limit_bytes // 10
    assert outcomes.count("rejected") == callers - limit_bytes // 10
    with connect(database) as connection:
        total_bytes = connection.execute(
            "SELECT COALESCE(SUM(file_size),0) FROM datasets"
        ).fetchone()[0]
    assert total_bytes == limit_bytes


def test_concurrent_public_api_requests_never_exceed_ip_window_budget(tmp_path):
    database = tmp_path / "concurrent-public-api.sqlite3"
    init_db(database)
    callers = 24
    limit = 5
    barrier = Barrier(callers)

    def request_one(_index):
        barrier.wait(timeout=15)
        try:
            check_public_api_rate_limit(
                database,
                remote_addr="203.0.113.240",
                max_requests_per_minute=limit,
            )
            return "accepted"
        except PublicApiRateLimitError:
            return "rejected"

    with ThreadPoolExecutor(max_workers=callers) as pool:
        outcomes = list(pool.map(request_one, range(callers)))

    assert outcomes.count("accepted") == limit
    assert outcomes.count("rejected") == callers - limit


def test_concurrent_guest_creation_never_exceeds_per_ip_hourly_limit(tmp_path):
    database = tmp_path / "concurrent-guest-issuance.sqlite3"
    init_db(database)
    callers = 24
    limit = 4
    barrier = Barrier(callers)

    def create_one(index):
        guest_id = "guest_" + f"{index + 1:032x}"
        barrier.wait(timeout=15)
        try:
            ensure_public_guest(
                database,
                guest_id,
                remote_addr="203.0.113.241",
                max_per_hour=limit,
            )
            return "accepted"
        except PublicGuestRateLimitError:
            return "rejected"

    with ThreadPoolExecutor(max_workers=callers) as pool:
        outcomes = list(pool.map(create_one, range(callers)))

    assert outcomes.count("accepted") == limit
    assert outcomes.count("rejected") == callers - limit
    with sqlite3.connect(database) as connection:
        issued = connection.execute(
            "SELECT COUNT(*) FROM users WHERE auth_provider='anonymous'"
        ).fetchone()[0]
    assert issued == limit
