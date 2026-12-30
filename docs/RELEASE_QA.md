# DataForge Studio — Release QA and Remediation Record

**Release marker:** `DFR-P3-003-2026-12-15`
**Product scope:** Reporting-focused DataForge Studio.

## Active product scope

The supported release includes dataset ingestion and management, profiling, data quality, Data Explorer, descriptive/exploratory/statistical/custom analysis, charting, evidence-backed findings and recommendations, report generation, export and history. Model training/inference, AutoML, forecasting and specialised AI workspaces are not part of this release.

## Code changes made after the acceptance audit

- Registered `configure_observability()` and `init_security()` in the active Flask factory.
- Enforced loopback-only local mode, HTTPS-only Basic authentication for remote deployments, synchronizer-token CSRF, same-origin API mutation validation and baseline security headers. HSTS is emitted only on secure requests.
- Added production startup validation for strong secret keys, secure cookies, disabled debug mode, Basic authentication, trusted proxy configuration and enabled CSRF.
- Kept forwarded-header trust opt-in and bounded by configured proxy count; the Waitress entry point disables the duplicate Werkzeug ProxyFix layer and configures Waitress's trusted proxy handling.
- Implemented `/ready` with storage write probes and SQLite integrity/write probes; `/health` remains a minimal liveness check.
- Added bounded Parquet/Arrow IPC batch reads and bounded JSON array/`data`-array parsing. Unsupported legacy Feather V1 or nested JSON document shapes fail closed when a row limit is configured.
- Added explicit names to search/filter and analysis controls; dynamic remove buttons have descriptive names, status regions announce updates, Explorer sort headers support keyboard activation, and column ordering has keyboard controls as an alternative to drag-and-drop.
- Removed the UI's truncation of multiple selected group-by dimensions. The grouping engine's 2,000-result cap is explained in the UI.
- Aligned production dependencies and the optional PyArrow range; scoped setuptools package discovery to the active reporting modules.
- Reconciled the current User Guide, Feature Guide and build/test status with the self-contained SVG renderer and reporting-only product scope.

## Verification evidence

The AN-005 baseline was validated by the owner-side Windows QA run: its browser
report ended with `"passed": true` and the script ended with
`QA commands completed successfully.` The exact pytest count was not present in
the supplied output, so this record does not assign one.

P3-003 preserves the P3-002 security, pagination, accessibility, atomic job
admission and transactional report-publication changes. It adds the small-sample
correlation-inference policy and a Render deployment configuration with a
persistent instance directory.

The P3-003 focused source checks cover the `n=3` reproduction, the `n=500` /
`n=501` inference boundary, pairwise missingness, ties/non-finite values,
multiple-testing family exclusion, report table wording, CSV/Excel metadata,
the configurable instance directory, and source-release inclusion of Render
and GitHub Actions files.

The full Flask regression suite has **not** been executed in this build
container: Flask/Werkzeug are not installed, and package-index access is
unavailable. The earlier P3-002 Windows result of 488 passed and 3 skipped is
not a test result for this P3-003 source. Run the complete Windows QA script and
the GitHub Actions workflow against the new immutable candidate before
acceptance.

## Atomic publication of analysis reports

Analysis report files are generated in a hidden, job-specific staging directory.
The report JSON, HTML, XLSX and PDF must all exist and be non-empty before the
report directory and run JSON are atomically promoted to their final locations.
The analysis run, report metadata and completed job status are then committed in
one SQLite transaction. On any caught failure, DataForge removes staged and
promoted files and removes any run metadata if a commit acknowledgement was
ambiguous. Failed jobs remain failed and are not exposed through report/history
queries. The active regression tests inject exporter failures and a simulated
post-commit failure to verify cleanup.

## Read-only release audit

After extracting a source-release ZIP, run the release hygiene and manifest audit
from the project root:

```powershell
python scripts/release_audit.py
```

