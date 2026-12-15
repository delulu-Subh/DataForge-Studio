# Initial API Reference

Base path: `/api/v1`. Responses use JSON except download endpoints.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/datasets` | List datasets |
| POST | `/datasets/upload` | Upload and profile a dataset (`multipart/form-data`, field `file`) |
| GET | `/datasets/<id>` | Dataset metadata and profile |
| GET | `/datasets/<id>/preview` | Paginated preview (`offset`, `limit`) |
| GET | `/datasets/<id>/records` | Search, filter, sort and select columns for Data Explorer |
| GET | `/datasets/<id>/export` | Export the currently filtered/sorted/selected Data Explorer view as CSV |
| GET | `/datasets/<id>/default-config` | Suggested automatic analysis configuration |
| DELETE | `/datasets/<id>` | Delete dataset, related runs/reports and original upload |
| POST | `/analysis` | Start analysis (`dataset_id`, `config`) |
| GET | `/jobs/<job_id>` | Job status and completed run ID |
| GET | `/reports` | List reports |
| GET | `/reports/<run_id>` | Get structured report JSON |
| GET | `/reports/<run_id>/download/<kind>` | Download report or analytical CSV |
| GET | `/history` | List recent analysis runs |
| DELETE | `/history/<run_id>` | Delete a run and its generated report artifacts without deleting the source dataset |
| GET | `/system/diagnostics` | Check local storage/database paths |

Download kinds: `html`, `pdf`, `xlsx`, `json`, `findings-csv`, `group-analysis-csv`, `statistical-tests-csv`, `numeric-summary-csv`, `categorical-summary-csv`, `outliers-csv`, `historical-analysis-csv`, `data-quality-csv`.

`POST /analysis` returns HTTP 202 and a job ID. Poll `/jobs/<job_id>` until status is `completed` or `failed`. A completed response includes `run_id`.

## Analysis configuration

The API validates the column names, analysis modules, metrics, chart types, grouping fields, filters and custom metrics against the selected dataset. See Section 5 of the product specification for an illustrative payload.

Supported filter operators: `eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `contains`, `in`, `is_null`, `not_null`, `between`.

Supported metrics: `count`, `sum`, `mean`, `median`, `minimum`, `maximum`, `standard_deviation`, `variance`, `distinct_count`.

Supported chart types: `bar`, `histogram`, `box`, `scatter`, `line`, `heatmap`, `pie`.
