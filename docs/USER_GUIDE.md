# DataForge Studio User Guide

## 1. Start DataForge on Windows

Open PowerShell in the project folder:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-production.txt
python run.py
```

Open `http://127.0.0.1:5000`. Stop the application with `Ctrl+C`.

## 2. Upload a dataset

Open **Datasets**, choose a CSV, TSV, TXT, JSON, JSONL/NDJSON, Excel or supported columnar file, and select **Upload and profile**. The source upload is retained unchanged. The Dataset Profile shows the detected column roles, dimensions, missing values, non-finite numbers, duplicates and initial summaries.

A small demonstration dataset is included at `examples/sales_demo.csv`.

## 3. Explore the dataset

Open **Explore data** from the Dataset Profile. Search all columns, add up to 20 filters, sort by a column, hide or reorder columns, pin a column, paginate through records and export the current view to CSV.

## 4. Configure automatic analysis

Choose **Configure analysis** and leave **Automatic analysis** selected. DataForge selects calculations and charts according to the detected column roles. Review the inferred column roles before starting. Identifier columns are excluded from analysis by default.

## 5. Configure custom analysis

Select **Custom analysis**. Assign each column one role: numeric, categorical, datetime, identifier, text or ignored. Select the analysis modules, metrics, one or more grouping dimensions, filters, date granularity, chart types and report sections. Multiple grouping dimensions are combined into observed group combinations, with a 2,000-row result limit. Optional custom calculated fields use a restricted formula grammar; arbitrary Python is not executed.

An example configuration is provided in `examples/custom_analysis.json`. Its column names correspond to `examples/sales_demo.csv`.

## 6. Review the report

After starting an analysis, the page displays the job stage. When it completes, the report opens automatically. Review dataset quality, descriptive tables, correlations, group comparisons, statistical tests, outlier review, historical summaries, findings, recommendations and charts where supported by the data and selected configuration.

The report is adaptive: sections without suitable data or selected calculations are omitted. The dashboard and exported report consume the same stored result payload.

## 7. Export

The report page offers interactive HTML, PDF and Excel exports, plus separate CSV exports for findings, numeric summaries, categorical frequencies, group analysis, statistical tests, correlations (raw and BH-adjusted p-values), outlier review, historical summaries and data-quality details. Charts in the interactive report use the bundled, self-contained SVG renderer and can be exported as SVG or PNG without a Plotly CDN. The standalone HTML report embeds the same renderer. PDF chart images are rendered locally using Matplotlib.

## 8. Understand the limitations

- DataForge performs descriptive and exploratory analysis. It does not train predictive models or forecast future values.
- Column roles are suggestions and should be reviewed.
- A data-quality score is a heuristic, not a standard certification.
- Correlation is not causation.
- Statistical tests require domain review of sampling design and assumptions.
- Outlier flags are candidates for review, not automatic data errors.
- The current narrative provider is deterministic. A live LLM provider is not configured or bundled.
- Parquet, Feather, Arrow and legacy XLS require optional reader dependencies.
