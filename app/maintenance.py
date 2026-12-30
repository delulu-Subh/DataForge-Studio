"""Retryable cleanup for filesystem artifacts deleted from SQLite metadata."""
from __future__ import annotations

import shutil
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Mapping

from .database import connect


def process_pending_file_cleanup(
    database_path: str | Path,
    roots: Mapping[str, str | Path],
    logger=None,
    *,
    limit: int = 200,
) -> dict[str, int]:
    """Remove journalled paths and retain failed items for a later retry.

    Only relative paths beneath the configured upload/report/run roots are
    accepted. Queue deletion happens after filesystem removal succeeds.
    """
    root_map = {key: Path(value).expanduser().resolve() for key, value in roots.items()}
    with connect(database_path) as connection:
        rows = connection.execute(
            """SELECT id,path_key,relative_path FROM pending_file_cleanup
               ORDER BY created_at,id LIMIT ?""",
            (max(1, min(int(limit), 1000)),),
        ).fetchall()

    removed = 0
    failed = 0
    for row in rows:
        item_id = row["id"]
        try:
            root = root_map.get(row["path_key"])
            if root is None:
                raise ValueError("Unknown cleanup root.")
            relative = Path(row["relative_path"])
            if relative.is_absolute() or not relative.parts or any(
                part in {"", ".", ".."} for part in relative.parts
            ):
                raise ValueError("Unsafe relative cleanup path.")

            target = root.joinpath(relative)
            if target.is_symlink():
                target.unlink()
            else:
                resolved = target.resolve()
                if not resolved.is_relative_to(root):
                    raise ValueError("Cleanup path escapes its configured storage root.")
                if target.is_dir():
                    shutil.rmtree(target)
                else:
                    target.unlink(missing_ok=True)

            with connect(database_path) as connection:
                connection.execute(
                    "DELETE FROM pending_file_cleanup WHERE id=?",
                    (item_id,),
                )
            removed += 1
        except Exception as exc:
            failed += 1
            with connect(database_path) as connection:
                connection.execute(
                    """UPDATE pending_file_cleanup
                       SET attempts=attempts+1,last_error=? WHERE id=?""",
                    (str(exc)[:1000], item_id),
                )
            if logger is not None:
                logger.exception("Pending filesystem cleanup item %s failed", item_id)

    return {"processed": len(rows), "removed": removed, "failed": failed}


