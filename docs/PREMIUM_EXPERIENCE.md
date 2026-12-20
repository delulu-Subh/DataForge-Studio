# DataForge Studio — Premium Experience Integration

## Product surface

DataForge keeps its existing Flask application factory, Jinja templates, static JavaScript, APIs, repositories, job manager, analysis services, database and report/export pipelines.

- `/` is the cinematic product landing page.
- `/workspace` is the standalone, live-data workspace dashboard.
- Existing dataset, dataset profile, explorer, analysis configuration, reports, report detail, history and settings routes remain the operational application.

The landing page's final story scene and `/workspace` include the same Jinja dashboard partial. Counts, recent datasets, reports, activity and the quality snapshot come from the repository and dataset profile; no values are fabricated.

## Seven-scene story

The existing WebGL2 renderer is integrated with seven reversible visual states:

1. Hero fan — strands enter and spread from the right.
2. Data wall — strands converge into a structured surface.
3. Analytical brush — the wall separates into distinct flows.
4. Analytical beam — strands align into one bundle.
5. Hourglass — the bundle twists and narrows through its centre.
6. Woven tube and radial iris — the bundle tightens, travels and opens.
7. Live workspace — a real Flask-rendered dashboard settles into view.

The GPU renderer uses deterministic strand seeds and batched triangle geometry. Time-based strand motion continues between scroll events; scroll-linked state interpolation is exponentially smoothed. Desktop pixel ratio is capped at 1.6 and mobile uses fewer strands and segments. Rendering pauses when the document or stage is not visible.

When WebGL2 is unavailable or the context is lost, the page falls back to a restrained CSS fibre treatment. With `prefers-reduced-motion: reduce`, animation is removed and the full story content plus dashboard are rendered as a static, readable page.

## Real capabilities represented

The capability showcase is limited to features described in the repository's feature inventory:

- Dataset ingestion for supported tabular formats; optional Parquet/Feather/Arrow and XLS readers remain dependent on their optional packages.
- Dataset profiling, column-role inference, missingness, non-finite values, duplicate review and the disclosed heuristic quality score.
- Explorer preview, pagination, search, typed filtering, sorting, column visibility/order and CSV view export.
- Descriptive summaries, exploratory relationships, grouped comparisons, Pearson/Spearman correlation, supported statistical tests, outlier review and historical descriptive aggregation.
- Evidence-backed reports, charts, methodology, limitations, findings, recommendations and supported HTML/PDF/Excel/JSON/CSV exports.
- Dataset, report and analysis-run history.

This page does not advertise predictive ML, AutoML, model training, inference, AI agents or forecasting. Historical analysis remains descriptive; outlier flags do not modify source data.

## Security and dependencies

The experience uses external static scripts and stylesheets. It does not require inline JavaScript, inline style attributes, relaxed CSP directives, remote font/CDN requests or a new frontend framework. The existing nonce-based CSP, CSRF flow, access control, response headers and no-store policy remain in place.

No Geist font files were bundled in the inspected repository. The existing Geist-first system font stack remains in use, falling back to local system fonts without a network font dependency.

## Verification

The CI workflow compiles Python, checks JavaScript syntax, runs the full pytest suite and builds/audits the immutable source release. A separate Chromium/Playwright job exercises the upload flow, explorer controls, custom analysis/report generation, exports, diagnostics, route rendering, viewport widths of 375/768/1024/1280/1440 px, reduced motion and WebGL2 fallback. Screenshots and the machine-readable audit report are uploaded as a workflow artifact.

The browser audit must pass on the exact branch commit before this change is considered visually verified. A CI screenshot audit is not a substitute for owner-side keyboard, touch, screen-reader, production data, backup/restore or security acceptance.
