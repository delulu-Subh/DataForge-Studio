
import csv
import io
import numbers
import json
from html import escape
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image as ReportImage
from reportlab.lib import colors
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill


def _excel_safe(value):
    if value is None or isinstance(value, (numbers.Number, bool)):
        return value
    text = json.dumps(value, ensure_ascii=False, default=str) if isinstance(value, (dict, list, tuple)) else str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def _csv_safe(value):
    if value is None or isinstance(value, (numbers.Number, bool)):
        return value
    text = json.dumps(value, ensure_ascii=False, default=str) if isinstance(value, (dict, list, tuple)) else str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def serialize_csv_row(values) -> bytes:
    """Serialize one CSV data row with the same formula-safety policy as exports."""
    output = io.StringIO(newline="")
    csv.writer(output).writerow([_csv_safe(value) for value in values])
    return output.getvalue().encode("utf-8")


def export_excel(result, report, path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.append(["DataForge Studio Analysis Report"])
    ws["A1"].font = Font(bold=True, size=16)
    ws.append(["Run ID", _excel_safe(result["run_id"])])
    ws.append(["Dataset ID", _excel_safe(result["dataset_id"])])
    for key,value in result["summary"].items(): ws.append([_excel_safe(key), _excel_safe(value)])
    quality = result.get("data_quality", {})
    quality_sheet = wb.create_sheet("Data Quality")
    quality_sheet.append(["Indicator", "Value"])
    for label, key in [("Rows", "rows"), ("Columns", "columns"), ("Missing cells", "missing_cells"), ("Missing percent", "missing_percent"), ("Exact duplicate rows", "duplicate_rows"), ("Duplicate percent", "duplicate_percent")]:
        quality_sheet.append([label, _excel_safe(quality.get(key))])
    quality_sheet.append(["Non-finite numeric values", _excel_safe(quality.get("non_finite_cells", 0))])
    for column, count in quality.get("non_finite_by_column", {}).items():
        quality_sheet.append([f"Non-finite: {column}", count])
    for label, key in [("Constant columns", "constant_columns"), ("Empty columns", "empty_columns"), ("High-cardinality columns", "high_cardinality_columns")]:
        quality_sheet.append([label, _excel_safe(quality.get(key, []))])
    quality_sheet.append(["Column", "Missing cells"])
    for column, count in quality.get("missing_by_column", {}).items():
        quality_sheet.append([_excel_safe(column), count])
    correlations = result.get("statistics", {}).get("correlations", {})
    correlation_sheet = wb.create_sheet("Correlations")
    correlation_sheet.append([
        "Column A", "Column B", "Pearson r", "Pearson raw p",
        "Pearson BH-adjusted p", "Spearman rho", "Spearman raw p",
        "Spearman BH-adjusted p", "Sample size", "Inference status",
        "P-value method", "P-value suppression reason",
    ])
    for item in correlations.get("pairs", []):
        correlation_sheet.append([
            _excel_safe(item.get("column_a")), _excel_safe(item.get("column_b")),
            item.get("pearson_r"), item.get("pearson_p"),
            item.get("pearson_p_bh_adjusted"), item.get("spearman_rho"),
            item.get("spearman_p"), item.get("spearman_p_bh_adjusted"),
            item.get("sample_size"), _excel_safe(item.get("inference_status")),
            _excel_safe(item.get("p_value_method")),
            _excel_safe(item.get("p_value_suppression_reason")),
        ])
    adjustment = correlations.get("adjustment", {})
    correlation_sheet.append([])
    correlation_sheet.append(["Adjustment method", _excel_safe(adjustment.get("method"))])
    correlation_sheet.append(["Family definition", _excel_safe(adjustment.get("family_definition"))])
    correlation_sheet.append(["Total tests", adjustment.get("total_tests")])
    correlation_sheet.append(["Pearson tests", adjustment.get("pearson_tests")])
    correlation_sheet.append(["Spearman tests", adjustment.get("spearman_tests")])
    correlation_sheet.append(["Alpha", adjustment.get("alpha")])
    minimum_sample_size = adjustment.get("minimum_sample_size_for_inference", 501)
    if isinstance(minimum_sample_size, dict):
        correlation_sheet.append([
            "Minimum Pearson sample size",
            _excel_safe(minimum_sample_size.get("pearson")),
        ])
        correlation_sheet.append([
            "Minimum Spearman sample size",
            _excel_safe(minimum_sample_size.get("spearman")),
        ])
    else:
        correlation_sheet.append([
            "Minimum sample size for inference",
            _excel_safe(minimum_sample_size),
        ])
    correlation_sheet.append(["Pairs with suppressed p-values", adjustment.get("suppressed_pairs")])
    correlation_sheet.append(["Inference method", _excel_safe(adjustment.get("inference_method"))])

    for sheet_name, data in [("Numeric Stats",result.get("statistics",{}).get("descriptive",{}).get("numeric",{})), ("Categorical Stats",result.get("statistics",{}).get("descriptive",{}).get("categorical",{}))]:
        sheet=wb.create_sheet(sheet_name)
        sheet.append(["Column","Metric","Value"])
        for column,metrics in data.items():
            for metric,value in metrics.items(): sheet.append([_excel_safe(column),_excel_safe(metric),_excel_safe(value)])
    findings=wb.create_sheet("Findings")
    findings.append(["Type","Title","Description","Sample size","Evidence JSON"])
    for f in result.get("findings",[]): findings.append([_excel_safe(f.get("type")),_excel_safe(f.get("title")),_excel_safe(f.get("description")),f.get("sample_size"),_excel_safe(f.get("evidence",{}))])
    groups=wb.create_sheet("Group Analysis")
    rows=result.get("tables",{}).get("group_analysis",[])
    if rows:
        headers=list(dict.fromkeys(k for row in rows for k in row.keys()))
        groups.append([_excel_safe(x) for x in headers])
        for row in rows: groups.append([_excel_safe(row.get(k,"")) for k in headers])
    tests=wb.create_sheet("Statistical Tests")
    test_rows=result.get("statistics",{}).get("statistical_tests",[])
    if test_rows:
        headers=list(dict.fromkeys(k for row in test_rows for k in row.keys()))
        tests.append([_excel_safe(x) for x in headers])
        for row in test_rows: tests.append([_excel_safe(row.get(k,"")) for k in headers])
    outlier_sheet = wb.create_sheet("Outlier Review")
    outlier_sheet.append(["Column", "Method", "Outlier count", "Outlier percent", "Lower bound", "Upper bound", "Z-score count"])
    for item in result.get("statistics", {}).get("outliers", []):
        outlier_sheet.append([_excel_safe(item.get("column")), _excel_safe(item.get("method")), item.get("outlier_count"), item.get("outlier_percent"), item.get("lower_bound"), item.get("upper_bound"), item.get("zscore_outlier_count")])
    historical_sheet = wb.create_sheet("Historical Summary")
    historical_sheet.append(["Date column", "Measure", "Granularity", "Period", "Count", "Sum", "Mean", "Change", "Change percent", "Source row count", "Calendar gap", "Period status", "Comparison status"])
    for item in result.get("statistics", {}).get("date_analysis", []):
        for period in item.get("periods", []):
            historical_sheet.append([_excel_safe(item.get("date_column")), _excel_safe(item.get("measure")), _excel_safe(item.get("granularity")), _excel_safe(period.get("period")), period.get("count"), period.get("sum"), period.get("mean"), period.get("change_from_previous"), period.get("change_percent"), period.get("source_row_count"), period.get("is_gap"), _excel_safe(period.get("period_status")), _excel_safe(period.get("comparison_status"))])
    for sheet in wb.worksheets:
        sheet.freeze_panes="A2"
        for cell in sheet[1]:
            cell.font=Font(bold=True,color="FFFFFF")
            cell.fill=PatternFill("solid",fgColor="233047")
        for col in sheet.columns:
            letter=col[0].column_letter
            width=min(55,max(12,max((len(str(c.value or "")) for c in col),default=12)+2))
            sheet.column_dimensions[letter].width=width
    wb.save(path)
    return str(path)


def _render_chart_png(chart):
    """Render a supported chart specification to a static PNG for PDF reports."""
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    buffer = io.BytesIO()
    figure = Figure(figsize=(8.0, 4.2), constrained_layout=True)
    FigureCanvasAgg(figure)
    axis = figure.add_subplot(111)
    kind = chart.get("type")
    traces = chart.get("data", [])
    rendered = False

    for trace in traces:
        trace_type = trace.get("type", kind)
        if trace_type == "histogram":
            axis.hist(trace.get("x", []), bins=trace.get("nbinsx", 20))
            axis.set_ylabel("Frequency")
            rendered = True
        elif trace_type == "box":
            axis.boxplot(trace.get("y", []), orientation="vertical")
            rendered = True
        elif trace_type == "bar":
            axis.bar(trace.get("x", []), trace.get("y", []))
            axis.tick_params(axis="x", labelrotation=35)
            rendered = True
        elif trace_type == "scatter":
            mode = trace.get("mode", "markers")
            if "lines" in mode:
                axis.plot(trace.get("x", []), trace.get("y", []), marker="o" if "markers" in mode else None)
            else:
                axis.scatter(trace.get("x", []), trace.get("y", []))
            rendered = True
        elif trace_type == "pie":
            axis.pie(trace.get("values", []), labels=trace.get("labels", []), autopct="%1.1f%%")
            rendered = True
        elif trace_type == "heatmap":
            import numpy as np
            z_values = np.asarray(trace.get("z", []), dtype=float)
            image = axis.imshow(z_values, aspect="auto", vmin=trace.get("zmin"), vmax=trace.get("zmax"))
            axis.set_xticks(range(len(trace.get("x", []))), labels=trace.get("x", []), rotation=45, ha="right")
            axis.set_yticks(range(len(trace.get("y", []))), labels=trace.get("y", []))
            figure.colorbar(image, ax=axis)
            rendered = True

    if not rendered:
        return None
    layout = chart.get("layout", {})
    title = layout.get("title", chart.get("title", ""))
    if isinstance(title, dict):
        title = title.get("text", "")
    axis.set_title(str(title or chart.get("title", "")))
    xaxis = layout.get("xaxis", {})
    yaxis = layout.get("yaxis", {})
    if isinstance(xaxis, dict) and xaxis.get("title"):
        axis.set_xlabel(str(xaxis["title"]))
    if isinstance(yaxis, dict) and yaxis.get("title"):
        axis.set_ylabel(str(yaxis["title"]))
    if kind not in {"pie", "heatmap"}:
        axis.grid(True, alpha=0.2)
    figure.savefig(buffer, format="png", dpi=125)
    figure.clear()
    buffer.seek(0)
    return buffer



def _pdf_display_value(value):
    """Render report values cleanly without changing source analytical values."""
    from .reporting import _format_display_value
    return _format_display_value(value)[:160]


def export_pdf(report, path):
    from .reporting import _section_tables
    styles=getSampleStyleSheet()
    story=[Paragraph(escape(report["title"]),styles["Title"]),Spacer(1,12),Paragraph(f"Run ID: {escape(report['run_id'])}",styles["Normal"]),Spacer(1,18)]
    for section in report.get("sections",[]):
        story.append(Paragraph(escape(section["title"]),styles["Heading2"]))
        for text in section.get("paragraphs",[]): story.append(Paragraph(escape(str(text)),styles["BodyText"]))
        for table_index, table in enumerate(_section_tables(section), start=1):
            caption = str(table.get("caption") or f"Analysis table {table_index}")
            story.append(Paragraph(f"<b>{escape(caption)}</b>", styles["Heading3"]))
            columns = [str(x) for x in table.get("columns", [])]
            all_rows = table.get("rows", [])
            rows = [[_pdf_display_value(x) for x in row] for row in all_rows[:250]]
            data = [columns] + rows
            if len(data) <= 1:
                story.append(Paragraph("No rows were returned for this table.", styles["Italic"]))
                continue
            if len(all_rows) > 250:
                story.append(Paragraph(f"PDF layout shows the first 250 of {len(all_rows):,} rows. The Excel export retains the complete table.", styles["Italic"]))
            if len(columns) > 6:
                story.append(Paragraph("PDF layout shows the first six columns. The Excel export retains the complete table.", styles["Italic"]))
                data = [row[:6] for row in data]
            t=Table(data,repeatRows=1,splitByRow=1, hAlign="LEFT")
            t.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#101F36")),("TEXTCOLOR",(0,0),(-1,0),colors.HexColor("#F4F7FA")),("GRID",(0,0),(-1,-1),.3,colors.HexColor("#CBD3DC")),("FONTSIZE",(0,0),(-1,-1),7),("VALIGN",(0,0),(-1,-1),"TOP"),("LEFTPADDING",(0,0),(-1,-1),6),("RIGHTPADDING",(0,0),(-1,-1),6),("TOPPADDING",(0,0),(-1,-1),5),("BOTTOMPADDING",(0,0),(-1,-1),5)]))
            story.extend([Spacer(1,6),t,Spacer(1,14)])
        for finding in section.get("findings",[]):
            explanation = finding.get("narrative") or finding["description"]
            story.append(Paragraph(f"<b>{escape(str(finding['title']))}</b>: {escape(str(explanation))}",styles["BodyText"]))
        for rec in section.get("recommendations",[]):
            story.append(Paragraph(f"<b>{escape(str(rec['title']))}</b>: {escape(str(rec['description']))}",styles["BodyText"]))
        for chart in section.get("charts",[]):
            try:
                chart_image = _render_chart_png(chart)
            except Exception:
                chart_image = None
            if chart_image is not None:
                story.extend([Spacer(1,8),Paragraph(escape(str(chart.get("title", "Chart"))),styles["Heading3"]),ReportImage(chart_image,width=480,height=252),Spacer(1,10)])
            else:
                story.append(Paragraph(f"Chart image unavailable for {escape(str(chart.get('title', 'this chart')))}.",styles["Italic"]))
        story.append(Spacer(1,10))
    SimpleDocTemplate(str(path),pagesize=A4,rightMargin=36,leftMargin=36,topMargin=36,bottomMargin=36).build(story)
    return str(path)


def export_result_csv(result, kind):
    output=io.StringIO(newline="")
    writer=csv.writer(output)
    if kind == "findings-csv":
        writer.writerow(["type","title","description","sample_size","evidence"])
        for row in result.get("findings",[]): writer.writerow([_csv_safe(row.get(k)) for k in ("type","title","description","sample_size","evidence")])
    elif kind == "group-analysis-csv":
        rows=result.get("tables",{}).get("group_analysis",[])
        headers=list(dict.fromkeys(k for row in rows for k in row.keys()))
        writer.writerow(headers)
        for row in rows: writer.writerow([_csv_safe(row.get(k)) for k in headers])
    elif kind == "statistical-tests-csv":
        rows=result.get("statistics",{}).get("statistical_tests",[])
        headers=list(dict.fromkeys(k for row in rows for k in row.keys()))
        writer.writerow(headers)
        for row in rows: writer.writerow([_csv_safe(row.get(k)) for k in headers])
    elif kind == "correlations-csv":
        correlations = result.get("statistics", {}).get("correlations", {})
        adjustment = correlations.get("adjustment", {})
        writer.writerow([
            "column_a", "column_b", "pearson_r", "pearson_p_raw",
            "pearson_p_bh_adjusted", "spearman_rho", "spearman_p_raw",
            "spearman_p_bh_adjusted", "sample_size", "inference_status",
            "p_value_method", "p_value_suppression_reason", "adjustment_method",
            "adjustment_family_definition", "adjustment_family_size", "adjustment_alpha",
            "minimum_sample_size_for_inference", "suppressed_pairs", "inference_method",
        ])
        for row in correlations.get("pairs", []):
            writer.writerow([
                _csv_safe(row.get("column_a")), _csv_safe(row.get("column_b")),
                row.get("pearson_r"), row.get("pearson_p"),
                row.get("pearson_p_bh_adjusted"), row.get("spearman_rho"),
                row.get("spearman_p"), row.get("spearman_p_bh_adjusted"),
                row.get("sample_size"), _csv_safe(row.get("inference_status")),
                _csv_safe(row.get("p_value_method")),
                _csv_safe(row.get("p_value_suppression_reason")),
                _csv_safe(adjustment.get("method")),
                _csv_safe(adjustment.get("family_definition")),
                adjustment.get("total_tests"), adjustment.get("alpha"),
                adjustment.get("minimum_sample_size_for_inference"),
                adjustment.get("suppressed_pairs"),
                _csv_safe(adjustment.get("inference_method")),
            ])
    elif kind == "numeric-summary-csv":
        rows=result.get("statistics",{}).get("descriptive",{}).get("numeric",{})
        headers=["column"]+list(dict.fromkeys(k for v in rows.values() for k in v.keys()))
        writer.writerow(headers)
        for col,metrics in rows.items(): writer.writerow([_csv_safe(col)]+[_csv_safe(metrics.get(k)) for k in headers[1:]])
    elif kind == "categorical-summary-csv":
        writer.writerow(["column", "rank", "value", "count", "percent"])
        for column, summary in result.get("statistics", {}).get("descriptive", {}).get("categorical", {}).items():
            for rank, item in enumerate(summary.get("top_values", []), start=1):
                writer.writerow([_csv_safe(column), rank, _csv_safe(item.get("value")), item.get("count"), item.get("percent")])
    elif kind == "outliers-csv":
        rows=result.get("statistics", {}).get("outliers", [])
        headers=list(dict.fromkeys(k for row in rows for k in row.keys()))
        writer.writerow(headers)
        for row in rows: writer.writerow([_csv_safe(row.get(k)) for k in headers])
    elif kind == "historical-analysis-csv":
        writer.writerow(["date_column", "measure", "granularity", "period", "count", "sum", "mean", "change_from_previous", "change_percent", "source_row_count", "is_gap", "period_status", "comparison_status"])
        for item in result.get("statistics", {}).get("date_analysis", []):
            for period in item.get("periods", []):
                writer.writerow([_csv_safe(item.get("date_column")), _csv_safe(item.get("measure")), _csv_safe(item.get("granularity")), _csv_safe(period.get("period")), period.get("count"), period.get("sum"), period.get("mean"), period.get("change_from_previous"), period.get("change_percent"), period.get("source_row_count"), period.get("is_gap"), _csv_safe(period.get("period_status")), _csv_safe(period.get("comparison_status"))])
    elif kind == "data-quality-csv":
        quality=result.get("data_quality", {})
        writer.writerow(["indicator", "column", "value"])
        for key in ("rows", "columns", "missing_cells", "missing_percent", "non_finite_cells", "duplicate_rows", "duplicate_percent"):
            writer.writerow([_csv_safe(key), "", _csv_safe(quality.get(key))])
        for column, count in quality.get("non_finite_by_column", {}).items():
            writer.writerow(["non_finite_by_column", _csv_safe(column), count])
        for column, count in quality.get("missing_by_column", {}).items():
            writer.writerow(["missing_by_column", _csv_safe(column), count])
        for key in ("constant_columns", "empty_columns", "high_cardinality_columns"):
            for column in quality.get(key, []): writer.writerow([_csv_safe(key), _csv_safe(column), ""])
    else:
        raise ValueError("Unsupported CSV export type.")
    return output.getvalue().encode("utf-8-sig")



def iter_frame_csv(
    frame,
    *,
    flush_bytes=65_536,
    include_bom=True,
    include_header=True,
):
    """Yield UTF-8-SIG CSV chunks without holding a second full export in memory."""
    if isinstance(flush_bytes, bool) or int(flush_bytes) < 1:
        raise ValueError("flush_bytes must be a positive integer.")

    output = io.StringIO(newline="")
    writer = csv.writer(output)
    if include_bom:
        yield b"\xef\xbb\xbf"

    if include_header:
        writer.writerow([_csv_safe(column) for column in frame.columns])
        yield output.getvalue().encode("utf-8")
        output.seek(0)
        output.truncate(0)

    for row in frame.itertuples(index=False, name=None):
        writer.writerow([_csv_safe(value) for value in row])
        if output.tell() >= int(flush_bytes):
            yield output.getvalue().encode("utf-8")
            output.seek(0)
            output.truncate(0)

    remaining = output.getvalue()
    if remaining:
        yield remaining.encode("utf-8")


def export_frame_csv(frame):
    """Compatibility helper for callers/tests that explicitly need CSV bytes."""
    return b"".join(iter_frame_csv(frame))
