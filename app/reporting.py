from datetime import datetime, timezone
from html import escape
import json


def _table(columns, rows, caption=None):
    return {"columns": columns, "rows": rows, "caption": caption or "Analysis results"}


def _format_display_value(value):
    """Human-friendly report formatting; stored analytical values remain unchanged."""
    import math
    from numbers import Integral, Real

    if value is None:
        return "—"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, Integral):
        return f"{int(value):,}"
    if isinstance(value, Real):
        number = float(value)
        if not math.isfinite(number):
            return "—"
        if abs(number - round(number)) < 1e-10:
            return f"{int(round(number)):,}"
        if 0 < abs(number) < 0.001:
            return format(number, ".3g")
        return f"{number:,.3f}".rstrip("0").rstrip(".")
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_format_display_value(item) for item in value) + "]"
    if isinstance(value, dict):
        return "; ".join(f"{key}: {_format_display_value(item)}" for key, item in value.items())
    return str(value)


def build_report(dataset, run, result, narrative_service=None):
    """Build an adaptive report exclusively from validated analytical results."""
    from .intelligence import NarrativeService
    profile = dataset["profile"]
    narrative = narrative_service or NarrativeService()
    findings = narrative.explain_findings(result.get("findings", []))
    sections = [
        {
            "id": "executive_summary",
            "title": "Executive Summary",
            "paragraphs": [
                f"The analysis examined {result['summary']['analysed_rows']:,} of {result['summary']['source_rows']:,} source observations across {result['summary']['analysed_columns']} selected columns.",
                f"The analysis produced {len(findings)} evidence-backed findings and {len(result.get('charts', []))} charts.",
            ],
        },
        {
            "id": "dataset_overview",
            "title": "Dataset Overview",
            "paragraphs": [
                f"Source file: {dataset['filename']}",
                f"Dataset dimensions: {profile['row_count']:,} rows by {profile['column_count']:,} columns.",
                f"Approximate in-memory size: {profile['memory_bytes']:,} bytes.",
            ],
            "tables": [_table(
                ["Column", "Detected type", "Suggested role", "Missing", "Unique"],
                [[c["name"], c["dtype"], c["role"], c["missing_count"], c["unique_count"]] for c in profile.get("columns", [])],
                "Column inventory and suggested roles",
            )],
        },
    ]

    quality = result.get("data_quality") or {}
    if quality:
        quality_rows = [
            [column, count, round(100 * count / max(1, quality.get("rows", 0)), 3)]
            for column, count in quality.get("missing_by_column", {}).items()
        ]
        sections.append({
            "id": "data_quality",
            "title": "Data Quality Assessment",
            "paragraphs": [
                f"Missing cells: {quality.get('missing_cells', 0):,} ({quality.get('missing_percent', 0):.2f}% of source cells).",
                f"Non-finite numeric values: {quality.get('non_finite_cells', 0):,}.",
                f"Exact duplicate rows: {quality.get('duplicate_rows', 0):,} ({quality.get('duplicate_percent', 0):.2f}% of source rows).",
                f"Constant columns: {len(quality.get('constant_columns', []))}; fully empty columns: {len(quality.get('empty_columns', []))}; high-cardinality columns: {len(quality.get('high_cardinality_columns', []))}.",
                "Quality indicators describe the original source observations and do not replace domain-specific validation.",
            ],
            "tables": [
                _table(["Column with missing values", "Missing cells", "Percent of source rows"], quality_rows, "Missing values by column")
                if quality_rows else _table(["Data-quality indicator", "Columns"], [
                    ["Constant", ", ".join(quality.get("constant_columns", [])) or "None"],
                    ["Fully empty", ", ".join(quality.get("empty_columns", [])) or "None"],
                    ["High cardinality", ", ".join(quality.get("high_cardinality_columns", [])) or "None"],
                ], "Columns requiring data-quality review")
            ],
        })

    stats = result.get("statistics", {})
    descriptive = stats.get("descriptive", {})
    numeric = descriptive.get("numeric", {})
    categorical = descriptive.get("categorical", {})
    if numeric or categorical:
        tables = []
        paragraphs = []
        if numeric:
            paragraphs.append(f"Descriptive statistics were calculated for {len(numeric)} selected numeric columns.")
            paragraphs.append(
                "Numeric counts distinguish finite observations used in calculations, "
                "source missing values, non-finite values excluded from calculations, "
                "and non-null values that could not be parsed as numbers. Counts refer "
                "to the analysed rows after the selected filters."
            )
            tables.append(_table(
                ["Column", "Finite count", "Source missing", "Non-finite", "Unparseable", "Mean", "Mean CI 95%", "Median", "Minimum", "Maximum", "Standard deviation", "Skewness", "Kurtosis"],
                [[c, v.get("non_missing_count"), v.get("missing_count"), v.get("non_finite_count", 0), v.get("invalid_count", 0), v.get("mean"), v.get("mean_ci_95"), v.get("median"), v.get("minimum"), v.get("maximum"), v.get("standard_deviation"), v.get("skewness"), v.get("kurtosis")] for c, v in numeric.items()],
                "Numeric descriptive statistics and excluded-value counts",
            ))
        if categorical:
            paragraphs.append(f"Frequency summaries were calculated for {len(categorical)} categorical or text columns. The table lists the most frequent values returned by the analysis engine.")
            cat_rows = []
            for column, values in categorical.items():
                for rank, item in enumerate(values.get("top_values", []), start=1):
                    cat_rows.append([column, rank, item.get("value"), item.get("count"), item.get("percent")])
            tables.append(_table(["Column", "Rank", "Value", "Count", "Percent of analysed rows"], cat_rows, "Most frequent categorical and text values"))
        sections.append({"id": "descriptive_analysis", "title": "Descriptive Statistics and Frequencies", "paragraphs": paragraphs, "tables": tables})

    correlation_stats = stats.get("correlations", {})
    correlations = correlation_stats.get("pairs", [])
    if correlations:
        adjustment = correlation_stats.get("adjustment", {})
        if adjustment.get("method") == "Benjamini-Hochberg":
            correlation_paragraphs = [
                "Pearson and Spearman coefficients describe pairwise linear and rank-based association. Correlation does not establish causation.",
                (
                    "Pearson and Spearman p-values are adjusted together as one "
                    "Benjamini-Hochberg false-discovery-rate family across all eligible "
                    f"correlation tests in this run ({adjustment.get('total_tests', 0):,} tests; "
                    f"{adjustment.get('pearson_tests', 0):,} Pearson and "
                    f"{adjustment.get('spearman_tests', 0):,} Spearman). The declared "
                    f"exploratory threshold is {adjustment.get('alpha', 0.05):.2f}. "
                    "Pearson p-values use SciPy's exact beta-null calculation under its "
                    "independent-normality assumptions for pairs with at least three observations. "
                    "Spearman p-values use SciPy's default large-sample approximation and are "
                    "suppressed for pairs with fewer than 501 pairwise-complete observations. This distinction is "
                    "recorded per pair; a withheld Spearman p-value does not invalidate an "
                    "available Pearson result."
                ),
                (
                    "Formal FDR control assumes independent or suitably positively dependent "
                    "p-values; correlation tests can be dependent because pairs share variables "
                    "and observations. The adjustment does not address confounding, sampling "
                    "bias, selective analysis outside this family, or practical importance. "
                    "Each pair uses pairwise-complete observations; sample sizes can differ."
                ),
            ]
        else:
            correlation_paragraphs = [
                "Pearson and Spearman coefficients describe pairwise linear and rank-based association. Correlation does not establish causation.",
                "This stored result contains raw correlation p-values but no verified multiple-comparison adjustment metadata. Treat significance screening as unadjusted and exploratory.",
            ]
        sections.append({
            "id": "relationships",
            "title": "Relationships and Correlations",
            "paragraphs": correlation_paragraphs,
            "tables": [_table(
                [
                    "Column A", "Column B", "Pearson r", "Pearson raw p",
                    "Pearson BH-adjusted p", "Spearman rho", "Spearman raw p",
                    "Spearman BH-adjusted p", "Sample size", "Inference status",
                    "P-value method", "P-value suppression reason",
                ],
                [[
                    x["column_a"], x["column_b"], x["pearson_r"], x["pearson_p"],
                    x.get("pearson_p_bh_adjusted"), x["spearman_rho"],
                    x.get("spearman_p"), x.get("spearman_p_bh_adjusted"),
                    x["sample_size"], x.get("inference_status"),
                    x.get("p_value_method"), x.get("p_value_suppression_reason"),
                ] for x in correlations],
                "Pairwise numeric relationships with raw and BH-adjusted p-values",
            )],
        })

    tests = stats.get("statistical_tests", [])
    if tests:
        sections.append({
            "id": "statistical_tests",
            "title": "Statistical Tests",
            "paragraphs": [
                "P-values are adjusted using the Benjamini-Hochberg procedure across the tests produced in this run. Sparse 2×2 contingency tables use Fisher's exact test; larger sparse tables use fixed-margin Monte Carlo chi-square sampling; tables meeting expected-count guidance use the asymptotic chi-square test.",
                "Group comparisons and distribution diagnostics remain exploratory. Independence, sampling design, population representativeness and all domain-specific assumptions cannot be established from uploaded values alone. Review the reliability status and assumption notes before interpretation.",
            ],
            "tables": [_table(
                ["Method", "Variables", "Statistic", "Raw p", "BH-adjusted p", "Effect size", "N", "Reliability status", "Reliability warning", "Assumption review"],
                [[x["method"], x.get("numeric_column") or f"{x.get('column_a')} × {x.get('column_b')}", x.get("statistic"), x.get("p_value"), x.get("p_value_bh_adjusted"), x.get("cohens_d", x.get("epsilon_squared", x.get("cramers_v"))), x.get("sample_size"), x.get("reliability_status"), x.get("reliability_warning") or x.get("distribution_warning"), x.get("assumption_review", x.get("assumptions"))] for x in tests],
                "Statistical test results, reliability status and assumption review",
            )],
        })

    groups = result.get("tables", {}).get("group_analysis", [])
    if groups:
        columns = list(dict.fromkeys(k for row in groups for k in row.keys()))
        sections.append({
            "id": "group_comparisons",
            "title": "Group Comparisons",
            "paragraphs": ["Group summaries use all selected grouping dimensions and numeric measures."],
            "tables": [_table(columns, [[row.get(c) for c in columns] for row in groups], "Selected aggregations by group")],
        })

    outliers = stats.get("outliers", [])
    if outliers:
        sections.append({
            "id": "outliers",
            "title": "Outlier Review",
            "paragraphs": ["The IQR rule identifies observations outside 1.5 times the interquartile range. Z-score counts are also shown where calculated. These flags are prompts for review, not automatic error classifications."],
            "tables": [_table(
                ["Column", "IQR outlier count", "IQR outlier percent", "Lower bound", "Upper bound", "Z-score count"],
                [[x["column"], x["outlier_count"], x["outlier_percent"], x["lower_bound"], x["upper_bound"], x.get("zscore_outlier_count")] for x in outliers],
                "Potential outlier review by numeric column",
            )],
        })

    date_results = stats.get("date_analysis", [])
    if date_results:
        granularity = date_results[0].get("granularity", "monthly")
        date_tables = []
        date_paragraphs = [
            f"Values are aggregated by {granularity} periods. Period-over-period changes are descriptive comparisons of observed history, not forecasts.",
            "Calendar periods with no source rows are explicitly included as zero-record, zero-sum gaps and marked in the table. This indicates an absence of rows, not proof of zero real-world activity. Periods with source rows but no valid numeric measure remain null.",
        ]
        for item in date_results:
            date_paragraphs.append(f"{item['measure']} grouped by {item['date_column']} ({item['period_count']} calendar periods; {item.get('gap_period_count', 0)} periods contain no source rows). {item.get('gap_treatment', '')}")
            date_tables.append(_table(
                ["Period", "Valid measure count", "Sum", "Mean", "Change from previous period", "Change percent", "Source row count", "Calendar gap", "Period status", "Comparison status"],
                [[period["period"], period["count"], period["sum"], period["mean"], period.get("change_from_previous"), period.get("change_percent"), period.get("source_row_count"), period.get("is_gap"), period.get("period_status"), period.get("comparison_status")] for period in item.get("periods", [])],
                f"Historical summary · {item['measure']} by {item['date_column']}",
            ))
        sections.append({"id": "historical_analysis", "title": "Historical Descriptive Analysis", "paragraphs": date_paragraphs, "tables": date_tables})

    if result.get("question_answer"):
        qa = result["question_answer"]
        sections.append({
            "id": "question_answer", "title": "Custom Analytical Question",
            "paragraphs": [qa.get("question", ""), qa.get("answer", "")],
            "tables": [_table(["Evidence item", "Value"], [[k, v] for k, v in qa.get("evidence", {}).items()], "Evidence for the selected question")] if qa.get("evidence") else [],
        })

    sections.extend([
        {"id": "findings", "title": "Key Findings", "findings": findings},
        {"id": "recommendations", "title": "Recommendations", "recommendations": result.get("recommendations", [])},
        {"id": "charts", "title": "Charts and Visualisations", "charts": result.get("charts", [])},
        {"id": "methodology", "title": "Methodology and Limitations", "paragraphs": ["All displayed metrics are calculated by the DataForge analytical engine from the selected dataset and configuration.", *result.get("limitations", []), *result.get("warnings", [])]},
    ])

    requested = set(run.get("config", {}).get("report_sections", []))
    if requested:
        mandatory = {"executive_summary", "dataset_overview"}
        sections = [section for section in sections if section["id"] in requested or section["id"] in mandatory]

    return {
        "report_id": run["id"], "run_id": run["id"], "dataset_id": dataset["id"],
        "title": f"Data Analysis Report — {dataset['filename']}",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "sections": sections, "findings": findings, "charts": result.get("charts", []),
        "warnings": result.get("warnings", []), "limitations": result.get("limitations", []),
    }


