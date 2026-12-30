from datetime import datetime, timedelta, timezone
from threading import Event, Thread
import time

from flask import Flask

from app.database import connect, init_db
from app.maintenance import (
    run_guest_retention_sweep,
    run_periodic_maintenance_loop,
    start_guest_retention_worker,
    stop_guest_retention_worker,
)


def _seed_old_anonymous_user(database):
    old = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat()
    with connect(database) as connection:
        connection.execute(
            """INSERT INTO users
               (id,email,auth_provider,role,is_active,created_at,last_seen_at)
               VALUES(?,?,'anonymous','member',1,?,?)""",
            ("guest_old", "old-guest@example.invalid", old, old),
        )


def test_periodic_maintenance_loop_runs_after_startup_delay_and_stops():
    stop_event = Event()
    called = Event()
    calls = []

    def callback():
        calls.append("run")
        called.set()
        stop_event.set()

    thread = Thread(
        target=run_periodic_maintenance_loop,
        kwargs={
            "stop_event": stop_event,
            "callback": callback,
            "initial_delay_seconds": 0,
            "interval_seconds": 3600,
        },
    )
    thread.start()
    assert called.wait(2)
    thread.join(2)

    assert not thread.is_alive()
    assert calls == ["run"]


def test_periodic_maintenance_loop_survives_one_failed_sweep():
    stop_event = Event()
    called_twice = Event()
    calls = []

    def callback():
        calls.append("run")
        if len(calls) == 1:
            raise RuntimeError("simulated maintenance error")
        called_twice.set()
        stop_event.set()

    thread = Thread(
        target=run_periodic_maintenance_loop,
        kwargs={
            "stop_event": stop_event,
            "callback": callback,
            "initial_delay_seconds": 0,
            "interval_seconds": 0.01,
        },
    )
    thread.start()
    assert called_twice.wait(2)
    thread.join(2)

    assert not thread.is_alive()
    assert calls == ["run", "run"]


def test_guest_retention_sweep_runs_expiry_and_file_cleanup(tmp_path):
    database = tmp_path / "dataforge.sqlite3"
    init_db(database)
    _seed_old_anonymous_user(database)
    roots = {
        "uploads": tmp_path / "uploads",
        "reports": tmp_path / "reports",
        "runs": tmp_path / "runs",
    }
    for root in roots.values():
        root.mkdir()

    result = run_guest_retention_sweep(
        database,
        roots,
        retention_days=30,
        workspace_limit=5,
        cleanup_limit=10,
    )

    assert result["expiry"]["expired_workspaces"] == 1
    assert result["expiry"]["deferred_active_workspaces"] == 0
    assert result["cleanup"]["processed"] == 0
    assert result["cleanup"]["failed"] == 0
    with connect(database) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM users WHERE auth_provider='anonymous'"
        ).fetchone()[0] == 0


def test_opt_in_worker_runs_on_shared_database_and_can_be_stopped(tmp_path):
    database = tmp_path / "worker.sqlite3"
    init_db(database)
    _seed_old_anonymous_user(database)
    roots = {
        "uploads": tmp_path / "uploads",
        "reports": tmp_path / "reports",
        "runs": tmp_path / "runs",
    }
    for root in roots.values():
        root.mkdir()

    app = Flask("maintenance-worker-test")
    app.config.update(
        MAINTENANCE_WORKER_ENABLED=True,
        MAINTENANCE_INITIAL_DELAY_SECONDS=0,
        MAINTENANCE_INTERVAL_SECONDS=3600,
        MAINTENANCE_BATCH_LIMIT=5,
        GUEST_RETENTION_DAYS=30,
        DATABASE_PATH=str(database),
        UPLOAD_FOLDER=str(roots["uploads"]),
        REPORT_FOLDER=str(roots["reports"]),
        RUN_FOLDER=str(roots["runs"]),
    )

    state = start_guest_retention_worker(app)
    assert state is not None
    deadline = time.monotonic() + 3
    expired = False
    while time.monotonic() < deadline:
        with connect(database) as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM users WHERE id='guest_old'"
            ).fetchone()[0]
        if count == 0:
            expired = True
            break
        time.sleep(0.02)

    assert expired
    assert stop_guest_retention_worker(app, timeout=2) is True
    assert "dataforge_guest_retention_worker" not in app.extensions


def test_worker_is_disabled_when_setting_is_false():
    app = Flask("maintenance-worker-disabled")
    app.config["MAINTENANCE_WORKER_ENABLED"] = False

    assert start_guest_retention_worker(app) is None
    assert "dataforge_guest_retention_worker" not in app.extensions
