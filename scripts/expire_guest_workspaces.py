"""Expire inactive anonymous DataForge workspaces on an operator schedule.

Run this command against the same persistent instance directory used by the
web service, for example from the service shell or a scheduled maintenance job.
"""
from __future__ import annotations

import argparse
import logging
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import Config
from app.database import init_db
from app.maintenance import (
    enqueue_inactive_public_guest_cleanup,
    process_pending_file_cleanup,
)


def _resolve(value: str | Path) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = Path(Config.BASE_DIR) / path
    return path.resolve()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--days",
        type=int,
        default=int(Config.GUEST_RETENTION_DAYS),
        help="Expire workspaces inactive for at least this many days.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=100,
        help="Maximum expired guest workspaces examined in one invocation.",
    )
    args = parser.parse_args()
    if args.days < 1 or args.limit < 1:
        parser.error("--days and --limit must be positive integers.")

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    logger = logging.getLogger("dataforge.guest_retention")

    database = _resolve(Config.DATABASE_PATH)
    roots = {
        "uploads": _resolve(Config.UPLOAD_FOLDER),
        "reports": _resolve(Config.REPORT_FOLDER),
        "runs": _resolve(Config.RUN_FOLDER),
    }
    init_db(database)

    expiry = enqueue_inactive_public_guest_cleanup(
        database,
        retention_days=args.days,
        limit=args.limit,
    )
    cleanup = process_pending_file_cleanup(
        database,
        roots,
        logger=logger,
        limit=1000,
    )
    logger.info(
        "Guest retention: expired=%s deferred_active=%s files_queued=%s "
        "files_removed=%s cleanup_failures=%s",
        expiry["expired_workspaces"],
        expiry["deferred_active_workspaces"],
        expiry["cleanup_items_queued"],
        cleanup["removed"],
        cleanup["failed"],
    )
    return 1 if cleanup["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
