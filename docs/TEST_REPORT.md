# DataForge Studio — Test Report

## Evidence boundary

The historical P3-002 candidate received a Windows QA result of 488 passed and
3 skipped, plus owner-run browser, DOM accessibility, optional-reader, local
load and local HTTPS validation. These results are retained as evidence for
that exact P3-002 artifact only.

## P3-003 focused verification actually executed

- Correlation/inference pytest cases: **9 passed**. These cover BH-family behavior,
  the n=3 controlled reproduction, the n=500/n=501 boundary, pairwise missingness,
  and ties/non-finite values.
- Report/export pytest cases: **9 passed**. These cover the correlation report
  table, raw/adjusted p-value exports, suppressed-inference CSV metadata and
  Excel correlation sheet.
- Release allowlist/traversal checks: **2/2 passed** when invoked directly
  against the active release-builder module.
- Python syntax compilation: application entry points and all active test files
  passed. ZIP CRC validation and all six extracted release-audit checks passed.

These focused checks are not a substitute for the complete Flask-backed test
suite or the Windows QA runner.

## P3-003 changes requiring regression execution

The P3-003 source adds tests for:

- Three-observation perfect Spearman correlation: coefficient remains 1.0,
  but raw and adjusted Pearson/Spearman p-values are null and marked
  descriptive-only.
- The inference boundary at n=500 and n=501.
- Pairwise sample sizes when missing values differ by pair.
- Tied ranks, missing values and non-finite numbers.
- Exclusion of suppressed p-values from the BH family.
- Report table, CSV and Excel disclosure of the method and suppression reason.
- The configurable persistent instance directory.
- Render Blueprint and GitHub Actions workflow inclusion in the source release.

## Current execution status

The complete Flask pytest suite has **not** been executed in this build
container because Flask/Werkzeug are not installed and package-index access is
unavailable. Focused source-level smoke checks and syntax/packaging checks must
not be substituted for the full suite.

The P3-002 result of 488 passed and 3 skipped is not the P3-003 result. Execute
`scripts/run_qa_windows.ps1` from a clean P3-003 extraction and require a green
GitHub Actions run on the exact commit before release acceptance.