The command checks the current reporting-release file contract, core dependency
metadata parity, the release marker shared by the QA script and release notes,
all SHA-256 entries in `docs/RELEASE_MANIFEST.txt`, unmanifested source files,
local secrets/runtime files, and local/production security documentation. It
returns exit code `0` only when all checks pass and `1` when a check fails.
Owner-added Markdown/JSON evidence under `docs/audits/` is allowed after ZIP
extraction and is not treated as distributable application source.

## Release decision

**Remediated source candidate — not yet production-certified.** The previous P1 source defects are addressed in the modified working copy. Final acceptance depends on the complete post-edit test run and the external Windows/browser/proxy/optional-reader/performance checks listed above.


## Windows backup-restore archive path validation

`ops/restore_archive_validation.ps1` normalizes both slash characters before
validating ZIP entry paths. Restore archives are restricted to the `instance/`,
optional `reports/`, and root `backup-manifest.json` entries. Traversal segments,
rooted/UNC/drive paths, NTFS alternate data streams, Windows device names,
invalid trailing characters, duplicate/case-colliding paths, file/parent
collisions, and symbolic links are rejected before extraction. The restore script
validates a staged snapshot and extracts that same snapshot.

The Windows QA runner executes `scripts/test_restore_archive_validation.ps1`
without requiring Pester. Run it independently with:

```powershell
.\scripts\test_restore_archive_validation.ps1
```


## Atomic analysis job admission

The analysis API delegates active-job admission to a single SQLite `BEGIN IMMEDIATE` transaction. The queued job row is inserted as the capacity reservation; all app instances sharing the database serialize the count-and-insert sequence. A full queue returns HTTP 429. If worker dispatch fails after reservation, the job is marked failed with stage `submission_failed` and no longer consumes active capacity. Tests cover concurrent independent repository connections, active/terminal state counting, the API limit response and dispatch-failure recovery.

Run the focused capacity regressions with:

```powershell
python -m pytest tests/current/test_job_capacity.py tests/current/test_web_integration.py tests/current/test_jobs.py -q
```


## Correlation inference and multiple-comparison control (DFR-AN-005 / DFG-AN-001)

The engine retains Pearson and Spearman coefficients for eligible numeric pairs.
Inferential p-values are deliberately suppressed when a pair has fewer than 501
pairwise-complete observations. SciPy documents the asymptotic Spearman
p-value as accurate only for very large samples (`n > 500`); therefore the
three-row perfect-rank example now reports rho = 1.0 but no p-value, no adjusted
q-value, and an explicit `descriptive_only_p_values_suppressed` status. This
prevents the misleading asymptotic `p=0.000` from being presented as evidence
of significance. The same threshold is applied to Pearson p-values so the
report does not imply that one method has more inferential support solely
because it has a different small-sample approximation.

For pairs with at least 501 complete observations, raw Pearson and Spearman
p-values are combined into the declared Benjamini-Hochberg family. Suppressed
and invalid p-values remain null and are excluded from the family. The report
table, Excel Correlations worksheet and Correlations CSV expose sample size,
inference status, method, and the suppression reason. The metadata reports the
501-observation threshold and number of suppressed pairs.

The 30-column cap bounds the maximum pair count at 435; the maximum inferential
family is 870 p-values only when all 435 pairs meet the sample-size threshold.
BH adjustment does not verify independence, sampling design, absence of
confounding or practical significance; correlations remain exploratory.
Run the correlation-specific regression tests with:

```powershell
python -m pytest tests/current/test_analysis.py tests/current/test_reporting.py tests/current/test_web_integration.py -q
```

## P3 security hardening — DFR-P3-SEC-001

The application now sends a restrictive Content Security Policy with a fresh,
cryptographically random nonce for the inline dataset bootstrap scripts and the
inline CSS/JavaScript blocks in self-contained HTML report responses. The policy
defaults resources to same-origin, blocks objects and framing, restricts forms
and connections to same-origin, disallows inline event handlers and inline
style attributes, and permits `blob:` images for the chart export renderer.
Standalone HTML reports receive the current response nonce on their embedded
style and script blocks. The dataset quality bar uses a semantic progress
element, and chart exports use a CSS class instead of a JavaScript inline-style
assignment. No `unsafe-inline` or `unsafe-eval` source is enabled.

