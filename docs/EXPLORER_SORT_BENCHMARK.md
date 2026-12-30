# Data Explorer disk-backed numeric-sort benchmark

Run from the project root:

~~~powershell
python scripts/benchmark_explorer_sort.py --rows 25000 --columns 8 --page-size 100 --json
~~~

The benchmark generates a deterministic numeric CSV, then calls
\`app.data.readers.read_csv_sorted_page\`. This function performs a bounded
chunk preflight/read, writes only stable row ordinals and typed sort keys to a
temporary SQLite index, queries the global sort order, and rereads the source
CSV to materialize only the requested page.

The benchmark verifies that the returned page matches the expected ascending
values. It reports fixture bytes and dimensions, index-build/page-read wall
time, rows sorted per second, page boundaries, and Python-managed allocation
peak measured with \`tracemalloc\`.

## Safety bounds

- Rows: 1–100,000.
- Columns: 1–50.
- Total cells: at most 2,500,000.
- Page size: 1–200 rows.
- File size: 64 MiB by default.

The fixture and SQLite sort index are created inside a temporary directory and
removed when the benchmark exits. The benchmark does not make HTTP requests,
contact a deployed service, or touch the application database.

## Interpretation and fallback behavior

The benchmark uses an explicitly typed numeric sort column. The disk-backed
sort path currently supports numeric and boolean columns when the upload-time
profile gives a compatible dtype. The temporary SQLite index contains sort
keys and source-row ordinals rather than the full dataset. Only the requested
page is reread from the source file.

String/object columns intentionally use the legacy full-frame path because
chunk-local parsing cannot guarantee the same global inference semantics.
Sorted CSV exports and non-CSV Data Explorer operations also remain full-frame.
The benchmark does not measure multiple simultaneous sort requests, cloud disk
latency, network behavior or production WSGI capacity. Treat results as local
engineering comparisons, not a service capacity claim.
