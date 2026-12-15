# Feature Guide

## Dataset ingestion and profile

Upload supported tabular files. DataForge validates the extension, parses the table, calculates dimensions and column roles, and stores a profile. Original uploads remain immutable.

## Data quality

Calculates missing cells, non-finite numeric values, exact duplicate rows, constant columns and completeness indicators. The quality score is labelled as a heuristic. It is not a certification. Positive and negative infinite numeric values are reported separately from missing values and are excluded from numeric summaries.

## Data Explorer

Provides paginated previews and global cell search. Search results are paginated server-side.

## Descriptive analytics and EDA

Provides numeric and categorical summaries, distributions, pairwise relationships, group aggregations and selected chart types.

## Statistical analysis

Provides Pearson/Spearman correlation, D'Agostino-Pearson normality diagnostics where sample size permits, Welch independent-samples t-tests for two groups, Kruskal-Wallis tests for three or more groups, and chi-square/Fisher/Monte Carlo association tests where appropriate. Group and categorical tests include effect-size fields where applicable; Welch tests include a mean-difference confidence interval. Correlation Pearson/Spearman raw p-values are preserved and BH-adjusted together in one declared correlation family; the family size is included in results. Statistical-test p-values also receive BH adjustment across the statistical tests produced in the run. Sampling independence and other domain assumptions remain the analyst's responsibility.

## Outlier review

Uses the 1.5×IQR rule and a 3-standard-deviation z-score review to flag potential outliers. It never modifies or removes records.

## Historical date analysis

Aggregates selected numeric measures by day, week, month, quarter or year for selected datetime fields, including period-over-period descriptive changes. It is descriptive only and does not forecast.

## Custom analysis

Allows selected columns, metrics, filters, multiple group-by dimensions, chart types, report sections and safe calculated fields. Group combinations are capped at 2,000 output rows to avoid uncontrolled result expansion. The supported formula syntax includes column identifiers, arithmetic operators, parentheses and `abs`, `sqrt`, `log`, `log10`, `exp`, `round`, `minimum`, and `maximum`. Formula column names must be valid Python identifiers and should not contain spaces.

## Custom analytical questions

A constrained question interpreter maps selected-column questions to supported calculations: group-level sum/mean comparisons, pairwise correlations and monthly historical summaries. Unsupported questions receive an explanation instead of a guessed answer.

## Findings and report intelligence

Finding descriptions are built from actual computed results. Recommendations are separate from findings. A provider-independent narrative interface exists, but the default is deterministic and does not call an LLM.

## Reports and exports

Each completed run saves a structured report, interactive standalone HTML, PDF with static chart images, and an Excel workbook. Individual CSV exports are available for findings, numeric summaries, categorical frequencies, group-analysis rows, statistical tests, raw and BH-adjusted correlation p-values, outlier review, historical period summaries and data-quality details. Charts use the self-contained SVG renderer and can be exported as SVG or PNG without a third-party chart CDN. The standalone HTML export embeds the renderer; the PDF embeds locally rendered chart images.
