"""Read-only SQLite integrity check for DataForge backup operations."""
from __future__ import annotations

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
import sys


def verify_database(path: str | Path) -> tuple[bool, str]:
    """Run SQLite quick_check without creating or mutating a database."""
    database = Path(path).expanduser().resolve()
    if not database.is_file():
        return False, f"Database file does not exist: {database}"

    try:
        uri = database.as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=10)) as connection:
            connection.execute("PRAGMA query_only=ON")
            rows = connection.execute("PRAGMA quick_check").fetchall()
        if rows == [("ok",)]:
            return True, "ok"
        return False, f"PRAGMA quick_check returned: {rows!r}"
    except (OSError, sqlite3.Error, ValueError) as exc:
        return False, f"SQLite integrity check failed: {exc}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "databases",
        nargs="+",
        type=Path,
        help="SQLite database files to validate in read-only mode.",
    )
    args = parser.parse_args(argv)

    failed = False
    for path in args.databases:
        valid, message = verify_database(path)
        print(f"{'OK' if valid else 'FAIL'}: {path}: {message}")
        failed = failed or not valid
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