Every application response is marked `private, no-store`, with no-cache/expiry
compatibility headers and `Vary: Cookie, Authorization`; this includes API
responses, report/download responses, authentication failures and error pages.
The goal is to prevent browser and intermediary caches from retaining private
dataset content.

Regression tests cover required CSP directives, nonce-to-inline-script matching,
nonce rotation between requests, standalone HTML export nonce binding, removal
of inline style dependencies, and no-store headers on HTML, API, health and
error responses. These tests are part of the complete Windows QA run; this
candidate is not accepted until that run passes.


## Dataset-library pagination — DFR-P3-003

Dataset page and API routes now use bounded SQL pagination. The repository reads
the total count and one page from a single SQLite read snapshot, deserializes no
more than the requested page of profile JSON, and orders by an indexed
`created_at DESC, id DESC` key. The UI displays 25 records per page; the API
accepts `page` and `per_page` with a 100-record maximum and returns total/page
metadata. The home page retrieves only five recent profiles. Regression tests
cover the repository, HTML navigation, API metadata and invalid parameters.

## Settings diagnostics live announcements — DFR-P3-003

Storage diagnostics now publish running, success and failure status changes to
a dedicated `role=status`, `aria-live=polite`, `aria-atomic=true` region. The
verbose diagnostic payload remains in a separately labelled output element. The
button is disabled while a diagnostic request is active. Screen-reader testing
remains part of the Windows accessibility acceptance work.


## Hosted deployment configuration — DFR-P3-003

`render.yaml` defines a single-instance Render Free demo Blueprint using
Gunicorn, managed HTTPS ingress, public guest workspaces, secure cookies and
one trusted forwarded-proxy hop. It deliberately uses the Free compute plan
without a persistent disk or paid database. SQLite, uploads, profiles, reports,
exports and logs remain on the ephemeral service filesystem. A page-level
warning discloses that this data can be erased on idle spin-down, restart or
redeploy. Resource ceilings are reduced for the 512 MB Free instance, and the
persistent-storage maintenance timer is disabled. This is for evaluation and
portfolio demonstration only, not durable production hosting.


## Production-readiness remediation status (branch: production-readiness-remediation)

The remediation branch adds backward-compatible user/ownership columns and a
migration path for existing Basic-auth workspace records; account login,
session revocation, CSRF-protected logout, throttled login attempts, and an
interactive account provisioning command; fail-closed production public-mode
rejection; persistent-volume startup/readiness guards; and cooperative job
cancellation, stage-boundary deadlines and retry-by-new-job semantics.

The branch also adds ownership, migration, authentication, cancellation and
retry regressions. These changes are not accepted or deployable until the
branch's own full pytest, compile, release-audit and browser CI checks pass.

The live Render service remains on the Free plan and still tracks
main; this remediation branch has not changed its runtime configuration.
The Free Blueprint now selects the Free plan, adds the /ready health check,
omits the persistent-storage guard and disk, and enables the volatile-storage
warning. It has not been applied to the live service. Do not enable
DATAFORGE_REQUIRE_PERSISTENT_STORAGE on the Free service.

The account-mode transition also requires an admin to be provisioned against
the persistent database before changing `DATAFORGE_ACCESS_MODE` from
`basic` to `accounts`. The first admin can claim legacy shared data using
the provisioning script after a backup is taken.


## Additional authorization and recovery checks

The remediation regression suite exercises owner isolation across dataset
listing, profile, preview, records, selected-view export, deletion, report page,
PDF/XLSX/HTML/JSON report downloads, analysis history and job cancellation.
Filesystem-backed report downloads are authorized against the owner-scoped
analysis run before a file path is opened. The completed-job run lookup also
includes the authenticated owner.

