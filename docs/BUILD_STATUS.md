# DataForge Studio — Build and Verification Status

## Product scope

The active product is a focused tabular data analysis and reporting application.
Predictive ML/AutoML, forecasting, clustering/anomaly workspaces and specialised
AI workspaces remain outside the product scope.

## P3-003 engineering baseline

P3-003 retains the modular Flask architecture, analytical engine, profiling,
readers, report generation, deterministic findings, SVG chart renderer,
PDF/Excel/HTML/CSV exports, security headers/CSP, private no-store responses,
dataset pagination, diagnostics live region, atomic SQLite job admission,
transactional report publication and conservative correlation inference policy.

The inference policy withholds Pearson and Spearman inferential p-values for
pairs with fewer than 501 pairwise-complete observations while retaining
descriptive coefficients and suppression metadata. This does not make every
analysis suitable for every possible dataset; numerical benchmark coverage
remains a useful next step.

## Latest baseline CI evidence

GitHub Actions **DataForge CI run #8** completed successfully on baseline
commit `5ea85b5511de1cdc37981db174a905087c6b42d4` on 20 December 2026.
The configured job successfully completed source compilation, the active
pytest suite, immutable source-release construction and extracted release
audit.

This is CI evidence for that exact commit. It is not Windows QA, live Render
verification, a browser acceptance report or multi-user isolation evidence.

## Current limitations

- Render production workflow has not been independently smoke-tested here.
- The current shared Basic Authentication workspace does not provide
  per-user dataset ownership or cross-user isolation.
- SQLite and local persistent filesystem storage remain a single-instance
  deployment constraint.
- Browser keyboard/touch acceptance, Lighthouse measurements and broader
  production security review remain separate verification tasks.
- Retry, cancellation, timeout and durable queue semantics remain future
  reliability work; a queue service should be introduced only when usage
  justifies the operational cost.

## Release acceptance

**Engineering baseline: CI verified. Production verification: pending.**
Do not describe this release as a verified multi-user SaaS product or as
production-certified. Complete live upload-to-export smoke testing, backup and
restore validation, cross-platform/browser checks and the separate
authentication/ownership remediation before making those claims.

The Render Blueprint uses a paid `0.5c-512mb` service and persistent disk.
The SQLite/local-filesystem configuration is intentionally single-instance.


## Premium experience redesign

The premium experience implementation is being developed on `feature/dataforge-premium-experience`. It is not part of the production baseline until the branch's regression and browser UI-audit jobs pass, the change is merged, and Render reports the corresponding commit as live. See `docs/PREMIUM_EXPERIENCE.md` for the intended integration and verification boundaries.
