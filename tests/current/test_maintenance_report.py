from datetime import datetime, timedelta, timezone
import json
import sqlite3

from app.database import init_db
from scripts.dataforge_maintenance_report import collect_report, evaluate_thresholds


def _seed_database(path, now):
    init_db(path)
    anonymous_seen = (now - timedelta(days=45)).isoformat()
    account_seen = (now - timedelta(days=90)).isoformat()
    queued_at = (now - timedelta(hours=2)).isoformat()
    running_at = (now - timedelta(hours=3)).isoformat()
    failed_at = (now - timedelta(hours=10)).isoformat()
    cleanup_at = (now - timedelta(hours=48)).isoformat()

    with sqlite3.connect(path) as connection:
        connection.execute(
            "INSERT INTO users (id,email,auth_provider,is_active,created_at,last_seen_at) "
            "VALUES(?,?,?,?,?,?)",
            ("guest-old", "guest@example.invalid", "anonymous", 1, anonymous_seen, anonymous_seen),
        )
        connection.execute(
            "INSERT INTO users (id,email,auth_provider,is_active,created_at,last_seen_at) "
            "VALUES(?,?,?,?,?,?)",
            ("account-old", "account@example.invalid", "password", 1, account_seen, account_seen),
        )
        connection.execute(
            """INSERT INTO datasets
               (id,owner_id,filename,stored_name,extension,file_size,sha256,
                row_count,column_count,created_at,profile_json)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "dataset-1", "guest-old", "sample.csv", "sample.csv", "csv",
                12, "0" * 64, 2, 2, queued_at,
                json.dumps({"columns": []}),
            ),
        )
        for job_id, status, created_at, started_at, finished_at in (
            ("job-queued", "queued", queued_at, None, None),
            ("job-running", "running", running_at, running_at, None),
            ("job-failed", "failed", failed_at, failed_at, failed_at),
        ):
            connection.execute(
                """INSERT INTO jobs
                   (id,dataset_id,owner_id,status,progress,stage,config_json,error,
                    cancel_requested,started_at,finished_at,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    job_id, "dataset-1", "guest-old", status, 0, status,
                    "{}", None, 0, started_at, finished_at, created_at, created_at,
                ),
            )
        connection.execute(
            """INSERT INTO pending_file_cleanup
               (id,path_key,relative_path,created_at,attempts,last_error)
               VALUES(?,?,?,?,?,?)""",
            (
                "cleanup-1", "uploads", "orphan.csv", cleanup_at, 3,
                "Access denied while deleting orphan file.",
            ),
        )


def test_maintenance_report_counts_jobs_cleanup_and_guest_retention_candidates(tmp_path):
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    storage = tmp_path / "storage"
    database = storage / "database.sqlite3"
    uploads = storage / "uploads"
    reports = storage / "reports"
    runs = storage / "analysis_runs"
    logs = storage / "logs"
    for directory in (uploads, reports, runs, logs):
        directory.mkdir(parents=True, exist_ok=True)
    (uploads / "customer-data.csv").write_text("id,value\n1,2\n", encoding="utf-8")
    (reports / "report.html").write_text("<html>report</html>", encoding="utf-8")
    _seed_database(database, now)

    report = collect_report(
        database,
        storage,
        {
            "uploads": uploads,
            "reports": reports,
            "runs": runs,
            "logs": logs,
        },
        now=now,
        retention_days=30,
    )

    assert report["database"]["quick_check"] == "ok"
    assert report["jobs"]["queued"] == 1
    assert report["jobs"]["running"] == 1
    assert report["jobs"]["failed_last_24h"] == 1
    assert report["jobs"]["oldest_queued_hours"] == 2.0
    assert report["jobs"]["oldest_running_hours"] == 3.0
    assert report["filesystem_cleanup"]["pending"] == 1
    assert report["filesystem_cleanup"]["failed_attempt_items"] == 1
    assert report["filesystem_cleanup"]["max_attempts"] == 3
    assert report["filesystem_cleanup"]["oldest_pending_hours"] == 48.0
    assert report["filesystem_cleanup"]["by_root"] == {"uploads": 1}
    assert report["guest_retention"]["expired_candidates"] == 1
    assert report["storage"]["directories"]["uploads"]["files"] == 1
    assert report["storage"]["directories"]["reports"]["files"] == 1
    assert report["storage"]["bytes"] > 0


def test_maintenance_report_is_read_only_and_thresholds_are_explicit(tmp_path):
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    storage = tmp_path / "storage"
    storage.mkdir()
    database = storage / "database.sqlite3"
    _seed_database(database, now)
    before = database.stat().st_size

    report = collect_report(database, storage, {}, now=now, retention_days=30)
    alerts = evaluate_thresholds(
        report,
        max_pending_cleanups=0,
        max_failed_cleanup_items=0,
        max_oldest_cleanup_hours=1,
        max_queued_jobs=0,
        max_oldest_queued_hours=0.5,
        max_disk_used_percent=100,
    )

    assert len(alerts) >= 4
    assert database.stat().st_size == before
    # A read-only diagnostic must not consume the cleanup journal.
    with sqlite3.connect(database) as connection:
        pending = connection.execute(
            "SELECT COUNT(*) FROM pending_file_cleanup"
        ).fetchone()[0]
    assert pending == 1
