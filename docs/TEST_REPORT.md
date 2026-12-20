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