def enqueue_inactive_public_guest_cleanup(
    database_path: str | Path,
    *,
    retention_days: int = 30,
    limit: int = 100,
    now: datetime | None = None,
) -> dict[str, int]:
    """Delete inactive anonymous workspaces and journal their files atomically.

    Running jobs are asked to cancel and that workspace is deferred until a
    later sweep. A workspace is deleted only after no job remains queued or
    running. Existing-account principals are never selected.
    """
    if isinstance(retention_days, bool) or int(retention_days) < 1:
        raise ValueError("retention_days must be a positive integer.")
    if isinstance(limit, bool) or int(limit) < 1:
        raise ValueError("limit must be a positive integer.")

    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        raise ValueError("now must be timezone-aware.")
    cutoff = (current_time - timedelta(days=int(retention_days))).isoformat()
    now_text = current_time.astimezone(timezone.utc).isoformat()

    expired = 0
    deferred = 0
    queued_cleanup = 0

    with connect(database_path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        guests = connection.execute(
            """SELECT id FROM users
               WHERE auth_provider='anonymous'
                 AND is_active=1
                 AND COALESCE(last_seen_at,created_at) < ?
               ORDER BY COALESCE(last_seen_at,created_at),id
               LIMIT ?""",
            (cutoff, min(int(limit), 1000)),
        ).fetchall()

        for guest in guests:
            guest_id = guest["id"]
            active_jobs = connection.execute(
                """SELECT id,status FROM jobs
                   WHERE owner_id=? AND status IN ('queued','running')""",
                (guest_id,),
            ).fetchall()
            has_running = any(row["status"] == "running" for row in active_jobs)

            for job in active_jobs:
                if job["status"] == "queued":
                    connection.execute(
                        """UPDATE jobs SET status='cancelled',progress=100,
                           stage='cancelled',cancel_requested=1,
                           error='Cancelled because the anonymous workspace expired.',
                           finished_at=?,updated_at=? WHERE id=?""",
                        (now_text, now_text, job["id"]),
                    )
                else:
                    connection.execute(
                        """UPDATE jobs SET cancel_requested=1,
                           error='Cancellation requested because the anonymous workspace expired.',
                           updated_at=? WHERE id=?""",
                        (now_text, job["id"]),
                    )

            if has_running:
                deferred += 1
                continue

            datasets = connection.execute(
                "SELECT id,stored_name FROM datasets WHERE owner_id=?",
                (guest_id,),
            ).fetchall()
            cleanup_items: list[tuple[str, str]] = []
            for dataset in datasets:
                stored_name = str(dataset["stored_name"])
                if not stored_name or Path(stored_name).name != stored_name:
                    raise ValueError("Expired guest dataset has an invalid stored filename.")
                cleanup_items.append(("uploads", stored_name))
                runs = connection.execute(
                    "SELECT id FROM analysis_runs WHERE dataset_id=?",
                    (dataset["id"],),
                ).fetchall()
                for run in runs:
                    run_id = str(run["id"])
                    if len(run_id) != 32 or any(
                        character not in "0123456789abcdef" for character in run_id
                    ):
                        raise ValueError("Expired guest analysis run has an invalid identifier.")
                    cleanup_items.extend((
                        ("reports", run_id),
                        ("runs", f"{run_id}.json"),
                    ))

            for path_key, relative_path in cleanup_items:
                connection.execute(
                    """INSERT INTO pending_file_cleanup
                       (id,path_key,relative_path,created_at)
                       VALUES(?,?,?,?)""",
                    (uuid.uuid4().hex, path_key, relative_path, now_text),
                )

            # Dataset deletion cascades analysis runs, reports and terminal jobs.
            connection.execute("DELETE FROM datasets WHERE owner_id=?", (guest_id,))
            cursor = connection.execute(
                "DELETE FROM users WHERE id=? AND auth_provider='anonymous'",
                (guest_id,),
            )
            if cursor.rowcount == 1:
                expired += 1
                queued_cleanup += len(cleanup_items)

    return {
        "expired_workspaces": expired,
        "deferred_active_workspaces": deferred,
        "cleanup_items_queued": queued_cleanup,
    }



def run_guest_retention_sweep(
    database_path: str | Path,
    roots: Mapping[str, str | Path],
    *,
    retention_days: int = 30,
    workspace_limit: int = 100,
    cleanup_limit: int = 1000,
    logger=None,
) -> dict[str, dict[str, int]]:
    """Expire one bounded batch of inactive guest workspaces and retry cleanup."""
    expiry = enqueue_inactive_public_guest_cleanup(
        database_path,
        retention_days=retention_days,
        limit=workspace_limit,
    )
    cleanup = process_pending_file_cleanup(
        database_path,
        roots,
        logger=logger,
        limit=cleanup_limit,
    )
    if logger is not None:
        logger.info(
            "Scheduled guest retention sweep: expired=%s deferred_active=%s "
            "files_queued=%s files_removed=%s cleanup_failures=%s",
            expiry["expired_workspaces"],
            expiry["deferred_active_workspaces"],
            expiry["cleanup_items_queued"],
            cleanup["removed"],
            cleanup["failed"],
        )
        if cleanup["failed"]:
            logger.warning(
                "Scheduled guest retention sweep left %s cleanup item(s) for retry.",
                cleanup["failed"],
            )
    return {"expiry": expiry, "cleanup": cleanup}


def run_periodic_maintenance_loop(
    stop_event,
    callback,
    *,
    initial_delay_seconds: float,
    interval_seconds: float,
    logger=None,
) -> None:
    """Run a callback after a startup delay and then at a fixed interval."""
    if initial_delay_seconds < 0 or interval_seconds <= 0:
        raise ValueError("Maintenance delays must be non-negative and intervals positive.")
    if stop_event.wait(initial_delay_seconds):
        return

    while not stop_event.is_set():
        try:
            callback()
        except Exception:
            if logger is not None:
                logger.exception("Scheduled guest retention maintenance failed.")
        if stop_event.wait(interval_seconds):
            return


def start_guest_retention_worker(app):
    """Start one opt-in, daemonized maintenance thread in the web worker process."""
    from threading import Event, Thread

    if not app.config.get("MAINTENANCE_WORKER_ENABLED", False) or app.testing:
        return None

    existing = app.extensions.get("dataforge_guest_retention_worker")
    if existing is not None and existing["thread"].is_alive():
        return existing

    stop_event = Event()
    roots = {
        "uploads": app.config["UPLOAD_FOLDER"],
        "reports": app.config["REPORT_FOLDER"],
        "runs": app.config["RUN_FOLDER"],
    }

    def sweep():
        run_guest_retention_sweep(
            app.config["DATABASE_PATH"],
            roots,
            retention_days=int(app.config["GUEST_RETENTION_DAYS"]),
            workspace_limit=int(app.config["MAINTENANCE_BATCH_LIMIT"]),
            cleanup_limit=1000,
            logger=app.logger,
        )

    worker = Thread(
        target=run_periodic_maintenance_loop,
        kwargs={
            "stop_event": stop_event,
            "callback": sweep,
            "initial_delay_seconds": float(app.config["MAINTENANCE_INITIAL_DELAY_SECONDS"]),
            "interval_seconds": float(app.config["MAINTENANCE_INTERVAL_SECONDS"]),
            "logger": app.logger,
        },
        name="dataforge-guest-retention",
        daemon=True,
    )
    state = {"thread": worker, "stop_event": stop_event, "sweep": sweep}
    app.extensions["dataforge_guest_retention_worker"] = state
    worker.start()
    app.logger.info(
        "Guest retention worker started: first sweep in %s seconds, interval %s seconds.",
        app.config["MAINTENANCE_INITIAL_DELAY_SECONDS"],
        app.config["MAINTENANCE_INTERVAL_SECONDS"],
    )
    return state


def stop_guest_retention_worker(app, *, timeout: float = 5.0) -> bool:
    """Signal the optional worker to stop; intended for tests and graceful shutdown."""
    state = app.extensions.get("dataforge_guest_retention_worker")
    if state is None:
        return True
    state["stop_event"].set()
    state["thread"].join(timeout=max(0.0, float(timeout)))
    stopped = not state["thread"].is_alive()
    if stopped:
        app.extensions.pop("dataforge_guest_retention_worker", None)
    return stopped
