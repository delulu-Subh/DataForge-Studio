# DataForge Studio — Remediation Summary

**Remediation candidate:** `DFR-P3-003-2026-12-15`

## Code changes

The active reporting application now installs its security middleware from the Flask factory. Local mode is loopback-only; Basic mode requires HTTPS and credentials; production mode rejects insecure cookies, debug mode, weak/missing secret keys, missing proxy trust configuration and disabled CSRF. API mutations validate same-origin requests, browser mutations require a session-bound CSRF token, and secure responses receive HSTS. Request logs include a correlation ID and minimal request metadata without payloads, query strings or credentials.

The readiness endpoint now checks writable storage and the actual SQLite database integrity/write path. CSV, JSONL/NDJSON and Excel readers apply row caps during parsing; Parquet readers use bounded `iter_batches`; Arrow IPC file readers use a bounded PyArrow dataset scanner, and Arrow streams are consumed one record batch at a time. Both paths retain at most `max_rows + 1` rows before pandas conversion. Row-limited JSON accepts top-level record arrays and objects with a `data` array, and rejects unsupported document shapes rather than silently loading a complete document. Feather V1 fails closed when a safe bounded read is unavailable.

The Explorer now supports keyboard-activated sorting and keyboard-accessible column reordering as an alternative to drag-and-drop. Dynamic remove/pin/order controls have descriptive accessible names, and filter/status changes are announced. Analysis now sends all selected grouping dimensions to the engine and explains the 2,000-combination guardrail.

Dependencies, package discovery, current user/feature guides, release operations and test documentation were aligned with the reporting-focused product. The default pytest scope is `tests/current/`; historical test generations remain in the development workspace but are excluded from the release archive.

## Verification evidence

The AN-005 baseline was validated by the owner-side Windows QA run: its browser
report ended with `"passed": true` and the script ended with
`QA commands completed successfully.` The exact pytest count was not present in
the supplied output, so this record does not assign one.

For the P3-003 candidate, Python compilation and focused source checks were performed,
the source-release build, ZIP CRC validation and the extracted release audit
passed. The extracted audit passed all six checks, including manifest hashes,
release-marker consistency, deployment documentation and source hygiene.

The new Flask regression tests have **not** been executed in this build
container: Flask/Werkzeug are not installed, and package-index access is
unavailable. The historical 141-pass count in earlier remediation records
predates AN-005 and is not evidence for this P3 candidate. Run the candidate's
complete Windows QA script before accepting these security changes.

## Remaining external acceptance requirements

The release candidate is not production-certified. This remediation does not claim full production certification. A clean Windows installation, live Playwright route navigation, production Waitress plus HTTPS reverse-proxy exercise, axe/WCAG and Windows screen-reader tests, real PyArrow/XL reader integration, and representative performance/concurrency/fault-injection tests remain required. The build environment's Chromium navigation was previously blocked by host policy, and optional reader packages were not available for real integration testing.

Analysis report publication is now staged and atomic at the application level.
HTML, JSON, XLSX and PDF outputs remain in a hidden temporary directory until
all renderers finish and every output has non-zero size. Final report files and
the run JSON are promoted only after that check. Run metadata, report metadata
and job completion status are inserted in one SQLite transaction. Failure
handling cleans up temporary and promoted files and compensates for an ambiguous
commit acknowledgement. Regression tests cover exporter failure, post-commit
failure and SQLite rollback when report metadata insertion fails.


## Atomic active-job admission (DFR-OPS-004)

The former API `list_jobs()` pre-check was removed. Job creation can now reserve an active slot using one SQLite `BEGIN IMMEDIATE` transaction that counts queued/running jobs and inserts the queued row before releasing the write lock. This serializes concurrent reservations across threads and independent app processes sharing the same database. Queue saturation produces HTTP 429; executor submission failure transitions the reservation to `failed/submission_failed` and frees the active slot. Regression tests cover 24 concurrent connections with a configured cap, status accounting, route behavior and dispatch failure.


## Correlation false-discovery-rate adjustment (DFR-AN-005)

Correlation coefficients remain available descriptively at every valid sample size, but Pearson and Spearman inferential p-values are suppressed below 501 pairwise-complete observations. This prevents the n=3 perfect-rank case from emitting the misleading asymptotic Spearman p=0.000. For eligible n>=501 pairs, raw Pearson/Spearman p-values enter one declared Benjamini-Hochberg family; null/suppressed p-values are excluded. HTML/PDF, Excel and CSV outputs carry sample size, inference status, the method and any suppression reason.

## P3 security headers and private response caching (DFR-P3-SEC-001)

The active Flask security hook now emits a request-specific Content Security
Policy nonce and a restrictive same-origin policy. It blocks object embedding,
framing, inline event handlers and inline style attributes; it restricts forms,
images, fonts, connections, workers and media. The inline dataset bootstrap
scripts and standalone HTML report style/script blocks carry the response nonce.
The one template style attribute was replaced with a semantic progress element, and chart export now hides its temporary link using
a stylesheet class. The policy does not enable `unsafe-inline` or `unsafe-eval`;
`blob:` is permitted only for chart-export image rendering.

All responses are explicitly `private, no-store`, with no-cache/expiry and
surrogate-cache controls plus `Vary: Cookie, Authorization`. This covers HTML,
JSON APIs, reports, downloads, authentication failures and errors. Regression
tests validate the directives, nonce binding and rotation, removal of inline
style dependencies, and cache headers on multiple response classes.

The implementation is complete in the P3 candidate source. Full pytest and
Chromium/Windows verification remain pending owner-side execution; do not mark
these findings as finally accepted until the candidate's Windows QA script passes.


## P3 dataset listing and Settings accessibility

Dataset pages and the dataset API now retrieve bounded SQL pages rather than
loading every dataset row and profile JSON at once. The count and page rows are
read from one SQLite snapshot; a composite ordering index supports newest-first
queries. The home page requests only five recent profiles and uses a count query
for the workspace total.

Settings diagnostics now announce running, successful completion and failure
through an atomic polite live region. The diagnostic JSON is kept in a separate
labelled output block, and concurrent clicks are prevented while the request is
in flight. Automated and screen-reader verification are still required.


The P3-003 branch also adds a Render Blueprint, a persistent instance-directory override, a Gunicorn deployment dependency and a GitHub Actions CI workflow. Hosting requires a paid Render `0.5c-512mb` web service plus persistent disk; keep one instance while SQLite/local-filesystem storage is used.