For the single-instance SQLite deployment, queued jobs survive a restart and
are redispatched by the new process. Jobs already running at process stop are
recorded as interrupted and can be retried using their saved configuration.


## Exact-head production-readiness CI acceptance

The production-readiness remediation branch passed GitHub Actions run
`50612713782` on exact commit
`7a06efce5a774bfeaeb4b1f0cd9477c6d0da6faa` (20 December 2026):

- Ubuntu: 231 pytest tests passed; compile, JS syntax, immutable release
  archive construction and extracted release audit passed.
- Windows: 231 pytest tests passed; the PowerShell restore-archive validator
  passed 21 positive/negative cases; JavaScript syntax check and isolated QA
  script completed successfully.
- Chromium: passed with 55 screenshots across 375, 768, 1024, 1280 and
  1440-pixel viewport widths; no layout issues, console errors or uncaught
  page errors were reported.

Run:
https://github.com/delulu-Subh/DataForge-Studio/actions/runs/50612713782

Browser audit artifact:
https://github.com/delulu-Subh/DataForge-Studio/actions/runs/50612713782/artifacts/17360691697

This is code/CI evidence, not a live deployment acceptance. The
currently running Render service remains on the Free plan and tracks main.
The Free demo profile is now prepared in the remediation branch, but it has
not been merged or deployed. The live service has not been reconfigured by
this branch. Its filesystem remains ephemeral and its health-check path must
be configured when the Free profile is applied.


## Verified local backup and restore operations — Phase 3C

The Windows operator scripts now write a SHA-256 sidecar for each new ZIP backup and verify the generated archive before publishing it. ZIP checks reject traversal/rooted/drive paths, symlinks, duplicate or case-colliding names, file/parent collisions, encrypted members, excessive entry counts, aggregate expansion above 20 GiB, per-member compression ratios above 1000:1, and manifests above 1 MiB. Every regular file member is decompressed incrementally; actual emitted bytes and ratios are counted independently of central-directory metadata and length mismatches are rejected.

The PowerShell backup script requires explicit confirmation that the application is stopped. It stages instance/, optional root-level reports/, and a manifest, then verifies the ZIP, writes an adjacent .sha256 sidecar, rechecks the digest and applies the configured local retention window (default 30 days). Retention runs only after a verified new backup is present.

The restore script accepts SHA-256 sidecars automatically and supports the RequireChecksum switch for strict restores. Legacy backups without a sidecar remain restorable only when strict mode is not enabled; they still pass ZIP path, manifest, expansion and member-stream validation. Restore validates the source archive and the exact private staged snapshot. Before touching live data it creates and verifies a complete safety ZIP of the current instance/ and reports/, with its own checksum. Installation uses same-volume directory renames and attempts to roll back both roots if either replacement move fails.

PowerShell regression script scripts/test_backup_integrity.ps1 exercises successful ZIP/member validation, checksum creation, digest mismatch rejection, modified archive rejection, traversal rejection and high-compression-ratio rejection. scripts/run_qa_windows.ps1 now parses every PowerShell file under ops/ and scripts/, runs the existing restore path validator, and runs the new backup-integrity regression script before pytest.

The backup workflow remains an operator-run Windows process. It does not create a Task Scheduler job, upload to off-site storage, encrypt archives, or provide tamper resistance if both archive and checksum are replaced. Store the ZIP and sidecar on a separate access-controlled encrypted destination. A completed production restore drill is still required; the presence of these scripts is not evidence of an accepted RPO/RTO or off-site disaster-recovery capability.


## Read-only operational maintenance diagnostics — Phase 3D

The scripts/dataforge_maintenance_report.py command produces a read-only JSON or console report for the single-instance SQLite/filesystem deployment. It opens SQLite in URI mode=ro, enables PRAGMA query_only, and does not call init_db, change job state, expire guests, or delete files.

The report includes SQLite PRAGMA quick_check, database bytes, queued/running job counts and ages, failed/timed-out jobs in the last 24 hours, filesystem cleanup backlog and prior failure attempts, oldest cleanup age and per-root counts, anonymous workspaces past the configured retention period, file/byte counts for the storage root and configured subdirectories, and disk total/free/used percentage.

