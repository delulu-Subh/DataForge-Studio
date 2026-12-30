"""Background analysis execution and atomic report publication."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import json
import os
import shutil
import tempfile
import uuid

from flask import current_app

from .repositories import ActiveJobLimitReached, Repository
from .data.readers import read_dataset
from .analysis.engine import run_analysis
from .reporting import build_report, render_report_html
from .exports import export_excel, export_pdf
from .utils import json_dumps


def _remove_generated_path(path: Path | None, logger, label: str) -> None:
    """Best-effort cleanup for a path created by the current analysis job."""
    if path is None:
        return
    try:
        if path.is_symlink() or not path.is_dir():
            path.unlink(missing_ok=True)
        elif path.exists():
            shutil.rmtree(path)
    except FileNotFoundError:
        return
    except OSError:
        # Preserve the original job failure while leaving a diagnostic for an
        # operator. The path is always inside the configured report/run roots.
        logger.exception("Could not remove failed analysis %s artifact: %s", label, path)


class JobDispatchError(RuntimeError):
    """Raised when a reserved analysis job cannot be accepted by the executor."""


class JobStopped(RuntimeError):
    """Cooperative terminal stop raised at analysis stage boundaries."""

    def __init__(self, status: str, message: str):
        self.status = status
        super().__init__(message)


class JobManager:
    def __init__(self, app):
        self.app = app
        self.executor = ThreadPoolExecutor(
            max_workers=app.config["JOB_WORKERS"],
            thread_name_prefix="dataforge-analysis",
        )
        self.repository = Repository(app.config["DATABASE_PATH"])

    def recover_queued_jobs(self):
        """Redispatch SQLite-persisted queued jobs after a process restart.

        Running jobs are marked interrupted before the manager is constructed.
        Queued rows have not begun computation and can be safely dispatched
        again with their stored dataset/configuration.
        """
        queued_jobs = self.repository.list_queued_jobs()
        recovered = 0
        for job in queued_jobs:
            try:
                self.executor.submit(
                    self._execute_analysis,
                    job["id"],
                    job["dataset_id"],
                    job["config"],
                )
                recovered += 1
            except Exception as exc:
                self.repository.update_job(
                    job["id"],
                    status="failed",
                    progress=100,
                    stage="recovery_dispatch_failed",
                    error=f"Queued analysis could not be recovered: {exc}"[:1000],
                    finished_at=datetime.now(timezone.utc).isoformat(),
                )
                self.app.logger.exception(
                    "Could not redispatch queued analysis job %s",
                    job["id"],
                )
        return recovered

    def _check_job_control(self, repository, job_id):
        job = repository.get_job(job_id)
        if not job:
            raise JobStopped("failed", "Analysis job record no longer exists.")
        if job["status"] == "cancelled":
            raise JobStopped("cancelled", job.get("error") or "Analysis cancelled.")
        if job.get("cancel_requested"):
            raise JobStopped("cancelled", "Analysis cancelled by user.")
        timeout_seconds = int(self.app.config.get("JOB_TIMEOUT_SECONDS", 900))
        started_at = job.get("started_at")
        if timeout_seconds > 0 and started_at:
            started = datetime.fromisoformat(started_at)
            elapsed = (datetime.now(timezone.utc) - started).total_seconds()
            if elapsed >= timeout_seconds:
                raise JobStopped(
                    "timed_out",
                    f"Analysis exceeded the configured {timeout_seconds}-second execution limit.",
                )

    def submit_analysis(self, dataset_id, config):
        job_id = uuid.uuid4().hex
        now = datetime.now(timezone.utc).isoformat()
        job = {
            "id": job_id,
            "dataset_id": dataset_id,
            "status": "queued",
            "progress": 0,
            "stage": "queued",
            "config": config,
            "created_at": now,
            "updated_at": now,
        }
        # The SQLite transaction counts and inserts the queued row under an
        # IMMEDIATE write lock. The queued row is the durable capacity
        # reservation and is visible to other app processes before dispatch.
        public_quotas = str(self.app.config.get("ACCESS_MODE", "local")).lower() == "public"
        self.repository.create_job(
            job,
            max_active_jobs=self.app.config["MAX_ACTIVE_JOBS"],
            max_analysis_runs=(
                self.app.config.get("MAX_ANALYSIS_RUNS_PER_GUEST", 30)
                if public_quotas else None
            ),
            max_total_analysis_runs=(
                self.app.config.get("MAX_TOTAL_ANALYSIS_RUNS", 10_000)
                if public_quotas else None
            ),
        )
        try:
            self.executor.submit(self._execute_analysis, job_id, dataset_id, config)
        except Exception as exc:
            # A failed executor submission must release the reservation. A
            # terminal failed row remains useful for diagnostics but no longer
            # counts against MAX_ACTIVE_JOBS.
            try:
                self.repository.update_job(
                    job_id,
                    status="failed",
                    progress=100,
                    stage="submission_failed",
                    error=f"Analysis worker could not be scheduled: {exc}"[:1000],
                    finished_at=datetime.now(timezone.utc).isoformat(),
                )
            except Exception:
                self.app.logger.exception(
                    "Could not release active-job reservation %s after dispatch failure",
                    job_id,
                )
            raise JobDispatchError("The analysis worker could not be scheduled.") from exc
        return job

    def _execute_analysis(self, job_id, dataset_id, config):
        with self.app.app_context():
            repo = Repository(current_app.config["DATABASE_PATH"])
            run_id: str | None = None
            staging_report_dir: Path | None = None
            staged_run_path: Path | None = None
            final_report_dir: Path | None = None
            final_run_path: Path | None = None
            report_published = False
            run_file_published = False

            try:
                self._check_job_control(repo, job_id)
                repo.update_job(
                    job_id,
                    status="running",
                    progress=5,
                    stage="loading_dataset",
                    started_at=datetime.now(timezone.utc).isoformat(),
                    finished_at=None,
                    error=None,
                )
                self._check_job_control(repo, job_id)
                dataset = repo.get_dataset(dataset_id)
                if not dataset:
                    raise ValueError("Dataset no longer exists.")

                source_path = Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"]
                frame = read_dataset(
                    source_path,
                    dataset["extension"],
                    max_rows=current_app.config["MAX_ROWS"],
                    max_columns=current_app.config.get("MAX_COLUMNS", 500),
                    max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                    max_file_bytes=current_app.config.get(
                        "MAX_CONTENT_LENGTH", 250 * 1024 * 1024
                    ),
                    max_field_chars=current_app.config.get("MAX_FIELD_CHARS", 1_048_576),
                    max_record_bytes=current_app.config.get("MAX_RECORD_BYTES", 8_388_608),
                    max_archive_entries=current_app.config.get("MAX_ARCHIVE_ENTRIES", 10_000),
                    max_expanded_bytes=current_app.config.get(
                        "MAX_EXPANDED_BYTES", 268_435_456
                    ),
                    max_compression_ratio=current_app.config.get(
                        "MAX_COMPRESSION_RATIO", 1_000
                    ),
                )
                self._check_job_control(repo, job_id)
                repo.update_job(job_id, progress=25, stage="profiling_and_analysis")

                from .data.profiling import build_profile

                profile = build_profile(frame)
                run_id = uuid.uuid4().hex
                result = run_analysis(
                    frame,
                    profile,
                    config,
                    dataset_id,
                    run_id,
                    current_app.config["MAX_CHART_POINTS"],
                )
                self._check_job_control(repo, job_id)
                repo.update_job(job_id, progress=70, stage="building_report")

                run = {
                    "id": run_id,
                    "dataset_id": dataset_id,
                    "job_id": job_id,
                    "analysis_mode": result["analysis_type"],
                    "config": result["metadata"]["analysis_config"],
                    "result": result,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
                report = build_report(dataset, run, result)

                report_root = Path(current_app.config["REPORT_FOLDER"])
                run_root = Path(current_app.config["RUN_FOLDER"])
                report_root.mkdir(parents=True, exist_ok=True)
                run_root.mkdir(parents=True, exist_ok=True)

                self._check_job_control(repo, job_id)

                # All report exporters write into a hidden, job-specific staging
                # directory. No route or report listing can discover this folder.
                staging_report_dir = Path(
                    tempfile.mkdtemp(
                        prefix=f".staging-{job_id}-{run_id}-",
                        dir=report_root,
                    )
                )
                staged_report_json = staging_report_dir / "report.json"
                staged_report_html = staging_report_dir / "report.html"
                staged_report_xlsx = staging_report_dir / "report.xlsx"
                staged_report_pdf = staging_report_dir / "report.pdf"

                staged_report_json.write_text(json_dumps(report), encoding="utf-8")
                staged_report_html.write_text(
                    render_report_html(report),
                    encoding="utf-8",
                )
                export_excel(result, report, staged_report_xlsx)
                export_pdf(report, staged_report_pdf)

                expected_report_files = (
                    staged_report_json,
                    staged_report_html,
                    staged_report_xlsx,
                    staged_report_pdf,
                )
                for artifact in expected_report_files:
                    if not artifact.is_file() or artifact.stat().st_size <= 0:
                        raise RuntimeError(
                            f"Report generation did not produce a non-empty {artifact.name}."
                        )

                final_report_dir = report_root / run_id
                final_run_path = run_root / f"{run_id}.json"
                if final_report_dir.exists() or final_run_path.exists():
                    raise FileExistsError(
                        "A generated run identifier already exists; refusing to overwrite report data."
                    )

                # The run JSON is staged on the same filesystem as its final
                # destination so the final rename is atomic on supported filesystems.
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    prefix=f".dataforge-{run_id}-",
                    suffix=".tmp",
                    dir=run_root,
                    delete=False,
                ) as stream:
                    staged_run_path = Path(stream.name)
                    stream.write(json_dumps({"run": run, "report": report}))
                    stream.flush()
                    os.fsync(stream.fileno())

                self._check_job_control(repo, job_id)

                # Promote complete artifacts only after every exporter succeeds.
                staging_report_dir.rename(final_report_dir)
                report_published = True
                staged_run_path.rename(final_run_path)
                run_file_published = True

                report_record = {
                    "id": run_id,
                    "run_id": run_id,
                    "dataset_id": dataset_id,
                    "title": report["title"],
                    "html_path": str(final_report_dir / "report.html"),
                    "pdf_path": str(final_report_dir / "report.pdf"),
                    "xlsx_path": str(final_report_dir / "report.xlsx"),
                    "created_at": report["created_at"],
                }

                self._check_job_control(repo, job_id)

                # Run metadata, report metadata, and completed job status share
                # one SQLite transaction. A failed insert cannot leave a run
                # without its report or a completed job without its artifacts.
                repo.complete_analysis(job_id, run, report_record)

            except Exception as exc:
                current_app.logger.exception("Analysis job %s failed", job_id)

                # Delete a possibly committed run first (covers an ambiguous
                # commit acknowledgement failure), then remove every path this
                # job may have staged or promoted.
                if run_id:
                    try:
                        repo.delete_run(run_id)
                    except Exception:
                        current_app.logger.exception(
                            "Could not roll back analysis metadata for failed job %s",
                            job_id,
                        )

                _remove_generated_path(staging_report_dir, current_app.logger, "staging report")
                _remove_generated_path(staged_run_path, current_app.logger, "staged run")
                if report_published:
                    _remove_generated_path(final_report_dir, current_app.logger, "published report")
                if run_file_published:
                    _remove_generated_path(final_run_path, current_app.logger, "published run")

                try:
                    latest_job = repo.get_job(job_id) or {}
                    stopped_status = (
                        exc.status if isinstance(exc, JobStopped)
                        else ("cancelled" if latest_job.get("cancel_requested") else "failed")
                    )
                    stop_message = (
                        str(exc)[:1000]
                        if isinstance(exc, JobStopped)
                        else (
                            "Analysis cancelled by user."
                            if stopped_status == "cancelled"
                            else str(exc)[:1000]
                        )
                    )
                    repo.update_job(
                        job_id,
                        status=stopped_status,
                        progress=100,
                        stage=stopped_status,
                        error=stop_message,
                        finished_at=datetime.now(timezone.utc).isoformat(),
                    )
                except Exception:
                    current_app.logger.exception(
                        "Could not persist failed status for analysis job %s",
                        job_id,
                    )