def _section_tables(section):
    tables = section.get("tables")
    if tables is not None:
        return tables
    return [section["table"]] if section.get("table") else []


def render_report_html(report):
    """Render a self-contained, offline-friendly HTML report."""
    from pathlib import Path

    chart_js_path = Path(__file__).resolve().parent / "web" / "static" / "js" / "charts.js"
    chart_js = chart_js_path.read_text(encoding="utf-8") if chart_js_path.is_file() else ""

    styles = """
    :root {
      --bg:#08111F; --bg-2:#0C1A2E; --bg-3:#101F36;
      --fg:#F4F7FA; --muted:#A9B6C6; --silver:#CBD3DC;
      --accent:#E58A3A; --blue:#3C78D8; --line:rgba(203,211,220,.16);
      --font-display:'Inter Tight',system-ui,sans-serif;
      --font-text:'Inter Tight',system-ui,sans-serif;
      --font-mono:'IBM Plex Mono',ui-monospace,monospace;
    }
    *{box-sizing:border-box}
    html{scroll-behavior:smooth;background:var(--bg)}
    body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.65 var(--font-text)}
    .report-shell{width:min(1240px,calc(100% - 48px));margin:0 auto;padding:48px 0 72px}
    .report-topline{display:flex;align-items:center;justify-content:space-between;gap:18px;margin-bottom:26px;padding-bottom:16px;border-bottom:1px solid var(--line)}
    .brand{font:700 11px var(--font-mono);letter-spacing:1.4px;color:var(--silver)}
    .report-meta{color:var(--muted);font:10px var(--font-mono)}
    h1{max-width:950px;margin:0;color:var(--fg);font:750 clamp(30px,5vw,52px)/1.06 var(--font-display);letter-spacing:-1.7px;overflow-wrap:anywhere}
    h2{margin:0;color:var(--fg);font:720 clamp(21px,3vw,30px)/1.16 var(--font-display);letter-spacing:-.6px}
    h3{margin:0;color:var(--fg);font:680 14px/1.35 var(--font-display)}
    p{color:var(--muted);line-height:1.75}
    .report-intro{margin:14px 0 34px;color:var(--muted);font:11px var(--font-mono)}
    .report-section{margin:18px 0;padding:clamp(18px,3vw,30px);border:1px solid var(--line);border-radius:14px;background:linear-gradient(150deg,rgba(16,31,54,.86),rgba(12,26,46,.72));min-width:0}
    .section-kicker{display:block;margin-bottom:8px;color:var(--accent);font:9px var(--font-mono);letter-spacing:1.1px}
    .section-head{margin-bottom:18px;padding-bottom:14px;border-bottom:1px solid rgba(203,211,220,.10)}
    .section-copy{max-width:920px;margin:9px 0 16px}
    .report-table-block{margin:22px 0 26px;min-width:0}
    .report-table-heading{display:flex;align-items:flex-end;justify-content:space-between;gap:12px;margin-bottom:9px}
    .report-table-heading h3{color:var(--silver);font-size:12px}
    .report-table-heading small{color:var(--muted);font:9px var(--font-mono)}
    .table-scroll{max-width:100%;overflow:auto;border:1px solid var(--line);border-radius:9px;background:rgba(8,17,31,.46);scrollbar-color:rgba(169,182,198,.45) var(--bg-2);scrollbar-width:thin}
    table{width:100%;min-width:max-content;border-collapse:separate;border-spacing:0;color:var(--silver);font-size:11px;white-space:nowrap}
    th{padding:12px 14px;border-bottom:1px solid var(--line);background:var(--bg-3);color:var(--muted);font:700 9px/1.4 var(--font-mono);letter-spacing:.5px;text-align:left;text-transform:uppercase}
    td{padding:11px 14px;border-bottom:1px solid rgba(203,211,220,.08);vertical-align:top}
    tbody tr:last-child td{border-bottom:0}
    tbody tr:hover td{background:rgba(203,211,220,.035)}
    .table-note{margin:8px 2px 0;color:var(--muted);font-size:10px}
    .finding,.recommendation{margin:12px 0;padding:16px 18px;border:1px solid var(--line);border-radius:10px;background:rgba(8,17,31,.36)}
    .finding strong,.recommendation strong{display:block;margin-bottom:6px;color:var(--fg);font-size:13px}
    .finding p,.recommendation p{margin:0;font-size:12px}
    .finding small{display:block;margin-top:9px;color:var(--muted);font:9px var(--font-mono)}
    .evidence{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;margin-top:12px}
    .evidence div{padding:10px;border:1px solid rgba(203,211,220,.10);border-radius:7px;min-width:0}
    .evidence dt{color:var(--muted);font:9px var(--font-mono);text-transform:uppercase}
    .evidence dd{margin:5px 0 0;color:var(--silver);font-size:12px;overflow-wrap:anywhere}
    .chart-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,680px),1fr));gap:16px;margin-top:18px;min-width:0}
    .chart-card{display:flex;flex-direction:column;width:100%;max-width:100%;min-width:0;margin:0;min-height:390px;padding:16px;overflow:hidden;border:1px solid var(--line);border-radius:11px;background:rgba(8,17,31,.40)}
    .chart-card.chart-heatmap{grid-column:1/-1;min-height:480px}
    .chart-card-head{display:grid;gap:6px;min-width:0;margin-bottom:12px}
    .chart-description{margin:0;color:var(--muted);font-size:10px;line-height:1.55}
    .chart-viewport{display:flex;align-items:center;flex:1 1 auto;width:100%;min-width:0;min-height:280px;overflow-x:auto;overflow-y:auto;border-radius:7px;background:rgba(12,26,46,.55);scrollbar-color:rgba(169,182,198,.55) var(--bg-2);scrollbar-width:thin;overscroll-behavior-x:contain;-webkit-overflow-scrolling:touch}
    .chart-viewport:focus-visible{outline:2px solid var(--accent);outline-offset:3px}
    .chart-viewport::-webkit-scrollbar{height:10px}
    .chart-viewport::-webkit-scrollbar-track{background:var(--bg-2);border-radius:8px}
    .chart-viewport::-webkit-scrollbar-thumb{background:rgba(169,182,198,.55);border:2px solid var(--bg-2);border-radius:8px}
    .chart-heatmap .chart-viewport{min-height:360px;align-items:flex-start}
    .chart-svg{display:block;flex:0 0 auto;width:100%;min-width:720px;height:auto;max-width:none;overflow:visible}
    .chart-svg text{font-family:var(--font-text)}
    .chart-svg .axis-label{fill:var(--muted);font-size:13px}
    .chart-svg .tick-label{fill:var(--muted);font-size:12px}
    .chart-heatmap .chart-svg{min-width:720px;max-width:none}
    .chart-grid-note{display:none;margin:0 0 10px;color:var(--muted);font-size:10px}
    .chart-svg .grid-line{stroke:rgba(203,211,220,.11);stroke-width:1}
    .chart-svg .axis-line{stroke:rgba(203,211,220,.30);stroke-width:1}
    .chart-actions{display:flex;justify-content:flex-end;gap:14px;margin-top:10px;padding-top:9px;border-top:1px solid rgba(203,211,220,.09)}
    .chart-actions button{border:0;background:none;color:var(--accent);font:700 9px var(--font-mono);cursor:pointer}
    .chart-footer{display:flex;justify-content:space-between;gap:10px;margin-top:8px;color:var(--muted);font:9px var(--font-mono)}
    .chart-fallback{padding:20px;color:var(--muted)}
    .empty-state{padding:22px;border:1px dashed var(--line);border-radius:9px;color:var(--muted)}
    @media(max-width:760px){
      .report-shell{width:min(100% - 28px,680px);padding:26px 0 46px}
      .report-topline{align-items:flex-start;flex-direction:column;gap:7px}
      .report-section{padding:17px;margin:13px 0}
      .chart-grid{grid-template-columns:minmax(0,1fr)}
      .chart-card,.chart-card.chart-heatmap{grid-column:auto;min-height:350px;padding:12px}
      .chart-viewport{min-height:260px;overflow-x:auto;overflow-y:auto;align-items:flex-start;touch-action:pan-x pan-y}
      .chart-viewport .chart-svg{flex:0 0 720px;min-width:720px;max-width:none;width:720px}
      .chart-heatmap .chart-viewport{min-height:340px}
      .chart-grid-note{display:block}
      .report-table-heading{align-items:flex-start;flex-direction:column}
    }
    @media(prefers-reduced-motion:reduce){html{scroll-behavior:auto}*,*::before,*::after{animation:none!important;transition:none!important}}
    """
    parts = [
        "<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'>",
        "<meta name='color-scheme' content='dark'><meta name='theme-color' content='#08111F'>",
        f"<title>{escape(report['title'])}</title>",
        f"<style>{styles}</style></head><body><main class='report-shell'>",
        "<div class='report-topline'><span class='brand'>DATAFORGE STUDIO</span>",
        f"<span class='report-meta'>RUN {escape(str(report['run_id']))} · {escape(str(report['created_at']))}</span></div>",
        f"<h1>{escape(report['title'])}</h1>",
        "<p class='report-intro'>DATA ANALYSIS REPORT · VERIFIED CALCULATIONS · EVIDENCE-BACKED FINDINGS</p>",
    ]
    for index, section in enumerate(report.get("sections", []), start=1):
        section_id = escape(str(section.get("id", f"section-{index}")), quote=True)
        parts.append(f"<section class='report-section' id='{section_id}'>")
        parts.append(f"<div class='section-head'><span class='section-kicker'>REPORT SECTION {index:02d}</span><h2>{escape(str(section.get('title', 'Analysis')))}</h2></div>")
        for paragraph in section.get("paragraphs", []):
            parts.append(f"<p class='section-copy'>{escape(str(paragraph))}</p>")
        for table_index, table in enumerate(_section_tables(section), start=1):
            caption = table.get("caption") or f"Analysis table {table_index}"
            parts.append("<div class='report-table-block'>")
            parts.append(f"<div class='report-table-heading'><h3>{escape(str(caption))}</h3><small>{len(table.get('rows', [])):,} ROWS</small></div>")
            parts.append("<div class='table-scroll' tabindex='0' role='region' aria-label='" + escape(str(caption), quote=True) + "'><table><thead><tr>")
            parts.extend(f"<th scope='col'>{escape(str(value))}</th>" for value in table.get("columns", []))
            parts.append("</tr></thead><tbody>")
            all_rows = table.get("rows", [])
            for row in all_rows[:100]:
                parts.append("<tr>" + "".join(f"<td>{escape(_format_display_value(value))}</td>" for value in row) + "</tr>")
            parts.append("</tbody></table></div>")
            if len(all_rows) > 100:
                parts.append(f"<p class='table-note'>Showing the first 100 of {len(all_rows):,} rows. The Excel export contains the complete table.</p>")
            parts.append("</div>")
        for finding in section.get("findings", []):
            explanation = finding.get("narrative") or finding.get("description", "")
            parts.append("<article class='finding'>")
            parts.append(f"<strong>{escape(str(finding.get('title', 'Finding')))}</strong><p>{escape(str(explanation))}</p>")
            parts.append(f"<small>Sample size: {_format_display_value(finding.get('sample_size'))} · Source: {escape(str(finding.get('source_analysis', '')))}</small>")
            evidence = finding.get("evidence") or {}
            if isinstance(evidence, dict) and evidence:
                parts.append("<dl class='evidence'>")
                for key, value in evidence.items():
                    parts.append(f"<div><dt>{escape(str(key).replace('_', ' '))}</dt><dd>{escape(_format_display_value(value))}</dd></div>")
                parts.append("</dl>")
            parts.append("</article>")
        for item in section.get("recommendations", []):
            parts.append(f"<article class='recommendation'><strong>{escape(str(item.get('title', 'Recommendation')))}</strong><p>{escape(str(item.get('description', '')))}</p></article>")
        charts = section.get("charts", [])
        if charts:
            chart_help_id = f"chart-scroll-help-{index}"
            parts.append(f"<p class='chart-grid-note' id='{chart_help_id}'>Charts keep a readable plotting width on narrow screens. Swipe horizontally inside a chart, or use the horizontal scrollbar. Keyboard users can tab to a chart, use the left and right arrow keys to scroll, and use Home or End to jump to either edge.</p><div class='chart-grid'>")
            for chart in charts:
                chart_title = str(chart.get("title") or "Analysis chart")
                title = escape(chart_title)
                chart_type = escape(str(chart.get("type", "generic")))
                payload = escape(json.dumps(chart, ensure_ascii=False, separators=(",", ":"), allow_nan=False), quote=True)
                description = {
                    "bar": "Compare calculated values across the selected categories or groups.",
                    "histogram": "Review the distribution and frequency of the selected numeric observations.",
                    "box": "Review the median, spread and potential outliers.",
                    "scatter": "Explore the relationship between two selected numeric measures.",
                    "line": "Compare observed values across historical periods.",
                    "heatmap": "Review the direction and strength of pairwise correlations.",
                    "pie": "Review the relative share of the selected categories.",
                }.get(chart.get("type"), "Visual representation of calculated analysis results.")
                parts.append(f"<figure class='chart-card chart-{chart_type}'>")
                parts.append(f"<figcaption class='chart-card-head'><h3>{title}</h3><p class='chart-description'>{escape(description)}</p></figcaption>")
                chart_label = escape(f"{chart_title} chart; horizontally scrollable plotting area", quote=True)
                parts.append(f"<div class='plotly-chart chart-viewport' data-chart='{payload}' tabindex='0' role='region' aria-label='{chart_label}' aria-describedby='{chart_help_id}' aria-keyshortcuts='ArrowLeft ArrowRight Home End'></div>")
                parts.append(f"<div class='chart-footer'><span>Calculated from selected observations</span><span>{chart_type.upper()}</span></div></figure>")
            parts.append("</div>")
        parts.append("</section>")
    parts.append("</main>")
    if chart_js:
        parts.append("<script>" + chart_js.replace("</script", "<\\/script") + "</script>")
    else:
        parts.append("<script>document.querySelectorAll('[data-chart]').forEach(function(el){el.textContent='Chart renderer is unavailable in this export.';});</script>")
    parts.append("</body></html>")
    return "".join(parts)

