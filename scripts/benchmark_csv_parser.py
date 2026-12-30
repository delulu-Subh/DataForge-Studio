"""Run a bounded, reproducible concurrent CSV parser benchmark.

The benchmark creates or uses a local CSV fixture and calls the same bounded
reader used by upload and analysis paths. It never sends traffic to a deployed
service. Python allocation peaks are reported separately from native NumPy/
Pandas allocations, which tracemalloc does not fully observe.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import tempfile
import time
import tracemalloc
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from app.data.readers import read_dataset


def generate_csv(path: str | Path, *, rows: int, columns: int) -> int:
    """Stream a deterministic numeric CSV fixture to disk and return its bytes."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    header = [f"field_{index + 1:03d}" for index in range(columns)]

    with destination.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(header)
        for row_index in range(rows):
            writer.writerow(
                [row_index * (column_index + 1) for column_index in range(columns)]
            )

    return destination.stat().st_size


def _percentile(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, math.ceil((percentile / 100.0) * len(ordered)))
    return ordered[min(len(ordered), rank) - 1]


def _read_once(
    path: Path,
    *,
    expected_rows: int,
    expected_columns: int,
    max_file_bytes: int,
    max_total_cells: int,
) -> dict[str, Any]:
    started = time.perf_counter()
    frame = read_dataset(
        path,
        extension="csv",
        max_rows=expected_rows,
        max_columns=expected_columns,
        max_total_cells=max_total_cells,
        max_file_bytes=max_file_bytes,
        max_field_chars=1_048_576,
        max_record_bytes=8_388_608,
    )
    elapsed = time.perf_counter() - started
    actual_rows, actual_columns = frame.shape
    if actual_rows != expected_rows or actual_columns != expected_columns:
        raise RuntimeError(
            "Benchmark parser returned an unexpected shape: "
            f"{actual_rows}x{actual_columns}, expected "
            f"{expected_rows}x{expected_columns}."
        )
    return {
        "seconds": elapsed,
        "rows": int(actual_rows),
        "columns": int(actual_columns),
    }


