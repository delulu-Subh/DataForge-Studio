"""Retryable cleanup for filesystem artifacts deleted from SQLite metadata."""
from __future__ import annotations

import shutil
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
