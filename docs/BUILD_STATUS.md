# DataForge Studio — Build and Verification Status

## Product scope

The active release is the local-first tabular data analysis and reporting
application. Predictive ML/AutoML, forecasting, clustering/anomaly workspaces
and specialised AI workspaces remain outside this release scope.

## P3-003 remediation

P3-003 is based on the previously validated P3-002 source candidate and retains
its security headers/CSP, private no-store responses, dataset pagination,
diagnostics live region, atomic SQLite job admission, transactional report
publication and BH correlation-family correction.

The P1 small-sample inference finding is addressed by withholding Pearson and
Spearman inferential p-values for every pair with fewer than 501
pairwise-complete observations. Coefficients remain available as descriptive
statistics; each pair and every export carries the inference status and
suppression reason. This is deliberately conservative and follows SciPy's
warning that the asymptotic Spearman p-value is accurate only for n greater than
500.

P3-003 also supports `DATAFORGE_INSTANCE_DIR` for persistent hosted storage,
includes a Render Blueprint (`render.yaml`), a Render-specific Gunicorn
requirements file, deployment instructions and a GitHub Actions CI workflow.

## Evidence available

- P3-002: owner-side Windows validation previously reported 488 passed and 3
  skipped, plus browser visual/workflow, DOM accessibility, optional-reader,
  local workload and local HTTPS checks. Those results apply to the P3-002
  artifact only.
- P3-003: the `n=3` direct engine smoke check returns rho=1.0 with null
  Pearson/Spearman p-values and null BH-adjusted values; suppression metadata
  reports one descriptive-only pair and the reason.
- P3-003 full Flask/Windows suite: **not yet run** in this build container,
  because Flask/Werkzeug are unavailable here.
- GitHub CI and hosted Render deployment: configuration added; neither has
  been executed or deployed yet.

## Release status

**P3-003 remediation candidate — verification pending.** Do not treat the
P3-002 test count or deployment checks as proof for P3-003. Run the full clean
Windows QA, build and audit the immutable source ZIP, wait for GitHub Actions,
and perform a live Render smoke test before any release approval. The Render
Blueprint uses a paid `0.5c-512mb` service and persistent disk and remains single
instance because SQLite/local filesystem storage is not designed for
horizontal scaling.
