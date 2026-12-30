from pathlib import Path

import pytest

from scripts.benchmark_upload_pipeline import (
    generate_csv,
    run_benchmark,
)


def test_parser_benchmark_generates_fixture_and_runs_concurrently(tmp_path):
    fixture = tmp_path / "synthetic.csv"
    size = generate_csv(fixture, rows=120, columns=5)

    result = run_benchmark(
        fixture,
        expected_rows=120,
        expected_columns=5,
        concurrency=2,
        iterations=2,
        max_file_bytes=1024 * 1024,
    )

    assert size == fixture.stat().st_size
    assert result["fixture"]["rows"] == 120
    assert result["fixture"]["columns"] == 5
    assert result["configuration"]["concurrent_tasks"] == 4
    assert result["concurrent"]["tasks"] == 4
    assert result["concurrent"]["tasks_per_second"] > 0
    assert result["sequential"]["median_seconds"] > 0
    assert result["sequential"]["peak_python_allocation_bytes"] > 0


def test_parser_benchmark_rejects_file_above_safety_ceiling(tmp_path):
    fixture = tmp_path / "large.csv"
    generate_csv(fixture, rows=100, columns=4)

    with pytest.raises(ValueError, match="above the configured benchmark ceiling"):
        run_benchmark(
            fixture,
            expected_rows=100,
            expected_columns=4,
            concurrency=1,
            iterations=1,
            max_file_bytes=10,
        )


def test_parser_benchmark_rejects_unbounded_dimensions(tmp_path):
    fixture = tmp_path / "small.csv"
    generate_csv(fixture, rows=10, columns=2)

    with pytest.raises(ValueError, match="2,500,000 cells"):
        run_benchmark(
            fixture,
            expected_rows=2_500_001,
            expected_columns=1,
            concurrency=1,
            iterations=1,
            max_file_bytes=1024 * 1024,
        )


def test_parser_benchmark_rejects_invalid_concurrency(tmp_path):
    fixture = tmp_path / "small.csv"
    generate_csv(fixture, rows=10, columns=2)

    with pytest.raises(ValueError, match="between 1 and 16"):
        run_benchmark(
            fixture,
            expected_rows=10,
            expected_columns=2,
            concurrency=17,
            iterations=1,
            max_file_bytes=1024 * 1024,
        )
