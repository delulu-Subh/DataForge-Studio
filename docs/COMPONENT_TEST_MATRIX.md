# DataForge Studio — Component-Level Test Matrix

This matrix separates evidence from the AN-005 baseline from implementation and verification of the later P3-002 candidate. A status is never promoted from "implemented" to "verified" until the relevant tests have actually run.

Status meanings:
- **Verified — AN-005 baseline:** supported by the owner-supplied Windows QA run ending with `passed: true` and `QA commands completed successfully.`
- **Static/package verified — P3-002:** Python/JavaScript static checks, release build, ZIP integrity and extracted release audit passed; runtime tests are not implied.
- **Implemented — runtime pending:** code and regression tests are present, but the P3-002 Flask/Playwright suite has not yet been executed.
- **Pending external verification:** requires Windows browser, assistive technology, production deployment, optional readers or load testing.

## Frontend components

| Component | AN-005 baseline evidence | P3-002 status |
|---|---|---|
| Global layout and navigation | Windows QA script completed successfully; no page-level horizontal overflow was reported in the supplied export viewport measurements | Runtime route audit pending |
| Home page and dataset library | Baseline routes included in the Windows QA workflow | Pagination is implemented; Flask route and browser tests pending |
| Upload form | Baseline Windows QA completed | Upload flow remains in the current regression suite; fresh candidate run pending |
| Dataset profile and quality summary | Baseline Windows QA completed | CSP compatibility uses semantic `<progress>`; regression test authored, not run |
| Data Explorer | Baseline chart/export checks passed | CSP bootstrap nonce added; fresh browser console audit pending |
| Search, filtering and column controls | Existing code and regression suite | Fresh Playwright interaction run pending |
| Analysis configuration | Baseline Windows QA completed | Inline dataset bootstrap script uses a response-scoped CSP nonce; runtime test pending |
| Chart cards and chart renderer | Supplied export geometry showed 15 charts and 15 SVGs; chart scroll areas expose focusability, region role, accessible names and keyboard instructions | CSP removes inline-style dependencies; chart download compatibility test authored, runtime pending |
| Report navigation, tables and exports | Baseline Windows QA completed; correlation CSV was added in AN-005 | No-store headers apply to report pages and downloads; runtime header test pending |
| Analysis History | Baseline Windows QA completed | Fresh route test pending |
| Settings and storage diagnostics | Baseline Windows QA completed | A polite atomic live region and distinct labelled output are implemented; browser and screen-reader tests pending |
| Keyboard/touch operation | Chart-local scrolling has keyboard instructions and controls in the supplied export geometry report | Full application-wide keyboard/touch audit pending |

## Backend components

| Component | Existing coverage | P3-002 status |
|---|---|---|
| CSV/TSV, JSON/JSONL and Excel readers | Existing unit and upload integration tests | Full suite rerun pending |
| Parquet/Feather/Arrow readers | Optional dependency-based coverage | Real-reader integration remains dependency-conditional and pending |
| Dataset registry and profiling | Existing repository/profiling tests | SQL pagination, indexed ordering and same-snapshot count/page query implemented; regression tests authored, not run |
| Descriptive analysis and statistical calculations | Existing analysis tests | No new P3 change; full suite rerun pending |
| Correlation false-discovery-rate adjustment | AN-005 tests and owner-side Windows QA workflow | Baseline retained; full suite rerun pending |
| Report generation and exports | Existing reporting/export tests | No-store headers cover generated report/download responses; runtime regression pending |
| Background jobs and queue admission | Existing job lifecycle and concurrency tests | Baseline retained; full suite rerun pending |
| Flask routes and error handling | Existing test-client integration tests | New security, pagination and Settings route tests authored; execution pending |

## Cross-cutting verification

| Area | Evidence | Status |
|---|---|---|
| AN-005 Windows QA | Owner-supplied run ended with `passed: true` and `QA commands completed successfully.` | Verified for AN-005 only |
| AN-005 report chart rendering | Supplied report measurements contained 15 charts and 15 SVGs. At 880 px, document width and measured chart viewport widths were 880 px; at 1280 px document width was 1280 px with 1136 px chart viewports; at 1440 px document width was 1440 px with 1144 px chart viewports. | Verified for supplied export measurements |
| P3-002 Python syntax | `python -m compileall -q app tests/current scripts` | Passed — static only |
| P3-002 JavaScript syntax | `node --check` over active JavaScript files | Passed — static only |
| P3-002 release package | Source release builder and ZIP CRC check | Passed |
| P3-002 release hygiene | Extracted `scripts/release_audit.py` | Six of six release-audit checks passed |
| P3-002 CSP/cache runtime behavior | Flask regression tests for directives, nonce binding/rotation, inline-style compatibility and response cache headers | Implemented; tests not executed in build container |
| P3-002 pagination | Repository, HTML and API regression tests | Implemented; tests not executed in build container |
| P3-002 Settings live region | Template/script contract regression test | Implemented; tests not executed in build container |
| CSS parsing | No standalone P3-002 parser result is claimed here | Not measured |
| Full application browser navigation | Requires local Flask server and Chromium on the Windows machine | Pending owner-side run |
| WCAG and screen readers | Automated semantics are not equivalent to assistive-technology use | Pending external verification |
| Waitress/reverse proxy and HTTPS | Requires deployment-like Windows environment | Pending external verification |
| Lighthouse, real-device performance and load | Requires dedicated performance environment and representative data | Not measured |

## P3-002 acceptance procedure

From a fresh extraction of `DATAFORGE_DFR_P3_002_FINAL_REMEDIATION_20261214.zip`, run:

```powershell
Set-Location "<extracted-folder>\DATAFORGE"
python scripts/release_audit.py
.\scripts\run_qa_windows.ps1
```

Do not accept the candidate unless the release audit passes, the full active pytest suite completes without failures, the Chromium audit reports `passed: true`, and screenshots plus console/page errors are reviewed. Test completion is necessary but not sufficient for production certification.
