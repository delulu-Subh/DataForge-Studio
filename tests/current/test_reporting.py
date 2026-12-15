from app.reporting import build_report, render_report_html
from app.exports import export_result_csv


def test_report_sections_respect_user_selection(sales_frame, sales_profile, auto_config):
    from app.analysis.engine import run_analysis
    from datetime import datetime, timezone
    config={**auto_config,"report_sections":["findings"]}
    result=run_analysis(sales_frame,sales_profile,config,"d","r")
    dataset={"id":"d","filename":"sales.csv","profile":sales_profile}
    run={"id":"r","config":config}
    report=build_report(dataset,run,result)
    ids={section["id"] for section in report["sections"]}
    assert "findings" in ids
    assert "executive_summary" in ids
    assert "dataset_overview" in ids
    assert "charts" not in ids


def test_html_report_escapes_untrusted_content():
    report={"title":"test <script>","run_id":"r1","created_at":"now","sections":[{"id":"x","title":"unsafe <tag>","paragraphs":["value <img src=x>"]}]}
    html=render_report_html(report)
    assert "<h1>test &lt;script&gt;</h1>" in html
    assert "<h2>unsafe &lt;tag&gt;</h2>" in html
    assert "value &lt;img src=x&gt;" in html
    assert "data-chart='" not in html


def test_findings_csv_includes_header_and_content():
    result={"findings":[{"type":"quality","title":"Missing values","description":"Review <values>","sample_size":10,"evidence":{"missing":2}}]}
    csv_bytes=export_result_csv(result,"findings-csv")
    text=csv_bytes.decode("utf-8-sig")
    assert "Missing values" in text
    assert "sample_size" in text


def test_csv_export_neutralises_spreadsheet_formulas():
    result={"findings":[{"type":"quality","title":"=HYPERLINK(\"x\")","description":"test","sample_size":1,"evidence":{}}]}
    text=export_result_csv(result,"findings-csv").decode("utf-8-sig")
    assert "'=HYPERLINK" in text



def test_csv_export_preserves_negative_numeric_values():
    result={"findings":[{"type":"metric","title":"Net loss","description":"Negative result","sample_size":3,"evidence":{"value":-12.5}}]}
    text=export_result_csv(result,"findings-csv").decode("utf-8-sig")
    assert "-12.5" in text
    assert "'-12.5" not in text


def test_excel_export_keeps_numeric_cells(tmp_path):
    from app.exports import export_excel
    from openpyxl import load_workbook
    result={"run_id":"r1","dataset_id":"d1","summary":{"analysed_rows":10},"statistics":{"descriptive":{"numeric":{"Profit":{"mean":-12.5}}}},"findings":[],"tables":{"group_analysis":[]}}
    report={"title":"Test","run_id":"r1","sections":[]}
    path=tmp_path/"report.xlsx"
    export_excel(result,report,path)
    workbook=load_workbook(path,data_only=True)
    assert workbook["Summary"]["B4"].value == 10
    assert workbook["Numeric Stats"]["C2"].value == -12.5
    assert isinstance(workbook["Numeric Stats"]["C2"].value,(int,float))


def test_html_report_renders_interactive_chart_payload():
    report={"title":"Sales","run_id":"a1","created_at":"now","sections":[{"id":"charts","title":"Charts","charts":[{"title":"Revenue","type":"bar","data":[{"type":"bar","x":["A","B"],"y":[10,20]}],"layout":{"yaxis":{"title":"Revenue"}}}]}]}
    html=render_report_html(report)
    assert "data-chart=" in html
    assert "renderBar" in html
    assert "cdn.plot.ly" not in html
    assert "Revenue" in html


def test_pdf_chart_renderer_produces_png_bytes():
    from app.exports import _render_chart_png
    import struct
    chart={"title":"Revenue by category","type":"bar","data":[{"type":"bar","x":["A","B"],"y":[10,20]}],"layout":{"xaxis":{"title":"Category"},"yaxis":{"title":"Revenue"}}}
    rendered=_render_chart_png(chart)
    assert rendered is not None
    assert rendered.read(8) == b"\x89PNG\r\n\x1a\n"


