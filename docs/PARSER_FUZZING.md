# Deterministic parser mutation campaign

Run the bounded mutation campaign from the project root:

~~~powershell
python scripts/fuzz_dataset_readers.py --iterations 250 --seed 20261230 --max-file-bytes 65536 --json
~~~

The script generates deterministic CSV, JSON and JSONL seeds, then mutates them with truncation, byte replacement, malformed suffixes, duplication and random byte insertion. It writes each case to a temporary directory and exercises the production \`app.data.readers.read_dataset\` entry point.

A case is counted as safe only when the reader either:

- rejects the file with the documented \`DatasetReadError\`; or
- returns a non-empty DataFrame within the configured 50-row, 20-column and 1,000-cell limits.

Other uncaught exceptions or an out-of-bounds frame fail the campaign. The random seed is included in the JSON output so a failing set is reproducible.

## Safety bounds

- Iterations: 1–2,000.
- Maximum file size per case: 1 byte–1 MiB (64 KiB by default).
- Reader limits: 50 rows, 20 columns, 1,000 total cells, 1,024 characters per field and 4,096 bytes per record.
- Temporary input files are removed at the end of the run.

The Windows QA workflow runs 250 cases with a fixed seed. The active Pytest suite also runs a smaller reproducibility test twice with the same seed and compares the summary.

## Limitations

This is deterministic mutation smoke testing, not coverage-guided fuzzing. It does not use sanitizers, process isolation, crash recovery, corpus minimization or code-coverage feedback. It does not establish that parsers are free from memory-safety bugs or denial-of-service weaknesses. For stronger security assurance, run a dedicated coverage-guided campaign against each format parser in a resource-limited isolated process and have an independent reviewer assess the results.