def run_benchmark(
    path: str | Path,
    *,
    expected_rows: int,
    expected_columns: int,
    concurrency: int,
    iterations: int,
    max_file_bytes: int,
) -> dict[str, Any]:
    """Measure sequential and contended parsing of one immutable fixture."""
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    if expected_rows < 1 or expected_columns < 1:
        raise ValueError("Expected rows and columns must be positive.")
    if expected_rows > 250_000:
        raise ValueError("Expected rows must not exceed 250,000.")
    if expected_columns > 100:
        raise ValueError("Expected columns must not exceed 100.")
    if not 1 <= concurrency <= 16:
        raise ValueError("Concurrency must be between 1 and 16.")
    if not 1 <= iterations <= 20:
        raise ValueError("Iterations must be between 1 and 20.")

    file_bytes = source.stat().st_size
    if file_bytes > max_file_bytes:
        raise ValueError(
            f"Fixture is {file_bytes:,} bytes, above the configured "
            f"benchmark ceiling of {max_file_bytes:,} bytes."
        )
    total_cells = expected_rows * expected_columns
    if total_cells > 2_500_000:
        raise ValueError(
            "Benchmark dimensions exceed 2,500,000 cells. Reduce rows or columns."
        )

    # Warm one reader call so first-import/setup cost does not pollute samples.
    _read_once(
        source,
        expected_rows=expected_rows,
        expected_columns=expected_columns,
        max_file_bytes=max_file_bytes,
        max_total_cells=total_cells,
    )

    sequential_samples: list[float] = []
    tracemalloc.start()
    for _ in range(iterations):
        result = _read_once(
            source,
            expected_rows=expected_rows,
            expected_columns=expected_columns,
            max_file_bytes=max_file_bytes,
            max_total_cells=total_cells,
        )
        sequential_samples.append(result["seconds"])
    _, sequential_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    concurrent_tasks = concurrency * iterations
    concurrent_samples: list[float] = []
    tracemalloc.start()
    concurrent_started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        futures = [
            executor.submit(
                _read_once,
                source,
                expected_rows=expected_rows,
                expected_columns=expected_columns,
                max_file_bytes=max_file_bytes,
                max_total_cells=total_cells,
            )
            for _ in range(concurrent_tasks)
        ]
        for future in as_completed(futures):
            concurrent_samples.append(future.result()["seconds"])
    concurrent_wall = time.perf_counter() - concurrent_started
    _, concurrent_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    total_bytes = file_bytes * concurrent_tasks
    return {
        "fixture": {
            "path": str(source),
            "bytes": file_bytes,
            "rows": expected_rows,
            "columns": expected_columns,
            "cells": total_cells,
        },
        "configuration": {
            "concurrency": concurrency,
            "iterations_per_worker": iterations,
            "concurrent_tasks": concurrent_tasks,
            "max_file_bytes": max_file_bytes,
        },
        "sequential": {
            "samples": iterations,
            "median_seconds": statistics.median(sequential_samples),
            "p95_seconds": _percentile(sequential_samples, 95),
            "peak_python_allocation_bytes": sequential_peak,
        },
        "concurrent": {
            "tasks": concurrent_tasks,
            "wall_seconds": concurrent_wall,
            "tasks_per_second": concurrent_tasks / concurrent_wall if concurrent_wall else 0,
            "input_mib_per_second": (
                total_bytes / (1024 * 1024) / concurrent_wall
                if concurrent_wall else 0
            ),
            "median_task_seconds": statistics.median(concurrent_samples),
            "p95_task_seconds": _percentile(concurrent_samples, 95),
            "peak_python_allocation_bytes": concurrent_peak,
        },
        "notes": [
            "Uses app.data.readers.read_dataset, the bounded CSV parser used by the application.",
            "Runs locally against one immutable fixture; it does not contact a deployed service.",
            "tracemalloc excludes or undercounts some native Pandas and NumPy allocations.",
            "Results are directional benchmarks, not a production capacity or SLA claim.",
        ],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="Existing CSV fixture; omit to generate one.")
    parser.add_argument("--rows", type=int, default=25_000)
    parser.add_argument("--columns", type=int, default=8)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--iterations", type=int, default=2)
    parser.add_argument("--max-file-bytes", type=int, default=64 * 1024 * 1024)
    parser.add_argument("--keep-fixture", action="store_true")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.rows < 1 or args.rows > 250_000:
        raise SystemExit("--rows must be between 1 and 250000.")
    if args.columns < 1 or args.columns > 100:
        raise SystemExit("--columns must be between 1 and 100.")
    if args.rows * args.columns > 2_500_000:
        raise SystemExit("Fixture dimensions may not exceed 2,500,000 cells.")
    if args.max_file_bytes < 1:
        raise SystemExit("--max-file-bytes must be positive.")

    temporary = None
    try:
        if args.input:
            source = args.input.expanduser().resolve()
            if source.suffix.lower() != ".csv":
                raise SystemExit("--input must point to a .csv file.")
            # For custom fixtures the caller supplies dimensions explicitly.
        elif args.keep_fixture:
            source = Path.cwd() / "dataforge-parser-benchmark.csv"
            if source.exists():
                raise SystemExit(
                    f"Refusing to overwrite existing fixture: {source}. "
                    "Choose another directory or move the file yourself."
                )
            generate_csv(source, rows=args.rows, columns=args.columns)
        else:
            temporary = tempfile.TemporaryDirectory(prefix="dataforge-parser-bench-")
            source = Path(temporary.name) / "fixture.csv"
            generate_csv(source, rows=args.rows, columns=args.columns)

        if args.input:
            # The supplied CSV is validated against the explicitly declared shape.
            if not source.is_file():
                raise FileNotFoundError(source)

        result = run_benchmark(
            source,
            expected_rows=args.rows,
            expected_columns=args.columns,
            concurrency=args.concurrency,
            iterations=args.iterations,
            max_file_bytes=args.max_file_bytes,
        )
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print("DataForge bounded CSV parser benchmark")
            print(f"Fixture: {result['fixture']['rows']:,} x {result['fixture']['columns']:,} "
                  f"({result['fixture']['bytes']:,} bytes)")
            print(f"Sequential median: {result['sequential']['median_seconds']:.3f}s; "
                  f"p95: {result['sequential']['p95_seconds']:.3f}s")
            print(f"Concurrent: {result['configuration']['concurrent_tasks']} tasks, "
                  f"{result['configuration']['concurrency']} workers, "
                  f"{result['concurrent']['wall_seconds']:.3f}s wall")
            print(f"Throughput: {result['concurrent']['tasks_per_second']:.2f} parses/s; "
                  f"{result['concurrent']['input_mib_per_second']:.2f} MiB/s")
            print("Memory note: tracemalloc excludes some native Pandas/NumPy allocations.")
        return 0
    finally:
        if temporary is not None:
            temporary.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