def test_report_includes_categorical_frequencies_and_historical_periods(sales_frame, sales_profile, auto_config):
    from app.analysis.engine import run_analysis
    from app.reporting import build_report
    import pandas as pd
    frame=sales_frame.copy()
    frame["OrderDate"]=pd.date_range("2025-01-01",periods=len(frame),freq="D")
    profile=__import__("app.data.profiling",fromlist=["build_profile"]).build_profile(frame)
    config={**auto_config,"selected_columns":{**auto_config["selected_columns"],"datetime":["OrderDate"]},"report_sections":[]}
    result=run_analysis(frame,profile,config,"dataset","a"*32)
    report=build_report({"id":"dataset","filename":"sales.csv","profile":profile},{"id":"a"*32,"config":config},result)
    descriptive=next(s for s in report["sections"] if s["id"]=="descriptive_analysis")
    assert len(descriptive["tables"]) >= 1
    assert any(s["id"]=="historical_analysis" for s in report["sections"])
    historical=next(s for s in report["sections"] if s["id"]=="historical_analysis")
    assert historical["tables"] and historical["tables"][0]["rows"]


def test_pdf_report_embeds_chart_images(tmp_path):
    from app.exports import export_pdf
    report={"title":"Chart report","run_id":"r1","sections":[{"id":"charts","title":"Charts","charts":[{"title":"Revenue","type":"bar","data":[{"type":"bar","x":["A","B"],"y":[10,20]}],"layout":{"xaxis":{"title":"Category"},"yaxis":{"title":"Revenue"}}}]}]}
    path=tmp_path/"chart-report.pdf"
    export_pdf(report,path)
    assert path.is_file() and path.stat().st_size > 5000


def test_finding_evidence_is_validated_before_narrative():
    import pytest
    from app.intelligence import NarrativeService, EvidenceValidationError
    with pytest.raises(EvidenceValidationError, match="evidence object"):
        NarrativeService().explain_findings([{"finding_id":"f1","title":"T","description":"D","evidence":[],"sample_size":1,"source_analysis":"test"}])


def test_deterministic_narrative_uses_the_calculated_description():
    from app.intelligence import NarrativeService
    finding={"finding_id":"f1","title":"T","description":"Calculated result","evidence":{"value":2},"sample_size":3,"source_analysis":"test"}
    explained=NarrativeService().explain_findings([finding])
    assert explained[0]["narrative"] == "Calculated result"


def test_extended_csv_exports_include_categorical_quality_outliers_and_history():
    result = {
        "data_quality": {
            "rows": 10, "columns": 3, "missing_cells": 1,
            "missing_percent": 3.33, "duplicate_rows": 0,
            "duplicate_percent": 0, "missing_by_column": {"Amount": 1},
            "constant_columns": [], "empty_columns": [],
            "high_cardinality_columns": ["OrderID"],
        },
        "statistics": {
            "descriptive": {"categorical": {"Region": {"top_values": [
                {"value": "East", "count": 6, "percent": 60.0}
            ]}}},
            "outliers": [{"column": "Amount", "outlier_count": 2, "outlier_percent": 20.0}],
            "date_analysis": [{"date_column": "OrderDate", "measure": "Amount", "granularity": "month", "periods": [
                {"period": "2025-01", "count": 3, "sum": 120, "mean": 40, "change_from_previous": None, "change_percent": None}
            ]}],
        },
    }
    expected = {
        "categorical-summary-csv": ["Region", "East"],
        "outliers-csv": ["Amount", "outlier_count"],
        "historical-analysis-csv": ["OrderDate", "2025-01"],
        "data-quality-csv": ["missing_by_column", "Amount"],
    }
    for kind, fragments in expected.items():
        exported = export_result_csv(result, kind).decode("utf-8-sig")
        for fragment in fragments:
            assert fragment in exported


def test_excel_export_contains_quality_outlier_and_history_sheets(tmp_path):
    from app.exports import export_excel
    from openpyxl import load_workbook

    result = {
        "run_id": "r1", "dataset_id": "d1", "summary": {}, "findings": [],
        "data_quality": {"rows": 2, "columns": 2, "missing_cells": 0, "missing_by_column": {}},
        "statistics": {
            "descriptive": {"numeric": {}, "categorical": {}},
            "outliers": [{"column": "Amount", "outlier_count": 1, "outlier_percent": 50.0}],
            "date_analysis": [{"date_column": "OrderDate", "measure": "Amount", "granularity": "month", "periods": [
                {"period": "2025-01", "count": 2, "sum": 12, "mean": 6}
            ]}],
        },
        "tables": {"group_analysis": []},
    }
    path = tmp_path / "report.xlsx"
    export_excel(result, {"title": "Test", "run_id": "r1", "sections": []}, path)
    workbook = load_workbook(path, data_only=True)
    assert {"Data Quality", "Outlier Review", "Historical Summary"}.issubset(workbook.sheetnames)
    assert workbook["Outlier Review"]["A2"].value == "Amount"
    assert workbook["Historical Summary"]["D2"].value == "2025-01"


