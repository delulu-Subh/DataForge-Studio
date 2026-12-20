"""Atomic report publication and failed-job cleanup regressions."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import sqlite3

import pytest

from app.database import connect
from app.repositories import Repository


def _seed_dataset_and_job(app, dataset_id="dataset-atomic", job_id="job-atomic"):
    upload_path = Path(app.config["UPLOAD_FOLDER"]) / "atomic.csv"
    upload_path.write_text("value\n1\n2\n", encoding="utf-8")
    repository = Repository(app.config["DATABASE_PATH"])
    now = datetime.now(timezone.utc).isoformat()
    repository.create_dataset(
        {
            "id": dataset_id,
            "filename": "atomic.csv",
            "stored_name": upload_path.name,
            "extension": "csv",
            "file_size": upload_path.stat().st_size,
            "sha256": "test-digest",
            "row_count": 2,
            "column_count": 1,
            "created_at": now,
            "profile": {"row_count": 2, "columns": [{"name": "value"}]},
        }
    )
    repository.create_job(
        {
            "id": job_id,
            "dataset_id": dataset_id,
            "status": "queued",
            "progress": 0,
            "stage": "queued",
            "config": {"analysis_mode": "automatic"},
            "created_at": now,
            "updated_at": now,
        }
    )
    return repository


def _install_successful_analysis_stubs(monkeypatch):
    import app.jobs as jobs_module
    import app.data.profiling as profiling_module

    monkeypatch.setattr(jobs_module, "read_dataset", lambda *args, **kwargs: object())
    monkeypatch.setattr(profiling_module, "build_profile", lambda frame: {"columns": []})

    def fake_run_analysis(frame, profile, config, dataset_id, run_id, max_chart_points):
        return {
            "analysis_type": "automatic",
            "metadata": {"analysis_config": config},
            "summary": {"analysed_rows": 2},
            "findings": [],
        }

    monkeypatch.setattr(jobs_module, "run_analysis", fake_run_analysis)
    monkeypatch.setattr(
        jobs_module,
        "build_report",
        lambda dataset, run, result: {
            "run_id": run["id"],
            "title": "Atomic test report",
            "created_at": run["created_at"],
            "sections": [],
        },
    )
    monkeypatch.setattr(jobs_module, "render_report_html", lambda report: "<html>complete</html>")

    def write_xlsx(result, report, path):
        Path(path).write_bytes(b"complete-xlsx")
        return str(path)

    monkeypatch.setattr(jobs_module, "export_excel", write_xlsx)
    return jobs_module


def _assert_failed_job_has_no_report_artifacts(app, repository, job_id):
    job = repository.get_job(job_id)
    assert job["status"] == "failed"
    assert job["stage"] == "failed"
    assert repository.list_runs(dataset_id="dataset-atomic") == []
    assert repository.list_reports() == []
    assert list(Path(app.config["REPORT_FOLDER"]).iterdir()) == []
    assert list(Path(app.config["RUN_FOLDER"]).iterdir()) == []


def test_failed_pdf_export_removes_partial_report_and_run_files(
    isolated_app_factory, monkeypatch
):
    app = isolated_app_factory()
    repository = _seed_dataset_and_job(app)
    jobs_module = _install_successful_analysis_stubs(monkeypatch)

    def write_partial_pdf_then_fail(report, path):
        Path(path).write_bytes(b"partial-pdf")
        raise RuntimeError("simulated PDF renderer failure")

    monkeypatch.setattr(jobs_module, "export_pdf", write_partial_pdf_then_fail)

    app.extensions["dataforge_jobs"]._execute_analysis(
        "job-atomic", "dataset-atomic", {"analysis_mode": "automatic"}
    )

    _assert_failed_job_has_no_report_artifacts(app, repository, "job-atomic")


def test_failure_after_database_commit_removes_published_files_and_metadata(
    isolated_app_factory, monkeypatch
):
    app = isolated_app_factory()
    repository = _seed_dataset_and_job(app)
    jobs_module = _install_successful_analysis_stubs(monkeypatch)
    monkeypatch.setattr(
        jobs_module,
        "export_pdf",
        lambda report, path: Path(path).write_bytes(b"complete-pdf"),
    )

    original_complete_analysis = Repository.complete_analysis

    def commit_then_raise(self, job_id, run, report):
        original_complete_analysis(self, job_id, run, report)
        raise RuntimeError("simulated lost completion acknowledgement")

    monkeypatch.setattr(Repository, "complete_analysis", commit_then_raise)

    app.extensions["dataforge_jobs"]._execute_analysis(
        "job-atomic", "dataset-atomic", {"analysis_mode": "automatic"}
    )

    _assert_failed_job_has_no_report_artifacts(app, repository, "job-atomic")


def test_complete_analysis_rolls_back_run_when_report_insert_fails(
    isolated_app_factory,
):
    app = isolated_app_factory()
    repository = _seed_dataset_and_job(app)
    now = datetime.now(timezone.utc).isoformat()
    run = {
        "id": "a" * 32,
        "dataset_id": "dataset-atomic",
        "job_id": "job-atomic",
        "analysis_mode": "automatic",
        "config": {},
        "result": {"summary": {"analysed_rows": 2}},
        "created_at": now,
    }
    report = {
        "id": run["id"],
        "run_id": run["id"],
        "dataset_id": "dataset-atomic",
        "title": "Atomic test report",
        "created_at": now,
    }

    with connect(app.config["DATABASE_PATH"]) as connection:
        connection.execute(
            """CREATE TRIGGER reject_test_report BEFORE INSERT ON reports
            BEGIN SELECT RAISE(ABORT, 'simulated report insert failure'); END;"""
        )

    with pytest.raises(sqlite3.IntegrityError, match="simulated report insert failure"):
        repository.complete_analysis("job-atomic", run, report)

    assert repository.get_run(run["id"]) is None
    assert repository.get_report_by_run(run["id"]) is None
    assert repository.get_job("job-atomic")["status"] == "queued"


def test_executor_dispatch_failure_releases_reserved_capacity(
    isolated_app_factory, monkeypatch
):
    from app.jobs import JobDispatchError

    app = isolated_app_factory({"MAX_ACTIVE_JOBS": 2})
    repository = _seed_dataset_and_job(
        app, dataset_id="dataset-dispatch", job_id="seed-job"
    )
    manager = app.extensions["dataforge_jobs"]

    class RejectingExecutor:
        def submit(self, *_args, **_kwargs):
            raise RuntimeError("executor is shutting down")

    monkeypatch.setattr(manager, "executor", RejectingExecutor())
    with pytest.raises(JobDispatchError, match="could not be scheduled"):
        manager.submit_analysis("dataset-dispatch", {"analysis_mode": "automatic"})

    failed = next(
        job for job in repository.list_jobs(limit=10)
        if job["stage"] == "submission_failed"
    )
    assert failed["status"] == "failed"
    assert failed["finished_at"]
    assert "executor is shutting down" in failed["error"]
    assert repository.count_active_jobs() == 1  # Only the pre-seeded queued job remains.



def test_execution_timeout_is_detected_at_a_job_checkpoint(
    isolated_app_factory,
):
    from datetime import datetime, timedelta, timezone
    from app.jobs import JobStopped

    app = isolated_app_factory({"JOB_TIMEOUT_SECONDS": 1})
    repository = _seed_dataset_and_job(app, dataset_id="dataset-timeout", job_id="job-timeout")
    old = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
    repository.update_job(
        "job-timeout",
        status="running",
        started_at=old,
        stage="profiling_and_analysis",
    )
    manager = app.extensions["dataforge_jobs"]
    with pytest.raises(JobStopped) as error:
        manager._check_job_control(repository, "job-timeout")
    assert error.value.status == "timed_out"
    assert "execution limit" in str(error.value)


def test_running_job_cancellation_is_cooperative_and_sets_request_flag(
    isolated_app_factory,
):
    app = isolated_app_factory()
    repository = _seed_dataset_and_job(
        app, dataset_id="dataset-cancel", job_id="job-cancel"
    )
    repository.update_job(
        "job-cancel",
        status="running",
        started_at=datetime.now(timezone.utc).isoformat(),
        stage="profiling_and_analysis",
    )
    assert repository.request_job_cancel("job-cancel") == "cancelling"
    job = repository.get_job("job-cancel")
    assert job["status"] == "running"
    assert job["cancel_requested"] == 1
    with pytest.raises(__import__("app.jobs", fromlist=["JobStopped"]).JobStopped) as error:
        app.extensions["dataforge_jobs"]._check_job_control(repository, "job-cancel")
    assert error.value.status == "cancelled"



def test_job_manager_redispatches_sqlite_queued_work_after_restart(
    isolated_app_factory,
):
    app = isolated_app_factory()
    repository = _seed_dataset_and_job(
        app, dataset_id="dataset-recovery", job_id="job-recovery"
    )
    manager = app.extensions["dataforge_jobs"]

    class RecordingExecutor:
        def __init__(self):
            self.submissions = []

        def submit(self, *args):
            self.submissions.append(args)
            return object()

        def shutdown(self, wait=True, cancel_futures=False):
            return None

    executor = RecordingExecutor()
    manager.executor = executor

    recovered = manager.recover_queued_jobs()

    assert recovered == 1
    assert len(executor.submissions) == 1
    function, job_id, dataset_id, config = executor.submissions[0]
    assert function == manager._execute_analysis
    assert job_id == "job-recovery"
    assert dataset_id == "dataset-recovery"
    assert config == {"analysis_mode": "automatic"}
    assert repository.get_job("job-recovery")["status"] == "queued"
