# DataForge Studio — Test Report

## Evidence boundary

The historical P3-002 candidate received an owner-side Windows QA result of
488 passed and 3 skipped, plus browser, DOM accessibility, optional-reader,
local load and local HTTPS checks. Those results apply to the P3-002 artifact
only and must not be carried forward as P3-003 or current production evidence.

## P3-003 focused verification

The P3-003 release work recorded focused correlation/inference and report/export
checks, release allowlist/traversal checks, source compilation, ZIP CRC
validation and six extracted release-audit checks. Those focused checks are
not a substitute for the configured active regression suite or Windows QA.

## Latest GitHub CI evidence — baseline commit

- Commit: `5ea85b5511de1cdc37981db174a905087c6b42d4`
- Commit subject: `Fix Render readiness health-check authentication`
- Workflow: **DataForge CI**, run **#8**.
- Run ID: `50596055092`.
- Result: **completed successfully** on 20 December 2026.
- The job completed successfully for Python source compilation, the active
  pytest regression suite, immutable source-release construction and the
  extracted release audit.

The workflow invokes `python -m pytest -q`; the recorded workflow summary
establishes a successful job, but this report does not infer a test count from
the summary alone. The evidence applies to the exact baseline commit above.

## Verification boundaries

- The successful CI run is Ubuntu-based and uses Python 3.12.
- It does not establish that the Windows QA runner passed on this commit.
- It does not establish independent browser, keyboard, touch or Lighthouse
  acceptance.
- It does not prove a live Render upload -> profile -> analysis -> report ->
  export workflow.
- It does not prove multi-user ownership or cross-user data isolation.
- It does not constitute production certification.

## Next required verification

Run the Windows QA procedure from a clean checkout, inspect the frontend in
real desktop and mobile browsers, exercise keyboard and touch paths, and perform
a non-sensitive end-to-end smoke test against the deployed Render service.
Do not approve production release until those checks and the separate
multi-user data-isolation remediation have their own evidence.


## Premium experience exact-commit verification

- Commit: `e1158815192b61cb8fec2f800930c13f649a871e`
- Workflow: **DataForge CI**, run ID `50605873440`, push event on exact HEAD.
- Result: completed successfully on 20 December 2026.
- Pytest: **203 passed in 12.23 seconds**.
- Python compilation, JavaScript syntax, immutable release archive and extracted release audit: passed.
- Chromium/Playwright UI audit: passed. 55 screenshots across 375, 768, 1024, 1280 and 1440 px; no layout issues, browser console errors or uncaught page errors.

Run: https://github.com/delulu-Subh/DataForge-Studio/actions/runs/50605873440
Visual audit artifact: https://github.com/delulu-Subh/DataForge-Studio/actions/runs/50605873440/artifacts/17358315402

These checks apply to `e115881`, not the remediation branch. The remediation branch must pass its own exact-commit CI before merge.


## Production-readiness remediation — exact-head verification

- Branch: `production-readiness-remediation`
- Exact commit: `7a06efce5a774bfeaeb4b1f0cd9477c6d0da6faa`
- Workflow: **DataForge CI**, run `50612713782`; completed successfully on 20 December 2026.
- Ubuntu 3.12 regression suite: **231 passed in 10.34 seconds**.
- Ubuntu JavaScript syntax and Python compilation: passed.
- Immutable source archive construction and extracted source-release audit: passed.
- Windows 2022 / PowerShell isolated QA: **231 passed in 31.80 seconds**; restore archive path validator passed all **21 positive/negative cases**; JavaScript syntax check passed; script ended with `QA commands completed successfully.`.
- Chromium responsive/browser audit: **55 screenshots** across viewport widths **375, 768, 1024, 1280 and 1440 px**. Machine-readable audit reported `passed: true`, with empty `layout_issues`, `console_errors` and `page_errors` arrays.
- UI artifact: https://github.com/delulu-Subh/DataForge-Studio/actions/runs/50612713782/artifacts/17360691697
- Run: https://github.com/delulu-Subh/DataForge-Studio/actions/runs/50612713782

These checks establish source/build/test and browser behavior for the exact branch commit. They do not establish a production upload-to-report smoke test against the live Render service, Windows screen-reader acceptance, external security penetration testing, or durable backup/restore acceptance on an attached production disk. The live Render service remains Free/ephemeral at this verification point; do not deploy the persistent-storage-required Blueprint until the paid volume is attached and existing data is migrated.
