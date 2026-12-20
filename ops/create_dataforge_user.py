#!/usr/bin/env python3
"""Provision or migrate a DataForge Studio account.

Run from the repository root. Passwords are prompted interactively and are
never accepted as command-line arguments or written to application logs.
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys
import uuid
from pathlib import Path

from werkzeug.security import generate_password_hash

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import Config
from app.database import connect, init_db, now_iso


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--email", required=True, help="Unique account email address.")
    parser.add_argument("--name", default="", help="Display name.")
    parser.add_argument("--role", choices=("admin", "member"), default="member")
    parser.add_argument(
        "--claim-legacy",
        action="store_true",
        help="Assign unowned and legacy Basic-auth workspace data to this admin.",
    )
    args = parser.parse_args()

    if args.claim_legacy and args.role != "admin":
        parser.error("--claim-legacy requires --role admin.")

    email = args.email.strip().lower()
    if not email or "@" not in email or len(email) > 320:
        parser.error("--email must be a valid email address.")

    password = getpass.getpass("New password (minimum 12 characters): ")
    confirmation = getpass.getpass("Confirm password: ")
    if password != confirmation:
        parser.error("Passwords do not match.")
    if len(password) < 12:
        parser.error("Password must contain at least 12 characters.")

    database_path = Path(os.environ.get("DATAFORGE_DATABASE", Config.DATABASE_PATH)).expanduser()
    if not database_path.is_absolute():
        database_path = ROOT / database_path
    database_path.parent.mkdir(parents=True, exist_ok=True)
    init_db(database_path)

    user_id = uuid.uuid4().hex
    with connect(database_path) as connection:
        existing = connection.execute(
            "SELECT id FROM users WHERE email=?", (email,)
        ).fetchone()
        if existing:
            parser.error("An account with that email already exists.")

        active_admins = connection.execute(
            "SELECT COUNT(*) FROM users WHERE role='admin' AND is_active=1"
        ).fetchone()[0]
        if active_admins == 0 and args.role != "admin":
            parser.error("The first provisioned account must be an admin.")

        connection.execute(
            """INSERT INTO users
               (id,email,display_name,password_hash,auth_provider,role,is_active,
                session_version,created_at)
               VALUES(?,?,?,?, 'password', ?,1,?,?)""",
            (
                user_id, email, args.name.strip() or email,
                generate_password_hash(password, method="scrypt"),
                args.role, uuid.uuid4().hex, now_iso(),
            ),
        )

        if args.claim_legacy:
            legacy_ids = [
                row[0] for row in connection.execute(
                    "SELECT id FROM users WHERE auth_provider='basic'"
                ).fetchall()
            ]
            for table in ("datasets", "jobs", "analysis_runs", "reports"):
                connection.execute(
                    f"UPDATE {table} SET owner_id=? "
                    "WHERE owner_id IS NULL OR owner_id IN ("
                    "SELECT id FROM users WHERE auth_provider='basic')",
                    (user_id,),
                )
            connection.execute(
                "UPDATE users SET is_active=0,session_version=? "
                "WHERE auth_provider='basic'",
                (uuid.uuid4().hex,),
            )

    print(f"Provisioned {args.role} account: {email}")
    if args.claim_legacy:
        print("Legacy Basic-auth workspace records were assigned to this admin.")
        print("Basic-auth principals were disabled; switch DATAFORGE_ACCESS_MODE to accounts.")
    print(f"Database: {database_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
