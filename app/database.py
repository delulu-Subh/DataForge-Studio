import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS datasets (
 id TEXT PRIMARY KEY, filename TEXT NOT NULL, stored_name TEXT NOT NULL,
 extension TEXT NOT NULL, file_size INTEGER NOT NULL, sha256 TEXT NOT NULL,
 row_count INTEGER NOT NULL, column_count INTEGER NOT NULL, created_at TEXT NOT NULL,
 profile_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
 id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL, status TEXT NOT NULL,
 progress INTEGER NOT NULL DEFAULT 0, stage TEXT NOT NULL DEFAULT '',
 config_json TEXT NOT NULL, error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
 FOREIGN KEY(dataset_id) REFERENCES datasets(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS analysis_runs (
 id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL, job_id TEXT,
 analysis_mode TEXT NOT NULL, config_json TEXT NOT NULL, result_json TEXT NOT NULL,
 created_at TEXT NOT NULL,
 FOREIGN KEY(dataset_id) REFERENCES datasets(id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS reports (
 id TEXT PRIMARY KEY, run_id TEXT NOT NULL UNIQUE, dataset_id TEXT NOT NULL,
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


def init_db(path):
    """Create the database schema and always release the SQLite handle.

    ``sqlite3.Connection`` as a context manager controls transaction
    commit/rollback; it does not close the connection.  The outer ``closing``
    context owns the connection lifetime while the inner context preserves
    the original transaction semantics.
    """
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as conn:
        with conn:
            conn.executescript(SCHEMA)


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


def mark_interrupted_jobs(path):
    with connect(path) as conn:
        conn.execute("UPDATE jobs SET status='failed', stage='interrupted', error='Application restarted before this job completed.', updated_at=? WHERE status IN ('queued','running')", (now_iso(),))
