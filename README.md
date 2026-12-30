# DataForge Studio

**DataForge Studio** (https://dataforge-studio-vr0x.onrender.com/) is a local-first automated data analysis and reporting application. Users upload a structured dataset, inspect its quality and columns, choose automatic or custom analysis, and generate an evidence-backed report with charts, tables, findings and exports.

This release implements the revised reporting-focused product scope. It does **not** contain AutoML, predictive model training, model registries, model inference, synthetic data generation, specialised AI workspaces or model operations.

## Main workflow

1. Upload a CSV or another supported tabular file.
2. Inspect the dataset profile and data-quality indicators.
3. Browse and filter records in Data Explorer.
4. Choose Automatic Analysis or configure a Custom Analysis.
5. Select columns, metrics, filters, groupings, statistics, charts and report sections.
6. Run the analysis.
7. Review calculations, charts, evidence-backed findings and recommendations.
8. Download HTML, PDF, Excel, JSON and selected CSV outputs.
9. Reopen saved runs from Reports or Analysis History.

Automatic and Custom Analysis call the same analytical services. They differ only in how the analysis configuration is produced.

## Technology

- Python and Flask
- Jinja templates, HTML, CSS and JavaScript
- Pandas, NumPy, SciPy and Statsmodels-compatible statistical methods
- Plotly-style chart data contracts rendered by a self-contained SVG frontend renderer
- Matplotlib for PDF chart images
- SQLite and filesystem-backed dataset/report storage
- openpyxl and ReportLab for Excel and PDF exports
- Pytest for automated tests

## Requirements

- Python 3.10 or later
- Windows 10/11, macOS or Linux
- Core dependencies listed in `requirements.txt`

Optional readers:
- `pyarrow` for Parquet, Feather and Arrow support
- `xlrd` for legacy `.xls` support

The optional readers are deliberately separated from the core application dependencies.

## Dataset parser safety

Upload parsing enforces configurable file-size, row, column, total-cell, field-size and record-size limits. ZIP-based Excel workbooks also receive archive-entry, expansion-size and compression-ratio checks. CSV, JSON Lines, JSON, Excel and Parquet readers perform format-specific preflight checks before DataFrame materialization. The background analysis worker applies the same reader limits when it reloads an uploaded file.

See [Dataset Parser Limits](docs/DATASET_PARSER_LIMITS.md) for format-specific behavior, defaults and operational caveats.

For bounded local load checks, use [Parser Load Benchmark](docs/PARSER_LOAD_BENCHMARK.md) for concurrent parser reads and [Upload API Benchmark](docs/UPLOAD_API_BENCHMARK.md) for isolated concurrent multipart POSTs through the real Flask upload route. Neither sends traffic to a deployed service. A separate [Data Explorer Sort Benchmark](docs/EXPLORER_SORT_BENCHMARK.md) measures the SQLite-backed numeric sort and page reread.

For deterministic bounded input-mutation regression, see [Parser Fuzzing](docs/PARSER_FUZZING.md). This is not a replacement for coverage-guided fuzzing or independent security testing.

## Backup and restore

Windows operator scripts create verified ZIP snapshots of the SQLite/filesystem state, write SHA-256 sidecars, apply local retention, and validate archives before restore. Restore creates a verified pre-restore safety archive and rolls back both instance and reports directories if installation fails. See [Backup and Restore](docs/BACKUP_RESTORE.md). These scripts do not schedule backups or provide off-site storage.

A read-only operational report checks job queues, failed cleanup items, guest-retention candidates, SQLite integrity and disk pressure. See [Maintenance Monitoring](docs/MAINTENANCE_MONITORING.md).

## Windows installation

Open PowerShell in the extracted project directory:

```powershell
py -m venv .venv

Set-ExecutionPolicy -Scope Process -ExecutionPolicy RemoteSigned

.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip

python -m pip install -r requirements-production.txt
```

Optional local configuration can be copied from the template:

```powershell
Copy-Item .env.example .env
```

Edit `.env` before starting the app if you need to change the secret key, database path, limits or port.

For the optional Excel/columnar readers:

```powershell
python -m pip install -r requirements-optional.txt
```

For the production WSGI server, install the production runtime (Waitress is
included in `requirements.txt`):

```powershell
python -m pip install -r requirements-production.txt
```

For browser-based responsive and component auditing:

```powershell
python -m pip install -e ".[ui-test]"
python -m playwright install chromium
python scripts/visual_audit.py
```

The visual audit starts an isolated local application, exercises upload, Explorer, custom analysis, chart export and diagnostics, then captures all nine pages at 375, 768, 1024, 1280 and 1440 px under `artifacts/ui-audit/`.

For editable installation with test dependencies:

```powershell
python -m pip install -e ".[test]"
```

## Start the application

```powershell
python run.py
```

Open:

`http://127.0.0.1:5000`

Stop the server with `Ctrl+C`.

## Run tests

From the project root:

```powershell
python -m pytest -q
```

The default release test suite in `tests/current/` covers analytical services,
readers, validation, expression evaluation, report generation, exports,
security controls, frontend contracts and Flask end-to-end workflows. Historical tests for unsupported product generations are kept in the development
workspace and are not included in the reporting release package or release gate.

## Example dataset

Upload:

`examples/sales_demo.csv`

Example custom configuration:

`examples/custom_analysis.json`

The custom configuration illustrates the analysis configuration contract; the UI also builds this configuration from the user's selections.

## Project structure

```text
app/
  analysis/       # analytical calculations, configuration, filters and questions
  data/           # dataset readers and profiling
  web.py          # Flask page and API routes
  web/
    templates/    # Jinja pages
    static/       # CSS, JavaScript and favicon
  reporting.py    # adaptive report construction and standalone HTML
  intelligence.py # evidence validation and deterministic narrative
  exports.py      # HTML/PDF/Excel/CSV export support
  jobs.py         # bounded background analysis jobs
  database.py     # SQLite schema and recovery helpers
  repositories.py # persistence access
tests/current/    # active reporting-release test suite
examples/         # deterministic demonstration data/configuration
instance/         # created automatically at runtime; excluded from release
docs/             # architecture, feature, QA and test documentation
```

## Data storage and privacy

The default workspace is local:

- Uploaded originals are stored under `instance/uploads/`.
- SQLite metadata is stored under `instance/database/`.
- Analysis results and reports are stored under `instance/analysis_runs/` and `instance/reports/`.
- Exports and temporary files are stored under `instance/exports/` and `instance/temporary/`.

The original upload is retained separately from analysis outputs. Do not place secrets, personal credentials or private production data in the source release.

**Render Free hosting is non-durable.** Its filesystem is ephemeral, so SQLite workspaces, uploaded files, analyses and reports may be erased after idle spin-down, restart or redeploy. The hosted Free demo displays a warning; use only non-sensitive sample data and download exports immediately. Do not treat it as production storage.

## Configuration

Environment variables are documented in `.env.example`:

- `DATAFORGE_ENV`
- `DATAFORGE_SECRET_KEY`
- `DATAFORGE_DATABASE`
- `DATAFORGE_INSTANCE_DIR` (optional root for all durable instance data; useful for mounted persistent disks)
- `DATAFORGE_MAX_UPLOAD_BYTES`
- `DATAFORGE_MAX_ROWS`
- `DATAFORGE_JOB_WORKERS`
- `DATAFORGE_MAX_ACTIVE_JOBS`
- `DATAFORGE_JOB_TIMEOUT_SECONDS` (cooperative deadline checked between analysis stages)
- `DATAFORGE_HOST`
- `DATAFORGE_PORT`
- `DATAFORGE_DEBUG`
- `DATAFORGE_ACCESS_MODE` (`local`, `basic`, `accounts` or `public`)
- `DATAFORGE_ACCESS_USERNAME` and `DATAFORGE_ACCESS_PASSWORD` for shared Basic-auth mode
- `DATAFORGE_PERSISTENT_STORAGE_ROOT` and `DATAFORGE_REQUIRE_PERSISTENT_STORAGE` for deployments requiring durable mounted storage
- `DATAFORGE_VOLATILE_STORAGE_WARNING` to display an explicit warning for ephemeral hosted demo storage
- `DATAFORGE_MAINTENANCE_WORKER_ENABLED`, `DATAFORGE_MAINTENANCE_INITIAL_DELAY_SECONDS`, `DATAFORGE_MAINTENANCE_INTERVAL_SECONDS` and `DATAFORGE_MAINTENANCE_BATCH_LIMIT` for the optional in-process guest-retention timer (production/public/persistent-storage only; keep disabled for local installs)
- `DATAFORGE_TRUSTED_PROXY_COUNT` and `DATAFORGE_USE_PROXY_FIX`
- `DATAFORGE_CSRF_ENABLED`
- `DATAFORGE_COOKIE_SECURE`

The default `local` access mode accepts loopback connections only. Production
supports `public` (no login prompt; each browser receives an isolated guest
workspace), `basic` (one shared authenticated workspace) or `accounts`
(individual users with owner-scoped datasets, jobs, runs and reports). Public
guest workspaces are identified by a signed browser cookie, not a verified
person; clearing or expiring that cookie removes the visitor's access to that
workspace. Do not use anonymous public mode for sensitive customer data.
To enable individual named accounts, provision an administrator and claim
legacy shared-workspace data using:

```powershell
python ops/create_dataforge_user.py --email admin@example.com --name "Workspace Admin" --role admin --claim-legacy
```

The command prompts for the password interactively. After provisioning,
set `DATAFORGE_ACCESS_MODE=accounts` and redeploy. Additional accounts can be
provisioned with `--role member`; public self-registration is disabled.
Follow `README_PRODUCTION.md`;
do not expose the Flask development server or Waitress listener directly to the
network.

## Design notes

- The application shell and report use the approved dark DataForge palette.
- Report tables have separate captions and scroll containers.
- The application report view previews up to 100 rows per table; the Excel export retains full tables.
- The standalone HTML report previews up to 100 rows per table.
- The PDF report previews up to 250 rows and, for very wide tables, the first six columns. The PDF explicitly points users to the complete Excel export.
- Charts use a self-contained SVG renderer for the supported chart types, so the report does not require the Plotly CDN.
- On narrow screens, chart plot regions have their own horizontal scroll area. The page itself should not scroll horizontally.
- Font stacks are defined as tokens. If the named fonts are not installed locally, system fallbacks are used.

## Scope boundary

This project is a data analysis and reporting application. It does not implement predictive machine learning, AutoML, forecasting, model management, model inference, NLP, computer vision, audio, video or geospatial workspaces.

See `docs/FEATURES.md` for the supported analytical functions and limitations.

## Hosted demo deployment

A single-instance Render Blueprint is provided in `render.yaml` for a
**Free hosted demo**. It intentionally has no persistent disk: uploads, SQLite
state and generated reports are temporary and can be lost on restart, redeploy
or idle spin-down. It is not a production deployment. See
`docs/RENDER_DEPLOYMENT.md` before deploying.

## Verification documents

- `docs/ARCHITECTURE.md` — application architecture.
- `docs/FEATURES.md` — supported feature scope and limitations.
- `docs/UI_QA.md` — redesign changes and visual-verification limitations.
- `docs/COMPONENT_TEST_MATRIX.md` — component-by-component test status and Windows browser-audit steps.
- `docs/DEFECT_REGISTER.md` — detected defects, corrections and pending verification.
- `docs/TEST_REPORT.md` — automated test and integration results.
- `docs/RELEASE_QA.md` — release scope, source-archive integrity note and final QA verdict.
