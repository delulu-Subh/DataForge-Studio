"""Run a deterministic, size-bounded mutation campaign against tabular readers."""
from __future__ import annotations

import argparse
import csv
import io
import json
import random
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

from app.data.readers import DatasetReadError, read_dataset


_FORMATS = ("csv", "json", "jsonl")
_MUTATION_BYTES = (b"\x00", b"\xff", b'"', b",", b"\n", b"}", b"]", b":", b"\\", b"\xfe")


def _seed_payload(extension: str, rng: random.Random) -> bytes:
    columns = rng.randint(1, 8)
    rows = rng.randint(1, 45)
    names = [f"field_{rng.randint(1, max(2, columns))}" for _ in range(columns)]

    if extension == "csv":
        stream = io.StringIO(newline="")
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(names)
        for row_index in range(rows):
            writer.writerow([
                rng.choice((
                    "",
                    "plain",
                    "comma,value",
                    '"quoted"',
                    "line\nbreak",
                    "λ-unicode",
                    str(row_index),
                    str(rng.randint(-100_000, 100_000)),
                ))
                for _ in range(columns)
            ])
        return stream.getvalue().encode("utf-8")

    records = []
    for row_index in range(rows):
        record = {
            name: rng.choice((
                None,
                "",
                "plain",
                'quote " and slash \\',
                "unicode-λ",
                row_index,
                rng.randint(-100_000, 100_000),
                [row_index, "nested"],
            ))
            for name in names
        }
        records.append(record)

    if extension == "jsonl":
        return b"".join(
            (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")
            for record in records
        )
    return json.dumps({"data": records}, ensure_ascii=False).encode("utf-8")


def _mutate(payload: bytes, rng: random.Random, max_file_bytes: int) -> bytes:
    """Apply one or more deterministic corruption/edge-case operations."""
    result = payload
    for _ in range(rng.randint(1, 3)):
        operation = rng.randrange(5)
        if operation == 0 and result:
            offset = rng.randrange(len(result))
            replacement = rng.choice(_MUTATION_BYTES)
            result = result[:offset] + replacement + result[offset + 1:]
        elif operation == 1 and result:
            result = result[:rng.randrange(len(result) + 1)]
        elif operation == 2:
            suffix = rng.choice((
                b"\x00",
                b'""""',
                b"\n{broken",
                b",",
                b"]]]",
                b'"' * 2048,
            ))
            result += suffix
        elif operation == 3 and result:
            result += result[:rng.randint(1, min(len(result), 1024))]
        else:
            result += bytes(rng.randrange(256) for _ in range(rng.randint(1, 64)))
        if len(result) > max_file_bytes:
            result = result[:max_file_bytes]
    return result


def run_fuzz_campaign(
    *,
    iterations: int = 250,
    seed: int = 20261230,
    max_file_bytes: int = 65_536,
) -> dict[str, Any]:
    """Generate bounded CSV/JSON/JSONL mutations and verify safe reader outcomes."""
    if not 1 <= iterations <= 2_000:
        raise ValueError("Iterations must be between 1 and 2,000.")
    if not 1 <= max_file_bytes <= 1_048_576:
        raise ValueError("Maximum input size must be between 1 byte and 1 MiB.")

    rng = random.Random(seed)
    accepted = Counter()
    rejected = Counter()
    total_bytes = 0
    unexpected = 0

    with tempfile.TemporaryDirectory(prefix="dataforge-parser-fuzz-") as temporary:
        root = Path(temporary)
        for index in range(iterations):
            extension = _FORMATS[index % len(_FORMATS)]
            payload = _mutate(_seed_payload(extension, rng), rng, max_file_bytes)
            total_bytes += len(payload)
            path = root / f"case-{index:05d}.{extension}"
            path.write_bytes(payload)

            try:
                frame = read_dataset(
                    path,
                    extension=extension,
                    max_rows=50,
                    max_columns=20,
                    max_total_cells=1_000,
                    max_file_bytes=max_file_bytes,
                    max_field_chars=1_024,
                    max_record_bytes=4_096,
                    max_archive_entries=100,
                    max_expanded_bytes=65_536,
                    max_compression_ratio=100,
                )
            except DatasetReadError:
                rejected[extension] += 1
                continue

            rows, columns = frame.shape
            if rows < 1 or columns < 1 or rows > 50 or columns > 20 or rows * columns > 1_000:
                unexpected += 1
                raise AssertionError(
                    f"Reader returned an out-of-bounds frame for fuzz case {index}: "
                    f"{rows}x{columns}."
                )
            accepted[extension] += 1

    if unexpected:
        raise AssertionError(f"{unexpected} reader result(s) exceeded configured bounds.")

    return {
        "seed": seed,
        "iterations": iterations,
        "max_file_bytes": max_file_bytes,
        "total_input_bytes": total_bytes,
        "accepted": dict(accepted),
        "rejected": dict(rejected),
        "safe_outcomes": sum(accepted.values()) + sum(rejected.values()),
        "unexpected_outcomes": unexpected,
        "notes": [
            "Deterministic mutation smoke campaign for CSV, JSON and JSONL.",
            "Each file is bounded by max_file_bytes and is stored in a temporary directory.",
            "A case is valid only if read_dataset returns a frame within row/column/cell limits or raises DatasetReadError.",
            "This is not coverage-guided fuzzing, a sandbox, or an independent security assessment.",
        ],
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=250)
    parser.add_argument("--seed", type=int, default=20261230)
    parser.add_argument("--max-file-bytes", type=int, default=65_536)
    parser.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result = run_fuzz_campaign(
        iterations=args.iterations,
        seed=args.seed,
        max_file_bytes=args.max_file_bytes,
    )
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(
            f"Parser mutation campaign: {result['safe_outcomes']} safe outcomes "
            f"from {result['iterations']} cases; "
            f"{result['total_input_bytes']:,} input bytes."
        )
        print(f"Accepted: {result['accepted']}; rejected safely: {result['rejected']}")
        print("This is deterministic mutation testing, not coverage-guided fuzzing.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
