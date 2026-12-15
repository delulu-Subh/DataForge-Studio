# DataForge Studio — Analytical Correctness Audit and Consolidated Fixes

**Audit scope:** deterministic calculations, grouped summaries, statistical-test selection and caveats, historical calendar continuity, chart consistency, and report/export completeness.

**Source baseline:** `DATAFORGE_Studio_Redesigned_Final_QA.zip`, with the previous analytical correction set applied in the working copy.  
**Current status:** P3-003 small-sample correlation inference remediation implemented; complete Flask/Windows verification is pending in the target environment.

## Consolidated corrections

### DF-AN-001 — Multiple grouping dimensions were silently ignored

**Severity:** High  
**Finding:** configuration validation accepted multiple `group_by` columns, but `_group_analysis` used only the first dimension.

**Correction:** grouped summaries now use every selected dimension. The result schema contains `group_columns` and `group_values`; legacy `group_column` and `group_value` remain for single-dimension groupings. Findings and chart labels reflect all dimensions.

**Verification:** controlled two-dimension grouping checks exact totals and chart labels.

### DF-AN-002 — Grouped results were silently truncated

**Severity:** High  
**Finding:** results above 2,000 rows were silently cut off.

**Correction:** the engine checks the expected output size before materialisation and raises `AnalysisError` when the 2,000-row bound would be exceeded. It does not return a partial result.

**Verification:** a controlled 2,025-row result raises the explicit limit error.

### DF-AN-003 — Negative-base historical percentage changes used an absolute denominator

**Severity:** Medium  
**Finding:** the previous implementation divided by `abs(previous_sum)`, which can reverse the sign for negative bases.

**Correction:** the calculation uses `(current - previous) / previous * 100`. A zero prior-period base returns `null`.

**Verification:** negative-base and zero-base regression tests.

### DF-AN-004 — Sparse contingency tables relied on asymptotic chi-square p-values

**Severity:** Medium  
**Finding:** expected frequencies below five were flagged but the engine still returned the asymptotic chi-square p-value.

**Correction:** method selection now depends on expected frequencies:

- A sparse 2×2 table uses the two-sided Fisher exact test.
- A larger sparse table uses a fixed-margin Monte Carlo chi-square test with 9,999 simulated tables, a deterministic seed, and a reported Monte Carlo standard error.
- The asymptotic chi-square test is used only when every expected cell frequency is at least five.

The result includes the method, reliability status, minimum expected frequency, and warning/assumption notes.

**Verification:** tests compare the 2×2 p-value to SciPy's Fisher exact result and verify reproducibility for a sparse 3×2 table.

### DF-AN-005 — Report construction dropped grouped rows before export

**Severity:** Medium  
**Finding:** report construction cut grouped rows to 500 before rendering.

**Correction:** report construction retains every engine result up to the engine's 2,000-row bound. HTML/PDF preview limits disclose omitted display rows; Excel retains complete grouped data.

**Verification:** a 600-row grouped report retains all rows and the HTML preview discloses its 100-row display limit.

### DF-AN-006 — Unused pandas categorical levels appeared as empty groups

**Severity:** Medium  
**Finding:** grouping with `observed=False` could emit defined but unobserved categorical levels.

**Correction:** grouped aggregation uses `observed=True`.

**Verification:** an unused `North` level is excluded while observed `East` and `West` totals remain correct.

### DF-AN-007 — Statistical outputs did not adequately disclose untestable assumptions

**Severity:** High  
**Finding:** a tabular dataset alone cannot establish independent observations, repeated-measure structure, sampling design, population representativeness, or selection bias. A p-value could therefore be misread as a fully validated inference.

**Correction:** statistical results now carry a `reliability_status`, `assumption_review`, and explicit interpretation. Group-level Shapiro-Wilk diagnostics are displayed as diagnostics, not proof of normality. Two-group mean comparisons retain Welch's unequal-variance t-test. Comparisons across three or more groups use the rank-based Kruskal-Wallis test rather than ordinary one-way ANOVA; its similarly-shaped-distribution requirement is disclosed for location-shift interpretation. Statistical reports include reliability and assumption columns. Dataset result limitations and warnings repeat the key caveats.