def test_self_contained_html_report_has_readable_table_captions_and_no_external_chart_cdn():
    report = {
        "title": "Sales <report>",
        "run_id": "r1",
        "created_at": "2026-12-13T00:00:00Z",
        "sections": [{
            "id": "summary",
            "title": "Summary",
            "tables": [{
                "caption": "Revenue by category",
                "columns": ["Category", "Revenue"],
                "rows": [["North", 307.8326333333333], ["South", 39205.020000000004]],
            }],
        }],
    }
    html = render_report_html(report)
    assert "Revenue by category" in html
    assert "307.833" in html
    assert "39,205.02" in html
    assert "cdn.plot.ly" not in html
    assert "table-scroll" in html
    assert "report-section" in html


def test_html_report_chart_has_separate_title_description_and_plot_region():
    report = {
        "title": "Sales",
        "run_id": "r1",
        "created_at": "now",
        "sections": [{
            "id": "charts",
            "title": "Charts",
            "charts": [{
                "title": "Revenue by category",
                "type": "bar",
                "data": [{"type": "bar", "x": ["Category A", "Category B"], "y": [10, 20]}],
                "layout": {"xaxis": {"title": "Category"}, "yaxis": {"title": "Revenue"}},
            }],
        }],
    }
    html = render_report_html(report)
    assert "<figcaption class='chart-card-head'>" in html
    assert "chart-viewport" in html
    assert "chart-footer" in html
    assert "data-chart=" in html
    assert "tabindex='0' role='region'" in html
    assert "id='chart-scroll-help-1'" in html
    assert "aria-describedby='chart-scroll-help-1'" in html
    assert "left and right arrow keys" in html
    assert "aria-keyshortcuts='ArrowLeft ArrowRight Home End'" in html
    assert "chart-viewport:focus-visible" in html
    assert "chart-viewport::-webkit-scrollbar" in html


def test_group_report_retains_all_engine_rows_and_discloses_html_preview_cap(sales_profile, auto_config):
    import pandas as pd
    from app.analysis.engine import run_analysis
    from app.data.profiling import build_profile
    frame = pd.DataFrame({
        "Region": [f"R{i}" for i in range(200)],
        "Amount": range(1, 201),
        "Profit": range(2, 202),
        "Quantity": range(3, 203),
    })
    profile = build_profile(frame)
    config = {
        **auto_config,
        "selected_columns": {"numeric": ["Amount", "Profit", "Quantity"], "categorical": ["Region"], "datetime": [], "identifier": [], "text": [], "ignored": []},
        "group_by": ["Region"],
    }
    result = run_analysis(frame, profile, config, "d", "r")
    dataset = {"id": "d", "filename": "groups.csv", "profile": profile}
    report = build_report(dataset, {"id": "r", "config": config}, result)
    section = next(item for item in report["sections"] if item["id"] == "group_comparisons")
    assert len(section["tables"][0]["rows"]) == 600
    html = render_report_html(report)
    assert "Showing the first 100 of 600 rows" in html


