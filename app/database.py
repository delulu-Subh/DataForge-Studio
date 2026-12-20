import hashlib
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS users (
 id TEXT PRIMARY KEY,
 email TEXT NOT NULL UNIQUE,
 display_name TEXT NOT NULL DEFAULT '',
 password_hash TEXT,
 auth_provider TEXT NOT NULL DEFAULT 'password',
 auth_subject TEXT,
 role TEXT NOT NULL DEFAULT 'member' CHECK(role IN ('admin','member')),
 is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)),
 session_version TEXT NOT NULL DEFAULT '1',
 created_at TEXT NOT NULL,
 last_login_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_provider_subject
 ON users(auth_provider, auth_subject) WHERE auth_subject IS NOT NULL;
CREATE TABLE IF NOT EXISTS auth_login_throttles (
 bucket_hash TEXT PRIMARY KEY,
 failures INTEGER NOT NULL DEFAULT 0,
 window_started_at TEXT NOT NULL,
 locked_until TEXT
);
CREATE TABLE IF NOT EXISTS datasets (
 id TEXT PRIMARY KEY, owner_id TEXT REFERENCES users(id) ON DELETE RESTRICT,
 filename TEXT NOT NULL, stored_name TEXT NOT NULL,
 extension TEXT NOT NULL, file_size INTEGER NOT NULL, sha256 TEXT NOT NULL,
 row_count INTEGER NOT NULL, column_count INTEGER NOT NULL, created_at TEXT NOT NULL,
 profile_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
 id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL,
 owner_id TEXT REFERENCES users(id) ON DELETE RESTRICT,
 status TEXT NOT NULL,
 progress INTEGER NOT NULL DEFAULT 0, stage TEXT NOT NULL DEFAULT '',
 config_json TEXT NOT NULL, error TEXT, cancel_requested INTEGER NOT NULL DEFAULT 0,
 started_at TEXT, finished_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 FOREIGN KEY(dataset_id) REFERENCES datasets(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS analysis_runs (
 id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL, job_id TEXT,
 owner_id TEXT REFERENCES users(id) ON DELETE RESTRICT,
 analysis_mode TEXT NOT NULL, config_json TEXT NOT NULL, result_json TEXT NOT NULL,
 created_at TEXT NOT NULL,
 FOREIGN KEY(dataset_id) REFERENCES datasets(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS reports (
 id TEXT PRIMARY KEY, run_id TEXT NOT NULL UNIQUE, dataset_id TEXT NOT NULL,
 owner_id TEXT REFERENCES users(id) ON DELETE RESTRICT,
 title TEXT NOT NULL, html_path TEXT, pdf_path TEXT, xlsx_path TEXT,
 created_at TEXT NOT NULL,
 FOREIGN KEY(run_id) REFERENCES analysis_runs(id) ON DELETE CASCADE,
 FOREIGN KEY(dataset_id) REFERENCES datasets(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS settings (
 key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_datasets_created ON datasets(created_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_runs_dataset_created ON analysis_runs(dataset_id, created_at);

CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);


"""


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def _add_column_if_missing(connection, table, column, declaration):
    existing = {
        row[1] for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
    }
    if column not in existing:
        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")


def init_db(path):
    """Create the schema and safely migrate pre-ownership databases in place."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        with conn:
            conn.executescript(SCHEMA)
            # ALTER TABLE keeps existing uploads, IDs, report files and history intact.
            owner_declaration = "TEXT REFERENCES users(id) ON DELETE RESTRICT"
            for table in ("datasets", "jobs", "analysis_runs", "reports"):
                _add_column_if_missing(conn, table, "owner_id", owner_declaration)
            _add_column_if_missing(conn, "jobs", "cancel_requested", "INTEGER NOT NULL DEFAULT 0")
            _add_column_if_missing(conn, "jobs", "started_at", "TEXT")
            _add_column_if_missing(conn, "jobs", "finished_at", "TEXT")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_datasets_owner_created "
                "ON datasets(owner_id, created_at DESC, id DESC)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_runs_owner_created "
                "ON analysis_runs(owner_id, created_at DESC)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_jobs_owner_created "
                "ON jobs(owner_id, created_at DESC)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_reports_owner_created "
                "ON reports(owner_id, created_at DESC)"
            )


@contextmanager
def connect(path):
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ensure_public_guest(path, guest_user_id):
    """Create a browser-session guest principal for anonymous public access.

    The caller supplies a random ID kept only in Flask's signed session cookie.
    Guest principals use a non-login auth provider and are always owner-scoped.
    """
    guest_user_id = str(guest_user_id or "").strip().lower()
    token = guest_user_id.removeprefix("guest_")
    if (
        not guest_user_id.startswith("guest_")
        or len(token) != 32
        or any(character not in "0123456789abcdef" for character in token)
    ):
        raise ValueError("A valid random public guest identifier is required.")

    digest = hashlib.sha256(token.encode("ascii")).hexdigest()
    email = f"guest-{digest}@anonymous.dataforge.invalid"
    with connect(path) as conn:
        conn.execute(
            """INSERT OR IGNORE INTO users
               (id,email,display_name,auth_provider,auth_subject,role,is_active,created_at)
               VALUES(?,?,?,'anonymous',?,'member',1,?)""",
            (guest_user_id, email, "Anonymous visitor", digest, now_iso()),
        )
    return guest_user_id


def ensure_basic_user(path, username):
    """Create the one shared-principal owner used by legacy Basic-auth mode.

    Existing unowned records are assigned once to this principal. Basic mode
    remains a single shared workspace; separate accounts use ACCESS_MODE=accounts.
    """
    normalized = str(username or "").strip().lower()
    if not normalized:
        raise ValueError("A Basic-auth username is required.")
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]
    user_id = f"basic_{digest}"
    email = f"basic-{digest}@basic.invalid"
    with connect(path) as conn:
        conn.execute(
            """INSERT OR IGNORE INTO users
               (id,email,display_name,auth_provider,auth_subject,role,is_active,created_at)
               VALUES(?,?,?,'basic',?,'admin',1,?)""",
            (user_id, email, normalized, normalized, now_iso()),
        )
        # Basic Auth is deliberately a single shared workspace. If an
        # operator rolls back from individual accounts to Basic mode, all
        # records become visible to that one shared principal. Returning to
        # accounts mode requires an explicit --claim-legacy reassignment.
        for table in ("datasets", "jobs", "analysis_runs", "reports"):
            conn.execute(
                f"UPDATE {table} SET owner_id=? WHERE owner_id IS NULL OR owner_id<>?",
                (user_id, user_id),
            )
    return user_id


def get_user_by_id(path, user_id):
    with connect(path) as conn:
        row = conn.execute(
            "SELECT id,email,display_name,auth_provider,role,is_active,"
            "session_version,created_at,last_login_at "
            "FROM users WHERE id=? AND is_active=1",
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


def mark_interrupted_jobs(path):
    """Record an explicit terminal outcome for work interrupted by a restart."""
    with connect(path) as conn:
        conn.execute(
            """UPDATE jobs
               SET status='failed', stage='interrupted', error=?,
                   progress=100, finished_at=?, updated_at=?
               WHERE status='running'""",
            (
                "Application restarted before this job completed. "
                "The analysis was not resumed; submit it again.",
                now_iso(),
                now_iso(),
            ),
        )
