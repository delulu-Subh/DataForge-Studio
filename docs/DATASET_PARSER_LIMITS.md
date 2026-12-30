# Dataset parser safety limits

DataForge validates uploaded datasets before Pandas materializes a DataFrame. The upload endpoint, Data Explorer endpoints, and background analysis worker pass the same configured limits to the reader layer.

## Default limits

| Control | Local default | Render blueprint |
|---|---:|---:|
| Request/file byte ceiling | 250 MiB | 26 MiB request ceiling |
| Rows | 250,000 | 100,000 |
| Columns | 500 | 200 |
| Total DataFrame cells | 5,000,000 | 1,000,000 |
| CSV field characters | 1,048,576 | 1,048,576 |
| CSV/JSON record bytes | 8 MiB | 8 MiB |
| ZIP member count | 10,000 | 10,000 |
| Expanded workbook bytes | 256 MiB | 256 MiB |
| ZIP member compression ratio | 1,000:1 | 1,000:1 |

The request-size setting includes multipart request overhead, so the actual file may be slightly smaller than the configured request ceiling.

## Format-specific preflight

- **CSV/TSV/TXT:** scans the header and records using a bounded CSV reader before calling Pandas. It enforces field-size, logical-record-size, row, column and aggregate-cell limits. Quoted multiline records are counted as one logical record.
- **JSON Lines/NDJSON:** validates each line before Pandas reads the file. Each record is subject to the record-byte limit; aggregate dimensions and row counts are checked while scanning.
- **JSON:** row-limited record arrays and objects containing a `data` array are incrementally decoded. Individual JSON values, nesting depth, columns and aggregate cells are bounded. When a row limit is active, unsupported document shapes fail closed instead of falling back to an unbounded JSON load.
- **XLSX/XLSM:** checks ZIP member count, encrypted members and paths, then reads each raw compressed member span and decompresses it incrementally with a hard output cap. Limits are based on bytes actually emitted by the stored/DEFLATE decoder, not only central-directory size fields; CRC and declared-size mismatches fail closed. Unsupported ZIP compression methods fail closed. It then inspects the first worksheet's dimensions with openpyxl in read-only mode before Pandas reads it.
- **XLS:** checks the first worksheet dimensions through xlrd before Pandas reads cell values.
- **Parquet:** checks file metadata for row count, columns, cell count and uncompressed row-group size before reading batches.
- **Arrow IPC/Feather V2:** uses bounded Arrow dataset scanning or record-batch iteration and checks schema width and aggregate cells. Feather V1 is rejected when a bounded IPC read is not available; convert it to Feather V2 or Parquet.

## Configuration

The controls are configurable through environment variables:

- `DATAFORGE_MAX_UPLOAD_BYTES`
- `DATAFORGE_MAX_ROWS`
- `DATAFORGE_MAX_COLUMNS`
- `DATAFORGE_MAX_TOTAL_CELLS`
- `DATAFORGE_MAX_FIELD_CHARS`
- `DATAFORGE_MAX_RECORD_BYTES`
- `DATAFORGE_MAX_SORTED_EXPORT_SPOOL_BYTES` (Data Explorer temporary CSV and SQLite sort/export spool ceiling; default 512 MiB)
- `DATAFORGE_MAX_ARCHIVE_ENTRIES`
- `DATAFORGE_MAX_EXPANDED_BYTES`
- `DATAFORGE_MAX_COMPRESSION_RATIO`

The upload route, Data Explorer readers, and background worker must retain identical parser settings. Do not weaken only one of these paths.

## Operational caveats

Preflight protects against oversized dimensions and many decompression/resource-exhaustion cases; it is not a substitute for sandboxing parsers, OS-level memory/CPU limits, concurrency limits, or adversarial fuzzing. CSV and JSONL are scanned once for validation and again for DataFrame parsing. XLSX is decompressed once in a bounded raw-member preflight pass (including a defense against understated central-directory uncompressed sizes) and inspected with a read-only workbook pass before the Pandas read. This intentionally trades additional sequential I/O for earlier rejection.

Data Explorer now has bounded page readers for CSV/TSV/TXT, top-level JSON record arrays and wrapped `data` arrays, JSON Lines/NDJSON, Parquet, Arrow IPC/Feather V2, and XLSX/XLSM. Search and supported chunk-safe filters are applied while reading bounded chunks/batches; the reader counts all matching rows and retains only the requested page. CSV/TSV/TXT, JSON/JSONL, Parquet/IPC/Feather V2, and XLSX/XLSM also have bounded global sort pagination and sorted/filtered CSV export paths. Non-sorted filtered exports for JSON/JSONL, Parquet/IPC/Feather V2 and XLSX/XLSM scan bounded batches into a capped temporary export spool. Legacy XLS remains on the full-frame Data Explorer path. Nested values, unsupported schema/dtype cases, mixed/object comparisons that depend on whole-column inference, and sort cases whose Pandas ordering cannot be preserved exactly retain the fail-safe fallback. Temporary sorted/export spools are capped by `DATAFORGE_MAX_SORTED_EXPORT_SPOOL_BYTES` (default 512 MiB). Use `docs/RELEASE_QA.md` for exact CI evidence and remaining production acceptance gates.

Bounded pagination reduces per-request retained DataFrame memory; it does not by itself establish production capacity. Production-scale concurrent load tests, coverage-guided fuzzing, an independent penetration test, and a production restore drill with accepted RPO/RTO remain required.