**Important boundary:** independence and sampling design cannot be inferred from arbitrary uploaded values. The application now makes that limitation explicit; it does not claim to certify those assumptions.

**Additional correction:** Welch's test now returns no inferential p-value when both groups have zero or numerically negligible within-group variance; it marks the test as not estimable instead of accepting SciPy's degenerate result.

**Verification:** tests check assumption metadata, diagnostic output, Kruskal-Wallis selection, degenerate-variance handling, and report visibility.

### DF-AN-008 — Historical summaries skipped periods with no source records

**Severity:** Medium  
**Finding:** historical output included only observed periods. A missing month/week/day was invisible, and changes could be interpreted as consecutive calendar-period changes when they were actually changes between observed periods.

**Correction:** historical aggregation now materialises every calendar period between the first and last valid dates. Periods with no source rows are marked `is_gap=true`, `source_row_count=0`, `period_status=no_source_rows_zero_filled`, `count=0`, and `sum=0`. Periods containing source rows but no valid numeric measure retain a null sum and a separate status. `comparison_status` explains why a change is or is not available. Period changes are calculated only between adjacent calendar periods where both periods are observed and contain valid measure values; changes across synthetic gaps or invalid-measure periods are null. Line charts keep the calendar period but render the gap as a missing point rather than a false zero. The SVG renderer explicitly preserves null values and starts a new line segment after each gap instead of coercing null to zero or connecting across the missing period. HTML/PDF reports, Excel and historical CSV exports include the gap and comparison metadata.

**Safety bound:** historical calendar expansion is capped at 10,000 periods per date column. A larger range raises a clear `AnalysisError` and asks the user to filter or select a coarser granularity.

**Verification:** tests cover absent months, observed rows with null measures, suppressed gap comparisons, a historical-range limit, chart gap data, SVG renderer null handling, report wording, and HTML/Excel/CSV metadata.

### DF-AN-009 — Custom analytical questions included unused categorical levels

**Severity:** Medium  
**Finding:** the custom-question group aggregation used `observed=False`. A pandas categorical column with an unused level could therefore produce a synthetic zero-total group. For data containing only negative measure values, that empty group could incorrectly be selected as the highest-total group.

**Correction:** custom-question aggregation now uses `observed=True`, matching the grouped-analysis engine and excluding unobserved category levels while retaining observed missing-value groups.

**Verification:** a controlled categorical dataset with negative values and an unused `North` category must return the observed `West` group, not the unused level.

### DF-AN-010 — SVG line renderer coerced calendar-gap nulls to zero

**Severity:** Medium  
**Finding:** the Python chart specification correctly emitted `null` for a missing calendar period, but the browser renderer used `Number(null)`, which evaluates to zero. It would therefore draw a false zero point and could connect observations across the gap.

**Correction:** the SVG chart renderer preserves null/undefined/empty values as missing points, retains their x-axis positions, renders only valid point markers, and starts a new SVG path segment after a missing point. It does not connect a line across the missing calendar period.

**Verification:** the frontend contract test checks null preservation and segment breaks; `node --check app/web/static/js/charts.js` passes. A current Playwright visual audit is still required on Windows.

## Verification results

Executed in the available runtime:

```text
python -m pytest -q --ignore=tests/test_web_integration.py
90 passed

python -m compileall -q app run.py scripts/visual_audit.py
passed
```

The full test command was also attempted. The four tests in `tests/test_web_integration.py` cannot be collected/executed because Flask is not installed in this runtime (`ModuleNotFoundError: No module named 'flask'`). Flask is already declared in `pyproject.toml` as a core dependency. Installing it was previously attempted, but package-network/DNS access was unavailable. These are unexecuted integration tests, not passing tests and not application assertion failures.

## Remaining verification boundary

