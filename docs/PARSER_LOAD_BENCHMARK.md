# Bounded CSV parser load benchmark

Run the benchmark from a local checkout with the project's runtime dependencies:

~~~powershell
python scripts/benchmark_csv_parser.py --rows 25000 --columns 8 --concurrency 4 --iterations 2 --json
~~~

The script creates a deterministic CSV fixture in a temporary directory, warms the parser once, measures sequential reads, then runs the same parser concurrently against the immutable fixture. It uses \`app.data.readers.read_dataset\`, which is also used by upload validation and analysis workers.

To benchmark a local CSV file, supply its actual dimensions and an explicit maximum file size:

~~~powershell
python scripts/benchmark_csv_parser.py --input .\examples\sales_demo.csv --rows 10 --columns 6 --max-file-bytes 1048576 --concurrency 4 --iterations 3 --json
~~~

Use the correct row/column counts for the selected file. A mismatched shape intentionally fails rather than reporting misleading throughput.

## Safety bounds

- Rows: 1–250,000.
- Columns: 1–100.
- Total cells: at most 2,500,000.
- Concurrent parser workers: 1–16.
- Iterations per worker: 1–20.
- File size: 64 MiB by default; override with \`--max-file-bytes\` when appropriate.

The benchmark reads only the supplied local fixture. It does not send requests to Render, contact a deployed service, or mutate the DataForge database. Do not point it at production storage or use it as an internet-facing load test.

## Interpreting results

The JSON output includes sequential median/p95 parse duration, concurrent task count and wall time, parser tasks/second, input MiB/second, and Python allocation peaks measured with \`tracemalloc\`. \`tracemalloc\` excludes or undercounts native Pandas/NumPy allocations, so those allocation values are not process RSS and must not be treated as a memory limit.

This benchmark isolates the CSV parser stage. It does **not** measure multipart request handling, reverse-proxy behavior, Flask session/rate limiting, SQLite quota writes, file persistence, job queue latency, report generation, or user-facing end-to-end throughput. Results are directional comparisons on the machine running the command, not a production capacity claim or SLA.

The Windows QA workflow runs a small bounded sample as a smoke test. For capacity work, increase the workload gradually on a dedicated non-production machine and monitor process RSS, CPU, disk I/O and SQLite lock contention independently.
