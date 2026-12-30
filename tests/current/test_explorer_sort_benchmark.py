import pytest

from scripts.benchmark_explorer_sort import run_sort_benchmark


def test_disk_backed_sort_benchmark_generates_and_verifies_page():
    result = run_sort_benchmark(
        rows=1_200,
        columns=5,
        page_size=40,
        max_file_bytes=1024 * 1024,
    )

    assert result["fixture"]["rows"] == 1_200
    assert result["fixture"]["columns"] == 5
    assert result["result"]["rows_sorted"] == 1_200
    assert result["result"]["returned_rows"] == 40
    assert result["result"]["page_first_value"] == result["configuration"]["offset"]
    assert result["result"]["page_last_value"] == result["configuration"]["offset"] + 39
    assert result["result"]["wall_seconds"] > 0


def test_disk_backed_sort_benchmark_rejects_excessive_cells():
    with pytest.raises(ValueError, match="Total cells may not exceed"):
        run_sort_benchmark(rows=100_000, columns=26)


def test_disk_backed_sort_benchmark_rejects_file_ceiling():
    with pytest.raises(ValueError, match="above the configured benchmark ceiling"):
        run_sort_benchmark(rows=100, columns=4, max_file_bytes=10)


def test_disk_backed_sort_benchmark_rejects_invalid_page_size():
    with pytest.raises(ValueError, match="Page size must be between 1 and 200"):
        run_sort_benchmark(rows=100, columns=4, page_size=201)