- The four Flask test-client integration tests must be executed in a clean environment with project dependencies installed. This runtime cannot access the user's Windows machine, so Windows-specific execution cannot be claimed here.
- The prior browser layout audit was not rerun in this phase. The SVG renderer was updated to preserve null historical gaps; no CSS was changed. Browser review of a gap-containing report is still required on the target Windows environment.
- Statistical tests remain exploratory. No code can infer independence, repeated-measure structure, sampling design, representativeness, selection bias, or domain validity solely from arbitrary tabular values. Users must review the reported assumptions.
- Fisher exact and Monte Carlo procedures address sparse expected frequencies, but they do not remedy biased sampling or dependence between observations.
- Zero-filled calendar gaps indicate no uploaded source rows for that period; they do not prove that real-world activity was zero. DataForge suppresses changes across those gaps to avoid treating them as observed activity.

## Release assessment

**Analytical correctness fixes implemented; conditionally ready for integration retest.** The 87 non-web tests pass. Do not claim the full application suite passes until the four Flask integration tests run successfully in a clean dependency-complete environment and the updated historical-gap report is visually checked.


### DFR-AN-005 — Correlation p-values did not control the false-discovery rate

**Severity:** P2

**Finding:** the correlation engine reported raw Pearson and Spearman p-values for each eligible pair but did not adjust for the number of correlation tests. With the 30-column computation bound, up to 435 pairs and 870 method-specific p-values can be reported in one run. Selecting apparently small raw p-values from that family inflates false-positive risk.

**Correction:** the engine now preserves `pearson_p` and `spearman_p` and adds `pearson_p_bh_adjusted` and `spearman_p_bh_adjusted`. All finite, valid Pearson and Spearman p-values from the eligible pairs are adjusted together as one Benjamini-Hochberg family for the run. Missing, non-finite or out-of-range p-values are excluded from the family and retain null adjusted values. The result records the method, family definition, total valid tests, per-method valid test counts and the exploratory alpha of 0.05.

**Reporting and exports:** HTML/PDF report tables distinguish raw and adjusted p-values and describe the declared family. Excel includes a Correlations worksheet with the pair results and adjustment metadata. The report download menu exposes a dedicated Correlations CSV containing raw p-values, adjusted p-values, sample sizes and family metadata.

**Interpretation boundary:** BH adjustment controls the expected false-discovery proportion under its statistical conditions; it does not correct confounding, repeated-measure dependence, sampling bias, selective analysis outside the reported family or practical-importance issues. Correlations remain exploratory and do not establish causation.

**Verification:** exact BH hand-calculation fixtures; preservation of input positions and nulls; a controlled six-test Pearson/Spearman family; a 30-column fixture proving 435 pairs and 870 p-values are included; report table; Excel workbook; CSV download and API allowlist regressions. Full Windows pytest and browser QA remain required for the candidate.



## DFG-AN-001 — Small-sample correlation p-values were misleading (P1)

**Finding:** the three-row perfect-rank example (`x=[1,2,3]`,
`y=[1,2,3]`) received Spearman rho 1.0 and an asymptotic p-value of 0.000,
although the exact two-sided permutation reference is approximately 0.3333.
SciPy documents its asymptotic Spearman p-value as accurate only for very large
samples (`n > 500`).

**Correction:** P3-003 retains Pearson and Spearman coefficients as descriptive
statistics but withholds both inferential p-values below 501 pairwise-complete
observations. Pairs record `descriptive_only_p_values_suppressed`, a null p-value
method and an explicit suppression reason. At 501 or more complete observations,
the existing raw-p-value and Benjamini-Hochberg adjustment path is used. Null
p-values are excluded from the adjustment family. Reports, XLSX and CSV include
the sample size, inference status, method and suppression reason.

**Verification added:** regression cases cover n=3, n=500, n=501, ties, pairwise
missingness, non-finite values and the exclusion of suppressed tests from the
BH family. Full Flask/Windows QA and a fresh independent audit remain pending.
