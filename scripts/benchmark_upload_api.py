"""Exercise concurrent multipart uploads against an isolated local Flask app.

This benchmark uses Flask's in-process test client and the real public upload
route. It creates temporary SQLite/filesystem storage, never contacts a
deployed service, and removes the temporary workspace when the run completes.
"""
from __future__ import annotations

import argparse
import io
import json
import math
import statistics
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from threading import Barrier
from typing import Any

from app import create_app

if __package__:
    from .benchmark_csv_parser import generate_csv
else:
    from benchmark_csv_parser import generate_csv


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil(percentile / 100.0 * len(ordered)))
    return ordered[min(rank, len(ordered)) - 1]


def _app_config(root: Path, *, rows: int, columns: int, file_bytes: int,
                concurrency: int, iterations: int, max_file_bytes: int) -> dict[str, Any]:
    instance = root / "instance"
    total_requests = concurrency * iterations
    budget = max(500, total_requests * 4 + concurrency * 4)
    return {
        "TESTING": True,
        "ENVIRONMENT": "development",
        "ACCESS_MODE": "public",
        "CSRF_ENABLED": True,
        "BASE_DIR": str(root),
        "INSTANCE_DIR": str(instance),
        "DATABASE_PATH": str(instance / "database" / "dataforge.sqlite3"),
        "UPLOAD_FOLDER": str(instance / "uploads"),
        "DATASET_FOLDER": str(instance / "datasets"),
        "PROFILE_FOLDER": str(instance / "profiles"),
        "RUN_FOLDER": str(instance / "analysis_runs"),
        "REPORT_FOLDER": str(instance / "reports"),
        "EXPORT_FOLDER": str(instance / "exports"),
        "CHART_FOLDER": str(instance / "charts"),
        "TEMP_FOLDER": str(instance / "temporary"),
        "LOG_FOLDER": str(instance / "logs"),
        "MODEL_REGISTRY_FOLDER": str(instance / "model_registry"),
        "BATCH_INFERENCE_FOLDER": str(instance / "batch_inference"),
        "ADVANCED_WORKSPACE_FOLDER": str(instance / "advanced_workspaces"),
        "MAX_CONTENT_LENGTH": max_file_bytes + 1024 * 1024,
        "MAX_ROWS": rows,
        "MAX_COLUMNS": columns,
        "MAX_TOTAL_CELLS": rows * columns,
        "MAX_FIELD_CHARS": 1_048_576,
        "MAX_RECORD_BYTES": 8_388_608,
        "MAX_ARCHIVE_ENTRIES": 10_000,
        "MAX_EXPANDED_BYTES": 64 * 1024 * 1024,
        "MAX_COMPRESSION_RATIO": 1_000,
        "PUBLIC_GUEST_CREATIONS_PER_HOUR": max(100, concurrency * 4),
        "PUBLIC_API_REQUESTS_PER_MINUTE": budget,
        "MAX_DATASETS_PER_GUEST": iterations + 2,
        "MAX_STORAGE_BYTES_PER_GUEST": file_bytes * (iterations + 2) + 1024 * 1024,
        "MAX_TOTAL_STORAGE_BYTES": file_bytes * total_requests + 4 * 1024 * 1024,
        "MAX_ANALYSIS_RUNS_PER_GUEST": 10,
        "MAX_TOTAL_ANALYSIS_RUNS": 100,
        "GUEST_RETENTION_DAYS": 30,
        "JOB_WORKERS": 1,
        "MAX_ACTIVE_JOBS": 1,
    }