def test_historical_calendar_gap_status_survives_report_html_csv_and_excel(tmp_path):
    import pandas as pd
    from openpyxl import load_workbook
    from app.analysis.engine import run_analysis
    from app.data.profiling import build_profile
    from app.reporting import build_report, render_report_html
    from app.exports import export_excel, export_result_csv

    frame = pd.DataFrame({"OrderDate": ["2026-01-10", "2026-03-10", "2026-04-10"], "Amount": [10.0, 30.0, 40.0]})
    profile = build_profile(frame)
    config = {
        "analysis_mode": "custom",
        "selected_columns": {"numeric": ["Amount"], "categorical": [], "datetime": ["OrderDate"], "identifier": [], "text": [], "ignored": []},
        "analysis_modules": {key: key == "date_analysis" for key in ["data_quality", "descriptive", "distributions", "correlations", "group_analysis", "outliers", "statistical_tests", "date_analysis"]},
        "metrics": ["count", "sum", "mean"], "group_by": [], "filters": [], "charts": ["line"],
        "report_sections": [], "custom_metrics": [], "question": "", "date_granularity": "monthly",
    }
    result = run_analysis(frame, profile, config, "d", "r")
    dataset = {"id": "d", "filename": "calendar-gaps.csv", "profile": profile}
    report = build_report(dataset, {"id": "r", "config": config}, result)
    section = next(item for item in report["sections"] if item["id"] == "historical_analysis")
    assert "not proof of zero real-world activity" in " ".join(section["paragraphs"])
    assert "Calendar gap" in section["tables"][0]["columns"]
    gap_row = next(row for row in section["tables"][0]["rows"] if row[0] == "2026-02")
    assert gap_row[7] is True
    assert gap_row[9] == "current_period_has_no_source_rows"

    html = render_report_html(report)
    assert "Calendar gap" in html
    assert "2026-02" in html
    historical_csv = export_result_csv(result, "historical-analysis-csv").decode("utf-8-sig")
    assert "is_gap" in historical_csv
    assert "no_source_rows_zero_filled" in historical_csv
    assert "2026-02" in historical_csv

    workbook_path = tmp_path / "historical-gaps.xlsx"
    export_excel(result, report, workbook_path)
    workbook = load_workbook(workbook_path, data_only=True)
    sheet = workbook["Historical Summary"]
    gap_excel_row = next(row for row in range(2, sheet.max_row + 1) if sheet.cell(row, 4).value == "2026-02")
    assert sheet.cell(gap_excel_row, 11).value is True
    assert sheet.cell(gap_excel_row, 12).value == "no_source_rows_zero_filled"
    assert sheet.cell(gap_excel_row, 13).value == "current_period_has_no_source_rows"


def test_statistical_report_surfaces_reliability_and_assumption_caveats(sales_frame, sales_profile, auto_config):
    from app.analysis.engine import run_analysis
    from app.reporting import build_report
    import pandas as pd
    frame = sales_frame.copy()
    frame["SparseGroup"] = ["A"] * 9 + ["B"]
    frame["SparseSegment"] = ["X"] * 10
    profile = __import__("app.data.profiling", fromlist=["build_profile"]).build_profile(frame)
    config = {
        **auto_config,
        "selected_columns": {**auto_config["selected_columns"], "categorical": ["Category", "PaymentMode", "SparseGroup", "SparseSegment"]},
    }
    result = run_analysis(frame, profile, config, "d", "r")
    report = build_report({"id": "d", "filename": "sales.csv", "profile": profile}, {"id": "r", "config": config}, result)
    section = next(item for item in report["sections"] if item["id"] == "statistical_tests")
    assert "sampling design" in " ".join(section["paragraphs"]).lower()
    assert "Reliability status" in section["tables"][0]["columns"]
    assert "Assumption review" in section["tables"][0]["columns"]


def test_correlation_report_explains_combined_bh_family_and_shows_adjusted_values():
    result = {
        "run_id": "r1",
        "dataset_id": "d1",
        "summary": {"analysed_rows": 12, "source_rows": 12, "analysed_columns": 3},
        "statistics": {
            "correlations": {
                "pairs": [{
                    "column_a": "Revenue", "column_b": "Cost",
                    "pearson_r": 0.9, "pearson_p": 0.001,
                    "pearson_p_bh_adjusted": 0.004,
                    "spearman_rho": 0.8, "spearman_p": 0.003,
                    "spearman_p_bh_adjusted": 0.006,
                    "sample_size": 501,
                    "inference_status": "asymptotic_p_values_available",
                    "p_value_method": "SciPy asymptotic Pearson and Spearman tests",
                }],
                "adjustment": {
                    "method": "Benjamini-Hochberg",
                    "family_definition": "Pearson and Spearman p-values in one family.",
                    "alpha": 0.05, "total_tests": 2,
                    "minimum_sample_size_for_inference": 501,
                    "pearson_tests": 1, "spearman_tests": 1,
                },
            },
        },
        "findings": [], "charts": [], "tables": {"group_analysis": []},
    }
    dataset = {"id": "d1", "filename": "sample.csv", "profile": {
        "row_count": 12, "column_count": 3, "memory_bytes": 100,
        "columns": [],
    }}
    report = build_report(dataset, {"id": "r1", "config": {}}, result)
    section = next(item for item in report["sections"] if item["id"] == "relationships")

    assert "Benjamini-Hochberg" in " ".join(section["paragraphs"])
    assert "2 tests" in " ".join(section["paragraphs"])
    assert "Pearson BH-adjusted p" in section["tables"][0]["columns"]
    assert "Spearman BH-adjusted p" in section["tables"][0]["columns"]
    assert "Inference status" in section["tables"][0]["columns"]
    assert "P-value suppression reason" in section["tables"][0]["columns"]
    assert "fewer than" in " ".join(section["paragraphs"])
    row = section["tables"][0]["rows"][0]
    assert row[4] == 0.004
    assert row[7] == 0.006
    rendered = render_report_html(report)
    assert "Pearson BH-adjusted p" in rendered
    assert "Spearman BH-adjusted p" in rendered
    assert "2 tests" in rendered


