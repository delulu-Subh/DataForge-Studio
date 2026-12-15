"""Atomic active-analysis job capacity reservation regressions."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Barrier
import uuid

import pytest

from app.database import init_db
from app.repositories import ActiveJobLimitReached, Repository


def _seed_dataset(repository: Repository) -> None:
    now = datetime.now(timezone.utc).isoformat()
    repository.create_dataset(
        {
            "id": "capacity-dataset",
            "filename": "capacity.csv",
            "stored_name": "capacity.csv",
            "extension": "csv",
            "file_size": 1,
            "sha256": "test",
            "row_count": 1,
            "column_count": 1,
            "created_at": now,
            "profile": {"row_count": 1, "columns": []},
        }
    )


def _job(job_id: str) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    return {
        "id": job_id,
        "dataset_id": "capacity-dataset",
        "status": "queued",
        "progress": 0,
        "stage": "queued",
        "config": {},
        "created_at": now,
        "updated_at": now,
    }


def test_concurrent_reservations_never_exceed_active_job_limit(tmp_path):
    database = tmp_path / "capacity.sqlite3"
    init_db(database)
    seed_repository = Repository(database)
    _seed_dataset(seed_repository)

    callers = 24
    limit = 4
    barrier = Barrier(callers)

    def reserve_one(_index: int) -> str:
        # A fresh repository instance models independent request handlers and
        # prevents any process-local lock from making the test pass by itself.
        repository = Repository(database)
        job_id = uuid.uuid4().hex
        barrier.wait(timeout=15)
        try:
            repository.create_job(_job(job_id), max_active_jobs=limit)
            return "accepted"
        except ActiveJobLimitReached:
            return "rejected"

    with ThreadPoolExecutor(max_workers=callers) as pool:
        outcomes = list(pool.map(reserve_one, range(callers)))

    assert outcomes.count("accepted") == limit
    assert outcomes.count("rejected") == callers - limit
    assert seed_repository.count_active_jobs() == limit


def test_existing_queued_and_running_jobs_consume_capacity(tmp_path):
    database = tmp_path / "capacity.sqlite3"
    init_db(database)
    repository = Repository(database)
    _seed_dataset(repository)
    repository.create_job(_job("queued-job"))
    running = _job("running-job")
    running.update(status="running", stage="analysis")
    repository.create_job(running)

    with pytest.raises(ActiveJobLimitReached) as error:
        repository.create_job(_job("overflow-job"), max_active_jobs=2)

    assert error.value.limit == 2
    assert error.value.active_count == 2
    assert repository.count_active_jobs() == 2


def test_terminal_jobs_do_not_consume_capacity(tmp_path):
    database = tmp_path / "capacity.sqlite3"
    init_db(database)
    repository = Repository(database)
    _seed_dataset(repository)
    finished = _job("finished-job")
    finished.update(status="completed", stage="completed")
    repository.create_job(finished)

    created = repository.create_job(_job("new-job"), max_active_jobs=1)

    assert created is None
    assert repository.count_active_jobs() == 1


def test_capacity_limit_must_be_a_positive_integer(tmp_path):
    database = tmp_path / "capacity.sqlite3"
    init_db(database)
    repository = Repository(database)
    _seed_dataset(repository)

    for invalid in (0, -1, True, "invalid", 1.5):
        with pytest.raises(ValueError, match="positive integer"):
            repository.create_job(_job(f"invalid-{uuid.uuid4().hex}"), max_active_jobs=invalid)