def run_upload_benchmark(
    *,
    rows: int = 10_000,
    columns: int = 8,
    concurrency: int = 4,
    iterations: int = 1,
    max_file_bytes: int = 32 * 1024 * 1024,
    input_path: str | Path | None = None,
) -> dict[str, Any]:
    """Benchmark concurrent POST /api/v1/datasets/upload requests locally."""
    if not 1 <= rows <= 100_000:
        raise ValueError("Rows must be between 1 and 100,000.")
    if not 1 <= columns <= 100:
        raise ValueError("Columns must be between 1 and 100.")
    if rows * columns > 2_500_000:
        raise ValueError("Total cells may not exceed 2,500,000.")
    if not 1 <= concurrency <= 16:
        raise ValueError("Concurrency must be between 1 and 16.")
    if not 1 <= iterations <= 10:
        raise ValueError("Iterations must be between 1 and 10.")
    if max_file_bytes < 1:
        raise ValueError("Maximum file size must be positive.")

    with tempfile.TemporaryDirectory(prefix="dataforge-upload-load-") as temporary:
        root = Path(temporary)
        if input_path is None:
            fixture = root / "fixture.csv"
            generate_csv(fixture, rows=rows, columns=columns)
        else:
            fixture = Path(input_path).expanduser().resolve()
            if fixture.suffix.lower() != ".csv":
                raise ValueError("Input fixture must be a .csv file.")

        if not fixture.is_file():
            raise FileNotFoundError(fixture)
        file_size = fixture.stat().st_size
        if file_size > max_file_bytes:
            raise ValueError(
                f"Fixture is {file_size:,} bytes, above the configured "
                f"upload benchmark ceiling of {max_file_bytes:,} bytes."
            )
        payload = fixture.read_bytes()
        app = create_app(_app_config(
            root,
            rows=rows,
            columns=columns,
            file_bytes=file_size,
            concurrency=concurrency,
            iterations=iterations,
            max_file_bytes=max_file_bytes,
        ))

        barrier = Barrier(concurrency + 1)

        def upload_worker(worker_index: int) -> list[dict[str, Any]]:
            client = app.test_client()
            landing = client.get("/datasets")
            if landing.status_code != 200:
                raise RuntimeError(
                    f"Worker {worker_index}: workspace initialization returned "
                    f"HTTP {landing.status_code}."
                )
            with client.session_transaction() as session:
                csrf_token = session.get("_dataforge_csrf_token")
            if not isinstance(csrf_token, str) or not csrf_token:
                raise RuntimeError(
                    f"Worker {worker_index}: CSRF token was not initialized."
                )

            barrier.wait(timeout=30)
            samples: list[dict[str, Any]] = []
            for iteration in range(iterations):
                started = time.perf_counter()
                response = client.post(
                    "/api/v1/datasets/upload",
                    data={
                        "file": (
                            io.BytesIO(payload),
                            f"benchmark-{worker_index}-{iteration}.csv",
                        )
                    },
                    content_type="multipart/form-data",
                    headers={"X-CSRFToken": csrf_token},
                )
                elapsed = time.perf_counter() - started
                if response.status_code != 201:
                    try:
                        detail = response.get_json()
                    except Exception:
                        detail = response.get_data(as_text=True)[:500]
                    raise RuntimeError(
                        f"Worker {worker_index} upload {iteration + 1} returned "
                        f"HTTP {response.status_code}: {detail!r}"
                    )
                body = response.get_json()
                dataset = body.get("dataset") if isinstance(body, dict) else None
                if not isinstance(dataset, dict) or not dataset.get("id"):
                    raise RuntimeError(
                        f"Worker {worker_index}: upload response omitted dataset ID."
                    )
                samples.append({
                    "seconds": elapsed,
                    "dataset_id": dataset["id"],
                    "rows": dataset.get("row_count"),
                    "columns": dataset.get("column_count"),
                })
            return samples

        all_samples: list[dict[str, Any]] = []
        started = time.perf_counter()
        try:
            with ThreadPoolExecutor(max_workers=concurrency) as executor:
                futures = [
                    executor.submit(upload_worker, worker)
                    for worker in range(concurrency)
                ]
                barrier.wait(timeout=30)
                for future in as_completed(futures):
                    all_samples.extend(future.result())
            wall_seconds = time.perf_counter() - started

            total_uploads = concurrency * iterations
            durations = [item["seconds"] for item in all_samples]
            unique_ids = {item["dataset_id"] for item in all_samples}
            if len(all_samples) != total_uploads or len(unique_ids) != total_uploads:
                raise RuntimeError("Upload benchmark did not persist every unique dataset.")

            return {
                "fixture": {
                    "bytes": file_size,
                    "rows": rows,
                    "columns": columns,
                    "cells": rows * columns,
                },
                "configuration": {
                    "concurrency": concurrency,
                    "iterations_per_guest": iterations,
                    "total_uploads": total_uploads,
                    "max_file_bytes": max_file_bytes,
                },
                "results": {
                    "successful_uploads": len(all_samples),
                    "failed_uploads": 0,
                    "wall_seconds": wall_seconds,
                    "uploads_per_second": total_uploads / wall_seconds if wall_seconds else 0,
                    "input_mib_per_second": (
                        file_size * total_uploads / (1024 * 1024) / wall_seconds
                        if wall_seconds else 0
                    ),
                    "median_request_seconds": statistics.median(durations),
                    "p95_request_seconds": _percentile(durations, 95),
                    "unique_datasets_persisted": len(unique_ids),
                },
                "notes": [
                    "Uses Flask's in-process test client and the real public multipart upload route.",
                    "Includes test-client session setup, CSRF, guest creation, IP throttling, parsing, profiling and SQLite metadata persistence.",
                    "Uses temporary SQLite and filesystem storage; it never contacts a deployed service.",
                    "Does not measure production WSGI, reverse-proxy, network, disk hardware or cloud-instance behavior.",
                    "Results are directional local measurements, not a production capacity or SLA claim.",
                ],
            }
        finally:
            manager = app.extensions.get("dataforge_jobs")
            if manager is not None:
                manager.executor.shutdown(wait=True, cancel_futures=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="Existing CSV fixture; omit to generate one.")
    parser.add_argument("--rows", type=int, default=10_000)
    parser.add_argument("--columns", type=int, default=8)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--iterations", type=int, default=1)
    parser.add_argument("--max-file-bytes", type=int, default=32 * 1024 * 1024)
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = run_upload_benchmark(
            rows=args.rows,
            columns=args.columns,
            concurrency=args.concurrency,
            iterations=args.iterations,
            max_file_bytes=args.max_file_bytes,
            input_path=args.input,
        )
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from exc

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print("DataForge local multipart upload benchmark")
        print(f"Fixture: {result['fixture']['rows']:,} x "
              f"{result['fixture']['columns']:,} ({result['fixture']['bytes']:,} bytes)")
        print(f"Uploads: {result['results']['successful_uploads']} successful; "
              f"{result['results']['failed_uploads']} failed")
        print(f"Wall time: {result['results']['wall_seconds']:.3f}s; "
              f"throughput: {result['results']['uploads_per_second']:.2f} uploads/s")
        print(f"Request median: {result['results']['median_request_seconds']:.3f}s; "
              f"p95: {result['results']['p95_request_seconds']:.3f}s")
        print("Runs against a temporary local app; no deployed service is contacted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