def test_correlation_csv_contains_raw_and_bh_adjusted_p_values():
    result = {"statistics": {"correlations": {
        "pairs": [{
            "column_a": "A", "column_b": "B", "pearson_r": 0.5,
            "pearson_p": 0.01, "pearson_p_bh_adjusted": 0.02,
            "spearman_rho": 0.4, "spearman_p": 0.03,
            "spearman_p_bh_adjusted": 0.04, "sample_size": 501,
            "inference_status": "asymptotic_p_values_available",
            "p_value_method": "SciPy asymptotic Pearson and Spearman tests",
        }],
        "adjustment": {"method": "Benjamini-Hochberg", "total_tests": 2, "alpha": 0.05},
    }}}
    text = export_result_csv(result, "correlations-csv").decode("utf-8-sig")
    assert "pearson_p_raw" in text
    assert "pearson_p_bh_adjusted" in text
    assert "spearman_p_raw" in text
    assert "spearman_p_bh_adjusted" in text
    assert "0.02" in text and "0.04" in text


def test_excel_export_includes_correlation_adjustment_sheet(tmp_path):
    from app.exports import export_excel
    from openpyxl import load_workbook
    result = {
        "run_id": "r1", "dataset_id": "d1", "summary": {"analysed_rows": 5},
        "statistics": {"correlations": {
            "pairs": [{
                "column_a": "A", "column_b": "B", "pearson_r": 0.7,
                "pearson_p": 0.01, "pearson_p_bh_adjusted": 0.03,
                "spearman_rho": 0.6, "spearman_p": 0.02,
                "spearman_p_bh_adjusted": 0.04, "sample_size": 501,
                "inference_status": "asymptotic_p_values_available",
                "p_value_method": "SciPy asymptotic Pearson and Spearman tests",
            }],
            "adjustment": {
                "method": "Benjamini-Hochberg", "family_definition": "All correlation tests",
                "total_tests": 2, "pearson_tests": 1, "spearman_tests": 1, "alpha": 0.05,
                "minimum_sample_size_for_inference": 501,
                "inference_method": "SciPy asymptotic tests", "suppressed_pairs": 0,
            },
        }},
        "findings": [], "tables": {"group_analysis": []},
    }
    path = tmp_path / "correlations.xlsx"
    export_excel(result, {"title": "Test", "run_id": "r1", "sections": []}, path)
    workbook = load_workbook(path, data_only=True)
    assert "Correlations" in workbook.sheetnames
    sheet = workbook["Correlations"]
    assert sheet["E2"].value == 0.03
    assert sheet["H2"].value == 0.04
    assert sheet["B5"].value == "All correlation tests"



def test_correlation_csv_explains_suppressed_small_sample_inference():
    result = {"statistics": {"correlations": {
        "pairs": [{
            "column_a": "x", "column_b": "y", "pearson_r": 1.0,
            "pearson_p": None, "pearson_p_bh_adjusted": None,
            "spearman_rho": 1.0, "spearman_p": None,
            "spearman_p_bh_adjusted": None, "sample_size": 3,
            "inference_status": "descriptive_only_p_values_suppressed",
            "p_value_method": None,
            "p_value_suppression_reason": "P-values suppressed below n=501.",
        }],
        "adjustment": {
            "method": "Benjamini-Hochberg", "total_tests": 0, "alpha": 0.05,
            "minimum_sample_size_for_inference": 501, "suppressed_pairs": 1,
            "inference_method": "Large-sample only",
        },
    }}}
    text = export_result_csv(result, "correlations-csv").decode("utf-8-sig")
    assert "inference_status" in text
    assert "p_value_suppression_reason" in text
    assert "minimum_sample_size_for_inference" in text
    assert "descriptive_only_p_values_suppressed" in text
    assert "0.333" not in text
