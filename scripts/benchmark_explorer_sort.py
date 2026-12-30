"""Benchmark the disk-backed numeric CSV sort path without a deployed service."""
from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any

from app.data.readers import read_csv_sorted_page

if __package__:
    from .benchmark_csv_parser import generate_csv
else:
    from benchmark_csv_parser import generate_csv


def run_sort_benchmark(
    *,
    rows: int = 25_000,
    columns: int = 8,
    page_size: int = 100,
    max_file_bytes: int = 64 * 1024 * 1024,
) -> dict[str, Any]:
    """Generate a numeric CSV, sort globally via SQLite index and fetch one page."""
    if not 1 <= rows <= 100_000:
        raise ValueError("Rows must be between 1 and 100,000.")
    if not 1 <= columns <= 50:
        raise ValueError("Columns must be between 1 and 50.")
    if rows * columns > 2_500_000:
        raise ValueError("Total cells may not exceed 2,500,000.")
    if not 1 <= page_size <= 200:
        raise ValueError("Page size must be between 1 and 200.")
    if max_file_bytes < 1:
        raise ValueError("Maximum file size must be positive.")

    with tempfile.TemporaryDirectory(prefix="dataforge-sort-benchmark-") as temporary:
        root = Path(temporary)
        fixture = root / "numeric.csv"
        file_bytes = generate_csv(fixture, rows=rows, columns=columns)
        if file_bytes > max_file_bytes:
            raise ValueError(
                f"Generated fixture is {file_bytes:,} bytes, above the configured "
                f"benchmark ceiling of {max_file_bytes:,} bytes."
            )

        offset = max(0, (rows - page_size) // 2)
        options = {
            "max_rows": rows,
            "max_columns": columns,
            "max_total_cells": rows * columns,
            "max_file_bytes": max_file_bytes,
            "max_field_chars": 1_048_576,
            "max_record_bytes": 8_388_608,
        }

        tracemalloc.start()
        started = time.perf_counter()
        frame, total_rows = read_csv_sorted_page(
            fixture,
            "csv",
            sort_by="field_001",
            ascending=True,
            offset=offset,
            limit=page_size,
            dtype_map={"field_001": "int64"},
            reader_options=options,
            temp_dir=root,
        )
        elapsed = time.perf_counter() - started
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        actual = [int(value) for value in frame["field_001"].tolist()]
        expected = list(range(offset, min(rows, offset + page_size)))
        if total_rows != rows or actual != expected:
            raise RuntimeError(
                "Disk-backed sort returned an unexpected page: "
                f"rows={total_rows}, values={actual[:5]!r}."
            )

        return {
            "fixture": {
                "bytes": file_bytes,
                "rows": rows,
                "columns": columns,
                "cells": rows * columns,
            },
            "configuration": {
                "sort_column": "field_001",
                "direction": "asc",
                "offset": offset,
                "page_size": page_size,
            },
            "result": {
                "rows_sorted": total_rows,
                "returned_rows": len(frame),
                "wall_seconds": elapsed,
                "rows_per_second": total_rows / elapsed if elapsed else 0,
                "python_peak_allocation_bytes": peak_bytes,
                "page_first_value": actual[0] if actual else None,
                "page_last_value": actual[-1] if actual else None,
            },
            "notes": [
                "Uses read_csv_sorted_page and a temporary SQLite sort index; source rows are reread for the requested page.",
                "Only Python-managed allocations are measured; tracemalloc excludes or undercounts native Pandas/NumPy allocations and SQLite cache.",
                "The fixture and sort index live under a temporary directory and are removed at exit.",
                "This local single-request benchmark does not measure production WSGI, cloud disk or concurrent-user capacity.",
            ],
        }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=25_000)
    parser.add_argument("--columns", type=int, default=8)
    parser.add_argument("--page-size", type=int, default=100)
    parser.add_argument("--max-file-bytes", type=int, default=64 * 1024 * 1024)
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result = run_sort_benchmark(
        rows=args.rows,
        columns=args.columns,
        page_size=args.page_size,
        max_file_bytes=args.max_file_bytes,
    )
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print("DataForge disk-backed CSV sort benchmark")
        print(f"Fixture: {result['fixture']['rows']:,} rows x "
              f"{result['fixture']['columns']:,} columns ({result['fixture']['bytes']:,} bytes)")
        print(f"Sorted {result['result']['rows_sorted']:,} rows in "
              f"{result['result']['wall_seconds']:.3f}s "
              f"({result['result']['rows_per_second']:.0f} rows/s)")
        print(f"Page: {result['configuration']['offset']:,}–"
              f"{result['configuration']['offset'] + result['result']['returned_rows'] - 1:,}; "
              f"values {result['result']['page_first_value']}..{result['result']['page_last_value']}")
        print("Directional local benchmark only; not a production capacity claim.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
