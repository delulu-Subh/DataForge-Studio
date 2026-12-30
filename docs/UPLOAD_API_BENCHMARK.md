# Isolated multipart upload API benchmark

Run from a local checkout:

~~~powershell
python scripts/benchmark_upload_api.py --rows 10000 --columns 8 --concurrency 4 --iterations 1 --json
~~~

The command creates a temporary Flask application with public guest access, a temporary SQLite database and temporary upload/report directories. Each worker gets a separate in-process Flask test client and guest session, initializes its CSRF token, then posts the same immutable CSV fixture through the real \`POST /api/v1/datasets/upload\` route.

The benchmark therefore exercises more than the parser: guest issuance, session/CSRF handling, per-IP request throttling, file parsing and profiling, file persistence, transactional workspace/service-wide quota checks, and SQLite dataset metadata writes. It verifies every request returns HTTP 201 and each saved dataset has a unique ID. Temporary data is removed when the benchmark exits.

## Safety bounds

- Rows: 1–100,000.
- Columns: 1–100.
- Total cells: at most 2,500,000.
- Concurrent clients: 1–16.
- Uploads per guest: 1–10.
- Maximum fixture size: 32 MiB by default; override with \`--max-file-bytes\` if needed.

To benchmark an existing CSV, provide its actual dimensions:

~~~powershell
python scripts/benchmark_upload_api.py --input .\examples\sales_demo.csv --rows 10 --columns 6 --concurrency 4 --iterations 2 --json
~~~

## What the result means

The JSON result reports successful/failed uploads, wall time, uploads/second, input MiB/second, median request duration, p95 request duration, and the number of unique persisted datasets.

This is an in-process Flask test-client benchmark. It does **not** measure production Gunicorn/Waitress scheduling, TCP/network transfer, Render's managed ingress, reverse-proxy limits, cloud disk latency, multi-instance behavior or user geography. It also does not run analysis jobs or report exports. Do not treat local throughput as a production capacity figure or SLA.

The benchmark never accepts a URL and never contacts a deployed service. It uses its own temporary database and storage tree. Do not extend it to send traffic to production without a separate, authorized load-test plan and isolated test tenant.

The Windows QA workflow runs a small sample with two concurrent clients. For capacity work, increase rows and concurrency gradually on a dedicated non-production machine and monitor process RSS, CPU, disk I/O and SQLite lock contention independently.
