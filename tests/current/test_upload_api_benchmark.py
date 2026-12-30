import pytest

from scripts.benchmark_upload_api import run_upload_benchmark


def test_upload_api_benchmark_uses_real_route_and_persists_unique_datasets():
    result = run_upload_benchmark(
        rows=20,
        columns=4,
        concurrency=2,
        iterations=2,
        max_file_bytes=1024 * 1024,
    )

    assert result["configuration"]["total_uploads"] == 4
    assert result["results"]["successful_uploads"] == 4
    assert result["results"]["failed_uploads"] == 0
    assert result["results"]["unique_datasets_persisted"] == 4
    assert result["results"]["uploads_per_second"] > 0
    assert result["results"]["median_request_seconds"] > 0
    assert any("real public multipart upload route" in note for note in result["notes"])


def test_upload_api_benchmark_rejects_fixture_above_byte_ceiling():
    with pytest.raises(ValueError, match="above the configured upload benchmark ceiling"):
        run_upload_benchmark(
            rows=20,
            columns=4,
            concurrency=2,
            iterations=1,
            max_file_bytes=1,
        )


def test_upload_api_benchmark_rejects_unsafe_dimensions():
    with pytest.raises(ValueError, match="Total cells may not exceed"):
        run_upload_benchmark(
            rows=100_000,
            columns=26,
            concurrency=1,
            iterations=1,
            max_file_bytes=1024 * 1024,
        )


def test_upload_api_benchmark_rejects_concurrency_above_limit():
    with pytest.raises(ValueError, match="Concurrency must be between 1 and 16"):
        run_upload_benchmark(
            rows=10,
            columns=2,
            concurrency=17,
            iterations=1,
            max_file_bytes=1024 * 1024,
        )
