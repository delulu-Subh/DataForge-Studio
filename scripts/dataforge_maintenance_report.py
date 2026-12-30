"""Read-only operational health report for a DataForge single-instance deployment.

Run this command from the same checkout and storage context as the web service.
It never initializes or mutates the application database.
"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import Config


def _resolve(value: str | Path) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = Path(Config.BASE_DIR) / path
    return path.resolve()


def _parse_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _age_hours(value: str | None, now: datetime) -> float | None:
    parsed = _parse_timestamp(value)
    if parsed is None:
        return None
    return round(max(0.0, (now - parsed).total_seconds()) / 3600.0, 2)


def _readonly_connection(database: Path) -> sqlite3.Connection:
    if not database.is_file():
        raise FileNotFoundError(f"DataForge SQLite database not found: {database}")
    uri = f"{database.as_uri()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only=ON")
    return connection


def _measure_directory(path: Path) -> dict[str, Any]:
    result: dict[str, Any] = {
        "exists": path.is_dir(),
        "files": 0,
        "bytes": 0,
        "scan_errors": 0,
    }
    if not path.is_dir():
        return result

    for current, directories, filenames in os.walk(path, topdown=True, followlinks=False):
        current_path = Path(current)
        directories[:] = [
            name for name in directories
            if not (current_path / name).is_symlink()
        ]
        for filename in filenames:
            target = current_path / filename
            if target.is_symlink():
                continue
            try:
                if target.is_file():
                    result["files"] += 1
                    result["bytes"] += target.stat().st_size
            except OSError:
                result["scan_errors"] += 1
    return result


def collect_report(
    database_path: str | Path,
    storage_root: str | Path,
    roots: dict[str, str | Path],
    *,
    now: datetime | None = None,
    retention_days: int = 30,
) -> dict[str, Any]:
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware.")
    current = current.astimezone(timezone.utc)
    cutoff = (current - timedelta(days=int(retention_days))).isoformat()
    day_ago = (current - timedelta(hours=24)).isoformat()

    database = Path(database_path).expanduser().resolve()
    volume = Path(storage_root).expanduser().resolve()
    resolved_roots = {
        key: Path(value).expanduser().resolve()
        for key, value in roots.items()
    }

    with closing(_readonly_connection(database)) as connection:
        quick_check_rows = connection.execute("PRAGMA quick_check").fetchall()
        quick_check = [str(row[0]) for row in quick_check_rows]

        queued = connection.execute(
            "SELECT COUNT(*) AS count, MIN(created_at) AS oldest FROM jobs WHERE status='queued'"
        ).fetchone()
        running = connection.execute(
            "SELECT COUNT(*) AS count, MIN(COALESCE(started_at,updated_at,created_at)) AS oldest "
            "FROM jobs WHERE status='running'"
        ).fetchone()
        failed_24h = int(connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE status IN ('failed','timed_out') "
            "AND COALESCE(finished_at,updated_at) >= ?",
            (day_ago,),
        ).fetchone()[0])

        cleanup = connection.execute(
            "SELECT COUNT(*) AS count, COALESCE(SUM(attempts),0) AS attempts_total, "
            "COALESCE(MAX(attempts),0) AS max_attempts, "
            "SUM(CASE WHEN attempts>0 THEN 1 ELSE 0 END) AS failed_count, "
            "MIN(created_at) AS oldest FROM pending_file_cleanup"
        ).fetchone()
        cleanup_roots = {
            str(row["path_key"]): int(row["count"])
            for row in connection.execute(
                "SELECT path_key,COUNT(*) AS count FROM pending_file_cleanup GROUP BY path_key"
            ).fetchall()
        }

        inactive_guests = connection.execute(
            "SELECT COUNT(*) FROM users WHERE auth_provider='anonymous' AND is_active=1 "
            "AND COALESCE(last_seen_at,created_at) < ?",
            (cutoff,),
        ).fetchone()[0]
        oldest_inactive_guest = connection.execute(
            "SELECT MIN(COALESCE(last_seen_at,created_at)) FROM users "
            "WHERE auth_provider='anonymous' AND is_active=1 "
            "AND COALESCE(last_seen_at,created_at) < ?",
            (cutoff,),
        ).fetchone()[0]

    database_bytes = database.stat().st_size
    directory_usage = {
        key: _measure_directory(path)
        for key, path in resolved_roots.items()
    }
    storage_usage = _measure_directory(volume)
    disk = shutil.disk_usage(volume if volume.exists() else volume.parent)
    disk_used_percent = round(
        (disk.total - disk.free) * 100.0 / max(1, disk.total), 2
    )

    return {
        "generated_at": current.isoformat(),
        "database": {
            "path": str(database),
            "bytes": database_bytes,
            "quick_check": "ok" if quick_check == ["ok"] else quick_check,
        },
        "jobs": {
            "queued": int(queued["count"]),
            "oldest_queued_hours": _age_hours(queued["oldest"], current),
            "running": int(running["count"]),
            "oldest_running_hours": _age_hours(running["oldest"], current),
            "failed_last_24h": failed_24h,
        },
        "filesystem_cleanup": {
            "pending": int(cleanup["count"]),
            "failed_attempt_items": int(cleanup["failed_count"] or 0),
            "attempts_total": int(cleanup["attempts_total"]),
            "max_attempts": int(cleanup["max_attempts"]),
            "oldest_pending_hours": _age_hours(cleanup["oldest"], current),
            "by_root": cleanup_roots,
        },
        "guest_retention": {
            "retention_days": int(retention_days),
            "expired_candidates": int(inactive_guests),
            "oldest_candidate_hours": _age_hours(oldest_inactive_guest, current),
        },
        "storage": {
            "root": str(volume),
            "files": storage_usage["files"],
            "bytes": storage_usage["bytes"],
            "scan_errors": storage_usage["scan_errors"],
            "directories": directory_usage,
            "disk_total_bytes": int(disk.total),
            "disk_free_bytes": int(disk.free),
            "disk_used_percent": disk_used_percent,
        },
    }


def evaluate_thresholds(
    report: dict[str, Any],
    *,
    max_pending_cleanups: int = 100,
    max_failed_cleanup_items: int = 0,
    max_oldest_cleanup_hours: float = 24.0,
    max_queued_jobs: int = 25,
    max_oldest_queued_hours: float = 1.0,
    max_oldest_running_hours: float = 2.0,
    max_failed_jobs_last_24h: int = 10,
    max_disk_used_percent: float = 90.0,
) -> list[str]:
    alerts: list[str] = []
    cleanup = report["filesystem_cleanup"]
    jobs = report["jobs"]
    disk = report["storage"]

    if cleanup["pending"] > max_pending_cleanups:
        alerts.append(
            f"Pending cleanup count {cleanup['pending']} exceeds {max_pending_cleanups}."
        )
    if cleanup["failed_attempt_items"] > max_failed_cleanup_items:
        alerts.append(
            f"Cleanup items with failures {cleanup['failed_attempt_items']} exceed "
            f"{max_failed_cleanup_items}."
        )
    oldest_cleanup = cleanup["oldest_pending_hours"]
    if oldest_cleanup is not None and oldest_cleanup > max_oldest_cleanup_hours:
        alerts.append(
            f"Oldest pending cleanup is {oldest_cleanup} hours old "
            f"(threshold {max_oldest_cleanup_hours})."
        )
    if jobs["queued"] > max_queued_jobs:
        alerts.append(f"Queued jobs {jobs['queued']} exceed {max_queued_jobs}.")
    oldest_queued = jobs["oldest_queued_hours"]
    if oldest_queued is not None and oldest_queued > max_oldest_queued_hours:
        alerts.append(
            f"Oldest queued job is {oldest_queued} hours old "
            f"(threshold {max_oldest_queued_hours})."
        )
    oldest_running = jobs["oldest_running_hours"]
    if oldest_running is not None and oldest_running > max_oldest_running_hours:
        alerts.append(
            f"Oldest running job is {oldest_running} hours old "
            f"(threshold {max_oldest_running_hours})."
        )
    if jobs["failed_last_24h"] > max_failed_jobs_last_24h:
        alerts.append(
            f"Failed jobs in the last 24 hours {jobs['failed_last_24h']} exceed "
            f"{max_failed_jobs_last_24h}."
        )
    if disk["disk_used_percent"] > max_disk_used_percent:
        alerts.append(
            f"Disk usage {disk['disk_used_percent']}% exceeds {max_disk_used_percent}%."
        )
    if report["database"]["quick_check"] != "ok":
        alerts.append("SQLite PRAGMA quick_check did not return ok.")
    if disk["scan_errors"]:
        alerts.append(f"Storage scan encountered {disk['scan_errors']} filesystem errors.")
    return alerts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Emit the report as JSON.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Apply alert thresholds and return exit code 1 when any threshold is exceeded.",
    )
    parser.add_argument("--max-pending-cleanups", type=int, default=100)
    parser.add_argument("--max-failed-cleanup-items", type=int, default=0)
    parser.add_argument("--max-oldest-cleanup-hours", type=float, default=24.0)
    parser.add_argument("--max-queued-jobs", type=int, default=25)
    parser.add_argument("--max-oldest-queued-hours", type=float, default=1.0)
    parser.add_argument("--max-oldest-running-hours", type=float, default=2.0)
    parser.add_argument("--max-failed-jobs-last-24h", type=int, default=10)
    parser.add_argument("--max-disk-used-percent", type=float, default=90.0)
    args = parser.parse_args(argv)

    thresholds = (
        args.max_pending_cleanups,
        args.max_failed_cleanup_items,
        args.max_queued_jobs,
        args.max_failed_jobs_last_24h,
    )
    if any(value < 0 for value in thresholds):
        parser.error("Count thresholds must be non-negative.")
    if any(value < 0 for value in (
        args.max_oldest_cleanup_hours,
        args.max_oldest_queued_hours,
        args.max_oldest_running_hours,
        args.max_disk_used_percent,
    )):
        parser.error("Age and disk thresholds must be non-negative.")

    database = _resolve(Config.DATABASE_PATH)
    storage_root = _resolve(
        Config.PERSISTENT_STORAGE_ROOT or Config.INSTANCE_DIR
    )
    roots = {
        "uploads": _resolve(Config.UPLOAD_FOLDER),
        "reports": _resolve(Config.REPORT_FOLDER),
        "runs": _resolve(Config.RUN_FOLDER),
        "logs": _resolve(Config.LOG_DIRECTORY),
    }

    try:
        report = collect_report(
            database,
            storage_root,
            roots,
            retention_days=int(Config.GUEST_RETENTION_DAYS),
        )
    except Exception as exc:
        print(f"DataForge maintenance report failed: {exc}", file=sys.stderr)
        return 2

    alerts = evaluate_thresholds(
        report,
        max_pending_cleanups=args.max_pending_cleanups,
        max_failed_cleanup_items=args.max_failed_cleanup_items,
        max_oldest_cleanup_hours=args.max_oldest_cleanup_hours,
        max_queued_jobs=args.max_queued_jobs,
        max_oldest_queued_hours=args.max_oldest_queued_hours,
        max_oldest_running_hours=args.max_oldest_running_hours,
        max_failed_jobs_last_24h=args.max_failed_jobs_last_24h,
        max_disk_used_percent=args.max_disk_used_percent,
    )
    report["alerts"] = alerts
    report["status"] = ("warning" if alerts else "ok") if args.check else "observed"

    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        jobs = report["jobs"]
        cleanup = report["filesystem_cleanup"]
        storage = report["storage"]
        print(f"DataForge maintenance report: {report['status']}")
        print(
            f"Jobs: queued={jobs['queued']} running={jobs['running']} "
            f"failed_last_24h={jobs['failed_last_24h']}"
        )
        print(
            f"Cleanup: pending={cleanup['pending']} "
            f"failed_items={cleanup['failed_attempt_items']} "
            f"oldest_hours={cleanup['oldest_pending_hours']}"
        )
        print(
            f"Storage: {storage['bytes']:,} bytes across {storage['files']:,} files; "
            f"disk_used={storage['disk_used_percent']}%"
        )
        print(
            f"Guest workspaces past retention: "
            f"{report['guest_retention']['expired_candidates']}"
        )
        for alert in alerts:
            print(f"ALERT: {alert}")

    return 1 if args.check and alerts else 0


if __name__ == "__main__":
    raise SystemExit(main())