The optional --check mode returns exit code 1 when a configurable threshold is exceeded; exit code 2 indicates collection failure. Defaults: 100 pending cleanup entries, zero cleanup entries with prior failures, oldest cleanup age 24 hours, 25 queued jobs, oldest queued age 1 hour, oldest running age 2 hours, 10 failed/timed-out jobs in 24 hours, and 90% disk use. Thresholds can be set on the command line. The report does not transmit alerts or schedule itself.

The maintenance report and guide are included in the source-release allowlist and required-file audit. Unit tests use a temporary SQLite database to verify the queue/job/retention counts, storage footprint, threshold alerts, and unchanged database size/cleanup rows after collection.

The maintenance check must execute in the web service's persistent-storage context. It does not configure a separate Render cron service: an independent ephemeral service must not be assumed to share the web service's mounted disk or SQLite database. Scheduling and external alert delivery remain operator responsibilities.


## ZIP decompression metadata hardening — follow-up

The XLSX/XLSM preflight no longer relies on ZIP central-directory uncompressed-size fields as its byte limit. It reads the raw compressed byte span for each stored/DEFLATE member and incrementally decodes it with an output ceiling; the measured output is checked against the configured total expansion and compression-ratio limits, then compared with the declared size and CRC. Unsupported compression methods fail closed. A regression fixture deliberately understates the central-directory uncompressed size while retaining the original local header and DEFLATE bytes; preflight must reject the actual expanded output before openpyxl is invoked.

The PowerShell backup verifier similarly counts actual emitted member bytes while reading each ZIP member to completion, enforces the configured expansion/compression limits, and checks emitted length against the ZIP entry metadata before publishing or restoring.


## SQLite integrity gate for backups

The backup operator now runs SQLite PRAGMA quick_check in read-only mode against every staged .sqlite, .sqlite3 and .db file before creating the ZIP. A corrupt or unreadable database stops publication; no new archive/checksum is published. The backup manifest records whether SQLite integrity was checked and the number of discovered database files.

The Windows end-to-end recovery test creates a sample SQLite database, verifies that a deliberately corrupt database prevents backup publication, changes the live database after taking a good backup, restores, and verifies the original database content. The same test checks the upload/report filesystem roots, pre-restore safety archive and checksum, and corrupt-archive rejection.


## In-process guest-retention scheduling — Phase 3D completion

The application supports an opt-in guest-retention worker inside a single Gunicorn web worker for a deployment that has a durable shared SQLite/filesystem context. It waits 300 seconds after startup and then executes one bounded sweep every 86,400 seconds. Each pass examines up to 100 inactive anonymous workspaces and retries up to 1,000 pending filesystem-cleanup entries.

The selected Render Free Blueprint deliberately disables this timer because Free services cannot attach persistent disks and may discard local state on spin-down or restart. The timer remains fail-closed: startup only accepts it in production public mode with persistent storage required and DEBUG disabled. Keep Gunicorn at one worker in the durable topology where it is enabled. Free demo hosting does not promise scheduled guest retention.

Tests cover the default-off state, production/persistent-storage configuration gates, timer start/stop, retry after a callback exception, an actual stale anonymous workspace deleted through the in-process worker, and the existing file cleanup path. The operator CLI remains available for other deployment topologies.


## Bounded CSV parser load benchmark

