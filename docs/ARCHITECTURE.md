# DataForge Studio — Architecture

## Architectural style

DataForge Studio is a **modular monolith** implemented as one Flask application. It separates HTTP handling, data ingestion, analytical calculations, visualisation, findings, report construction and persistence, without introducing microservices.

## Layers

### 1. Presentation

`app/web/templates/` and `app/web/static/` contain the Jinja pages, CSS, JavaScript and SVG chart renderer.

Pages:
- Home
- Datasets and Dataset Profile
- Data Explorer
- Analysis Configuration
- Reports and Report Detail
- Analysis History
- Settings

### 2. Application and HTTP

`app/web.py` owns the `pages` and `api` Flask Blueprints. Routes validate requests, call application services and return responses. Long-running analyses are submitted to the job manager.

### 3. Data layer

`app/data/readers.py` loads supported tabular formats. `app/data/profiling.py` builds the structural profile, suggested column roles and quality indicators.

Uploaded source files are retained in immutable upload storage. The Dataset Registry stores their metadata and checksum.

### 4. Analytical layer

`app/analysis/` contains:
- `engine.py`: shared automatic/custom analysis calculations and result assembly.
- `validators.py`: configuration validation and defaults.
- `expressions.py`: restricted calculated-column expression evaluation.
- `questions.py`: supported analytical-question interpretation.

The automatic and custom modes share the same analytical engine. The selected mode affects configuration, not the underlying implementation.

### 5. Visualisation and findings

The analytical engine produces structured chart specifications, tables and findings. The browser renderer in `app/web/static/js/charts.js` turns supported chart data into SVG. It does not recalculate the underlying analysis.

### 6. Report intelligence

`app/intelligence.py` validates finding evidence and supplies deterministic narrative explanations. `app/reporting.py` constructs adaptive report sections from validated analytical results.

An optional language-model provider can be integrated behind a provider interface, but the shipped deterministic reporting path does not require an external AI service.

### 7. Exports

`app/exports.py` generates PDF, Excel and CSV artifacts. `app/reporting.py` renders a self-contained HTML report with the SVG chart renderer embedded.

### 8. Infrastructure

- `app/database.py`: SQLite schema and interrupted-job recovery.
- `app/repositories.py`: dataset, run, report and job persistence.
- `app/jobs.py`: bounded local background execution.
- `app/storage/` and `instance/`: files, artifacts and logs.

## Important source layout decision

The active Flask route module is `app/web.py`. The `app/web/` directory contains only the Flask template and static-asset folders and has no Python package initializer. The app factory explicitly configures `template_folder="web/templates"` and `static_folder="web/static"`.

This arrangement works and was preserved. Renaming either path mechanically would break imports or Flask asset/template resolution.

## Main analysis sequence

```text
Upload
  -> File validation and parsing
  -> Immutable source storage
  -> Dataset metadata and profile
  -> Automatic or custom configuration
  -> Configuration validation
  -> Shared analysis orchestrator
  -> Descriptive / exploratory / statistical / trend calculations
  -> Structured results
  -> Charts and evidence-backed findings
  -> Adaptive report construction
  -> HTML / PDF / Excel / CSV exports
  -> Persistent run and report history
```

## Data contracts

The analysis engine returns a structured result containing:
- run and dataset identifiers
- analysis summary and configuration metadata
- data-quality statistics
- descriptive and statistical results
- chart specifications
- result tables
- evidence-backed findings
- recommendations
- warnings and limitations

The report builder consumes that result; it must not invent new numerical results.

## Persistence

SQLite stores metadata and references. The filesystem stores original uploads, analysis results, reports and exports. Source datasets are not overwritten during analysis.

## Scope exclusions

There are no modules for AutoML, predictive training, model registry, inference, batch prediction, forecasting, clustering, Isolation Forest, synthetic data, association rules, NLP, vision, audio, video, geospatial, scientific/medical processing, drift monitoring, experiment tracking or model API deployment.
