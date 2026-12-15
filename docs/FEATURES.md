# DataForge Studio — Feature Inventory

## 1. Dataset ingestion and management

Supported core inputs:
- CSV, TSV and TXT
- JSON, JSONL and NDJSON
- XLSX and XLSM (openpyxl)
- Parquet, Feather and Arrow when `pyarrow` is installed
- XLS when `xlrd` is installed

Capabilities:
- file and extension validation
- CSV delimiter/encoding detection
- schema and header checks
- dataset IDs, upload metadata and checksums
- immutable source file retention
- profile creation after upload
- configurable file and row limits

## 2. Automatic profiling

- row and column counts
- memory footprint
- dtype and inferred role
- candidate identifier and date columns
- numeric summaries and quantiles
- categorical frequency summaries
- missing-value and non-finite counts
- duplicate rows
- constant, empty and high-cardinality fields
- data-quality score with its method disclosed

Column roles are suggestions. Users can override them in Analysis Configuration.

## 3. Data Explorer

- preview and pagination
- global value search
- typed filtering
- sorting
- column visibility
- column ordering
- pinning
- CSV export of the selected view

## 4. Descriptive analysis

- numeric summaries
- categorical frequency summaries
- count, sum, mean, median, min, max, standard deviation, variance and distinct count where applicable
- distribution summaries and charts

## 5. Exploratory analysis

- univariate analysis
- bivariate analysis for compatible data types
- grouped and comparative summaries
- numeric/categorical relationships
- pairwise numeric correlations

## 6. Statistical analysis

- Pearson and Spearman correlations
- Welch's unequal-variance t-test for two-group mean comparisons
- Kruskal-Wallis rank test for comparisons across three or more groups
- normality diagnostics with explicit sample-size caveats
- Fisher's exact test for sparse 2×2 contingency tables
- fixed-margin Monte Carlo chi-square procedure for larger sparse contingency tables
- asymptotic chi-square only when every expected cell frequency is at least five
- effect sizes and confidence intervals where supported
- Benjamini–Hochberg correction across the tests emitted by a run

Each result exposes a reliability status and assumption review. Independence, repeated-measure structure, sampling design and population representativeness cannot be established from arbitrary uploaded values; statistical outputs remain exploratory. Correlation is not presented as causation.

## 7. Outlier review

- IQR-based flags
- Z-score flags where suitable
- per-column counts and proportions
- review-oriented explanations

Flags are not automatic corrections or evidence that a value is erroneous.

## 8. Historical descriptive analysis

- date-column profiling
- daily, weekly, monthly, quarterly or yearly aggregation
- period comparisons and changes between adjacent observed calendar periods
- complete daily, weekly, monthly, quarterly or yearly calendars between the first and last valid dates
- explicit no-source-row gap markers, distinct from observed periods with missing measures
- historical trend charts that show gaps as missing points instead of false zero values
- gap warnings and a 10,000-period expansion safety bound

No-source-row periods are zero-filled in the summary and marked as gaps; this is not proof of zero real-world activity. Changes are suppressed across gaps or missing-measure periods. This is descriptive historical analysis, not forecasting.

## 9. Custom Analysis Builder

Users can choose:
- columns and roles
- analysis modules
- summary metrics
- grouping columns
- filters
- supported calculated fields
- analytical questions from the supported question grammar
- chart types
- report sections
- historical granularity

Calculated fields use a restricted expression parser, not arbitrary Python or JavaScript execution.

## 10. Visualisation

The local SVG renderer supports the chart types emitted by the analytical engine:
- bar
- histogram
- box plot
- scatter
- line
- correlation heatmap
- pie

The report page and standalone HTML output separate chart titles, descriptions, plotting areas and footers. Small-screen chart regions can be scrolled internally.

## 11. Findings and recommendations

Findings are generated from calculated outputs and store their evidence, sample size and source analysis. Recommendations are separately labelled and must be interpreted in context.

## 12. Reporting and exports

- adaptive executive summary and report sections
- methodology, warnings and limitations
- HTML report with embedded SVG renderer
- PDF with chart images
- Excel workbook with structured result sheets
- CSV exports for findings, grouped summaries, statistical tests, raw and BH-adjusted correlation p-values, numeric summaries, categorical summaries, outliers, historical summaries and data-quality results
- saved report and run history

Display formatting is separate from stored numeric precision.

## 13. History and settings

- persistent run records
- saved report reopening
- report re-download
- run deletion without deleting the source dataset
- application diagnostics
- local configuration

## Explicitly excluded

No classification/regression AutoML, model training, model registry, model inference, batch prediction, clustering workspace, Isolation Forest, synthetic data, association rules, forecasting, NLP, computer vision, audio, video, geospatial, scientific/medical processing, model drift, experiment tracking or model API deployment.