Added \`scripts/benchmark_csv_parser.py\` and documented its safety bounds and interpretation in \`docs/PARSER_LOAD_BENCHMARK.md\`. It generates a deterministic local CSV fixture (or accepts a local CSV), warms the bounded reader, measures sequential parsing and performs concurrent reads of the same immutable fixture. Output includes median/p95 latency, tasks and MiB throughput, plus Python allocation peaks.

The Windows QA workflow runs a small 10,000-row, eight-column sample with two concurrent parser workers. This validates the benchmark command and exercises concurrent parser reads on Windows. The benchmark is deliberately parser-only: it does not make HTTP requests or claim production upload/Flask/SQLite capacity.


## Isolated multipart upload route benchmark

Added \`scripts/benchmark_upload_api.py\`. Unlike the parser benchmark, this script creates a disposable Flask application and sends concurrent requests through the real public \`POST /api/v1/datasets/upload\` route using separate in-process test clients and guest sessions. It measures session initialization, CSRF checks, guest issuance, IP throttling, parsing, profiling, file persistence and SQLite metadata writes. It verifies each upload returned HTTP 201 and produced a unique saved dataset.

The Windows QA workflow runs a small 1,000-row, six-column CSV with two concurrent clients. The test app uses a temporary database and temporary filesystem tree and is deleted at the end of the run. The benchmark does not contact Render or a deployed service, and its numbers do not represent production network, WSGI, reverse-proxy or cloud-disk capacity.


## Deterministic parser mutation campaign

Added \`scripts/fuzz_dataset_readers.py\` and a fixed-seed regression test. It creates bounded mutated CSV, JSON and JSONL payloads (truncation, byte replacement, malformed suffixes and duplication) and exercises the production \`read_dataset\` entry point with row, column, cell, field, record and file-size limits. A case is considered safe only when it is rejected with \`DatasetReadError\` or returns a DataFrame within all configured limits. The Windows QA workflow runs 250 cases with a fixed seed.

This is deterministic mutation smoke testing. It is not coverage-guided fuzzing, memory isolation, a parser sandbox, or an independent penetration test. Formal fuzzing and security assessment remain separate release gates.


## Disk-backed Data Explorer numeric-sort benchmark

Added \`scripts/benchmark_explorer_sort.py\` to exercise \`read_csv_sorted_page\` over a deterministic numeric CSV fixture. It builds the temporary SQLite sort index, requests a middle page, verifies the globally ordered values and reports wall time, rows/second and Python allocation peaks. The Windows QA workflow runs 25,000 rows × 8 columns and fetches one 100-row page. The temporary fixture and sort index are removed after the command.

The benchmark is local and directional. It does not measure multiple simultaneous users, cloud-disk throughput, network behavior or production WSGI capacity. Numeric/boolean CSV sorted pages and exports use disk-backed SQLite indexes/spools. String-only object/string sort columns are also streamed after each chunk is verified to contain only strings; heterogeneous mixed-type object columns retain the full-frame fallback to preserve Pandas inference and ordering semantics. The temporary export spool also has a separate configurable hard cap (`DATAFORGE_MAX_SORTED_EXPORT_SPOOL_BYTES`, default 512 MiB) enforced by SQLite `max_page_count`; capacity failures are reported as export failures instead of being allowed to consume unbounded persistent-volume space. This local benchmark does not establish cloud temporary-disk capacity.

## Data Explorer bounded non-CSV pagination, sorting and exports — 2026-12-30

The bounded Data Explorer readers cover CSV/TSV/TXT, JSON record arrays and wrapped top-level `data` arrays, JSON Lines/NDJSON, Parquet, Arrow IPC/Feather V2, and XLSX/XLSM.

For JSON/JSONL, Parquet/IPC/Feather V2, and XLSX/XLSM, search and supported chunk-safe filters scan bounded records or batches, count matching rows, and retain only the requested page. Global sorted record pagination and sorted CSV export use bounded source batches, a capped normalized temporary CSV, and a disk-backed SQLite sort index. Filtered non-sorted CSV exports use bounded source batches and a separately capped export spool. XLSX/XLSM uses openpyxl read-only worksheet passes and bounded batches; upload-time dtype and datetime metadata are restored, blank worksheet rows are handled consistently, and source identity is verified after iteration. Parquet and Arrow readers cap batch materialization against row/cell limits before Pandas conversion. JSON, columnar, and Excel iterators verify that the source did not change during scans.

CSV/TSV/TXT retains disk-backed global sort pagination and sorted/filtered CSV exports. Legacy XLS remains on the full-frame Data Explorer path. Nested or unsupported schema values, mixed/object comparisons that require whole-column inference, and dtype/ordering cases that cannot be preserved exactly retain the established fail-safe fallback.

The configured temporary-storage ceiling is `DATAFORGE_MAX_SORTED_EXPORT_SPOOL_BYTES` (default 512 MiB). It is applied before each normalized CSV chunk or filtered-export chunk is written, and to the SQLite sort index/export databases using SQLite's `max_page_count`. Oversized chunks and index growth fail with controlled read/export errors. Temporary workspaces are removed after successful completion, exceptions, or response close. The setting bounds these Data Explorer temporary files; it does not establish the available capacity of a production volume.

Exact validation: [GitHub Actions run #338](https://github.com/delulu-Subh/DataForge-Studio/actions/runs/52771714811), exact application-code head `dd600e934d20d718a5da1280b49e52cf9a3ff6a6`, completed with all seven jobs green.
- Python 3.10, 3.11, 3.12 and 3.13: **380 tests passed on each version**.
- Windows QA: passed, including the end-to-end backup/restore and mocked encrypted off-site transfer checks, the deterministic 250-case parser mutation campaign, parser/upload benchmarks, SQLite integrity checks, and the Data Explorer integration tests for pre-write spool limits and SQLite index cleanup.
- Dependency audit and high-severity Bandit scan: passed. The documented Pillow CVE exception is unchanged.
- Chromium browser/component/responsive audit: passed.
- Immutable source-release build and audit: passed.

## Remaining production acceptance gates

The GitHub Windows backup/restore and mocked encrypted-remote transfer checks validate the scripts, but do not constitute a production restore drill. A production owner must schedule backups in the persistent-storage environment, configure provider retention/versioning/access controls, perform an off-site restore drill, and record accepted RPO/RTO. The local parser/upload benchmarks and deterministic mutation campaign do not prove deployed capacity or coverage-guided fuzz coverage. Large-scale deployed load testing, coverage-guided fuzzing and independent penetration testing remain external release gates. The Pillow CVE-2026-137940 exception remains documented because the project does not invoke the affected ImageMath functionality; this is not a claim that the dependency is patched.


## Render Free deployment profile — 2026-12-30

The Render Blueprint in render.yaml is a Free demo profile. It uses the free compute plan and intentionally omits persistent disks, Postgres, Key Value, background workers and cron jobs. The application UI does not display a temporary-storage banner; the Free filesystem remains ephemeral, so SQLite workspaces, uploads, analyses and reports may be lost on idle spin-down, restart or redeploy.

The Free profile lowers upload, parser, spool, per-guest and service-wide resource ceilings for a 512 MB instance and keeps the application/job worker topology single-process. The persistent-storage guest-retention timer is disabled. These settings reduce resource pressure but do not make the filesystem durable or make the deployment appropriate for production data.

Render's Free Postgres is not selected: it is limited to 1 GB, expires 30 days after creation and has no managed backups. The current Free deployment is therefore an evaluation/portfolio demo only. Live Render has not been reconfigured by this branch; PR review and an explicit deploy action are still required.


## Render Free profile validation — 2026-12-30

The Free-only deployment configuration and the application warning were validated in
[GitHub Actions run #345](https://github.com/delulu-Subh/DataForge-Studio/actions/runs/52775692883),
against application/test code head
`24a619a869c45f3b292425b3b1afb1b2076b1cad`. All seven CI jobs passed:
- Python 3.10, 3.11, 3.12 and 3.13: **382 tests passed on each version**.
- Windows QA: **382 tests passed**, including PowerShell backup/restore helper validation.
- Security audit: passed.
- Chromium browser/component/responsive audit: passed.
- Immutable source-release build and audit: passed.

The subsequent commit `ba56a84daead0f09bfbec4706a40b44f4b095133` changes
documentation only; it does not change application or test code. The live Render
service remains on `main`; no merge, deployment, or paid-resource change is
included in this validation.
