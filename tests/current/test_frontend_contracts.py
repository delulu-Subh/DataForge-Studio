from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[2]


def test_required_design_tokens_are_defined_exactly():
    css = (ROOT / "app/web/static/css/app.css").read_text(encoding="utf-8")
    expected = {
        "--bg": "#0e0904",
        "--bg-2": "#151210",
        "--bg-3": "#211a13",
        "--fg": "#f5f4f7",
        "--muted": "rgba(245, 244, 247, .62)",
        "--silver": "#f7e6c4",
        "--accent": "#e7bd64",
        "--blue": "#a56e36",
        "--pill-bg": "#e7bd64",
        "--pill-fg": "#0e0904",
    }
    for token, value in expected.items():
        assert re.search(rf"{re.escape(token)}\s*:\s*{re.escape(value)}\s*;", css)
    assert "--line: rgba(247, 230, 196, 0.14)" in css
    assert "--font-display: 'Geist', 'Inter Tight', system-ui, sans-serif" in css
    assert "--font-text: 'Geist', 'Inter Tight', system-ui, sans-serif" in css
    assert "--font-mono: 'Geist Mono', 'IBM Plex Mono', ui-monospace, monospace" in css
    assert "--font-serif: 'Geist', 'Newsreader', Georgia, serif" in css


def test_ui_uses_only_the_approved_palette_hex_values():
    allowed = {
        "#08111F", "#0C1A2E", "#0e0904", "#100d09", "#101F36", "#151210", "#17120b", "#1b140b", "#211a13", "#3C78D8", "#A9B6C6", "#CBD3DC", "#E58A3A", "#F4F7FA", "#a56e36", "#c8913f", "#e7bd64", "#f4d898", "#f5f4f7", "#f7e6c4"
    }
    for relative in (
        "app/web/static/css/app.css",
        "app/web/static/js/charts.js",
        "app/reporting.py",
        "app/exports.py",
        "app/web/templates/base.html",
    ):
        text = (ROOT / relative).read_text(encoding="utf-8")
        found = set(re.findall(r"#[0-9A-Fa-f]{3,8}\b", text))
        assert found <= allowed, (relative, sorted(found - allowed))


def test_chart_cards_separate_titles_plot_regions_and_mobile_scrolling():
    template = (ROOT / "app/web/templates/reports/detail.html").read_text(encoding="utf-8")
    css = (ROOT / "app/web/static/css/app.css").read_text(encoding="utf-8")
    js = (ROOT / "app/web/static/js/charts.js").read_text(encoding="utf-8")
    assert "chart-card-head" in template
    assert "chart-viewport" in template
    assert "chart-footer" in template
    assert "chart-grid-note" in template
    assert ".chart-viewport" in css and "overflow: auto" in css
    assert ".chart-viewport .chart-svg { min-width: 720px" in css
    assert "function renderBar" in js
    assert "function renderLineOrScatter" in js


def test_standalone_report_chart_scrolling_is_keyboard_accessible():
    report = (ROOT / "app/reporting.py").read_text(encoding="utf-8")
    assert "chart_help_id = f\"chart-scroll-help-{index}\"" in report
    assert "tabindex='0' role='region'" in report
    assert "aria-describedby='{chart_help_id}'" in report
    assert "left and right arrow keys" in report
    assert "aria-keyshortcuts='ArrowLeft ArrowRight Home End'" in report
    assert 'event.key === "ArrowLeft"' in (ROOT / "app/web/static/js/charts.js").read_text(encoding="utf-8")
    assert 'event.key === "ArrowRight"' in (ROOT / "app/web/static/js/charts.js").read_text(encoding="utf-8")
    assert 'event.key === "Home"' in (ROOT / "app/web/static/js/charts.js").read_text(encoding="utf-8")
    assert 'event.key === "End"' in (ROOT / "app/web/static/js/charts.js").read_text(encoding="utf-8")
    assert ".chart-viewport:focus-visible" in report
    assert ".chart-viewport::-webkit-scrollbar" in report
    assert "overscroll-behavior-x:contain" in report


def test_frontend_is_offline_chart_renderer_without_plotly_cdn():
    base = (ROOT / "app/web/templates/base.html").read_text(encoding="utf-8")
    report = (ROOT / "app/reporting.py").read_text(encoding="utf-8")
    charts = (ROOT / "app/web/static/js/charts.js").read_text(encoding="utf-8")
    assert "cdn.plot.ly" not in base
    assert "cdn.plot.ly" not in report
    assert "Plotly.newPlot" not in charts
    assert "createElementNS" in charts
    assert "chart.js" not in base  # chart renderer is loaded only on report pages


def test_required_mobile_and_table_breakpoints_exist():
    css = (ROOT / "app/web/static/css/app.css").read_text(encoding="utf-8")
    for width in ("1180px", "900px", "700px", "390px"):
        assert f"max-width: {width}" in css or f"max-width:{width}" in css
    assert ".table-wrap" in css
    assert "overflow: auto" in css


def test_accessibility_basics_are_present():
    base = (ROOT / "app/web/templates/base.html").read_text(encoding="utf-8")
    report = (ROOT / "app/web/templates/reports/detail.html").read_text(encoding="utf-8")
    assert 'class="skip-link"' in base
    assert '<main id="main-content"' in base
    assert 'aria-label="Primary navigation"' in base
    assert 'aria-live="polite"' in base
    assert 'role="region"' in report


def test_report_charts_reset_figure_margins_and_use_readable_responsive_tracks():
    css = (ROOT / "app/web/static/css/app.css").read_text(encoding="utf-8")
    report = (ROOT / "app/reporting.py").read_text(encoding="utf-8")
    audit = (ROOT / "scripts/visual_audit.py").read_text(encoding="utf-8")

    assert "margin: 0;" in css[css.index(".chart-card {"):css.index(".chart-card.chart-heatmap")]
    assert "repeat(auto-fit, minmax(min(100%, 680px), 1fr))" in css
    assert "@media (max-width: 1180px)" in css
    tablet = css[css.index("@media (max-width: 1180px)"):css.index("@media (max-width: 900px)")]
    assert ".report-layout { grid-template-columns: minmax(0,1fr); }" in tablet
    assert ".chart-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,680px),1fr))" in report
    assert ".chart-card{display:flex;flex-direction:column;width:100%;max-width:100%;min-width:0;margin:0;" in report
    assert ".chart-card,.chart-card.chart-heatmap{grid-column:auto;min-height:350px;padding:12px}" in report
    assert "minimum 280px" in audit
    assert 'min(720, item["viewportWidth"] or 720)' in audit
    assert "svgWidth: svg?.width ?? null" in audit
    assert "standalone_html_report_responsive" in audit
    assert "min-width: 720px; height: auto; max-width: none" in css



def test_historical_line_chart_preserves_null_calendar_gaps():
    charts = (ROOT / "app/web/static/js/charts.js").read_text(encoding="utf-8")
    assert 'raw === null || raw === undefined || raw === "" ? null : Number(raw)' in charts
    assert "if (!Number.isFinite(point.y))" in charts
    assert "segmentOpen = false;" in charts
    assert 'const command = segmentOpen ? "L" : "M";' in charts


def test_explorer_sorting_and_column_order_have_keyboard_alternatives():
    explorer = (ROOT / "app/web/static/js/explorer.js").read_text(encoding="utf-8")
    template = (ROOT / "app/web/templates/explorer/index.html").read_text(encoding="utf-8")
    assert 'header.tabIndex = 0' in explorer
    assert 'event.key === "Enter" || event.key === " "' in explorer
    assert 'aria-label", `Move ${column} column earlier`' in explorer
    assert 'aria-label", `Move ${column} column later`' in explorer
    assert 'moveUp.textContent = "Up"' in explorer and 'moveDown.textContent = "Down"' in explorer
    assert 'aria-label="Column visibility, pinning and order controls"' in template


def test_dynamic_removal_buttons_have_descriptive_accessible_names():
    explorer = (ROOT / "app/web/static/js/explorer.js").read_text(encoding="utf-8")
    analysis = (ROOT / "app/web/static/js/analysis.js").read_text(encoding="utf-8")
    assert "Remove filter ${filter.column} ${filter.operator}" in explorer
    assert "Remove filter ${f.column} ${f.operator}" in analysis
    assert "Remove calculated metric ${m.name}" in analysis


def test_custom_group_by_selection_preserves_every_selected_dimension():
    analysis = (ROOT / "app/web/static/js/analysis.js").read_text(encoding="utf-8")
    template = (ROOT / "app/web/templates/analysis/configure.html").read_text(encoding="utf-8")
    assert "group_by:[...document.getElementById('group-by').selectedOptions].map(o=>o.value)" in analysis
    assert ".slice(0,1)" not in analysis
    assert "Select multiple dimensions to create combined groups." in template


def test_python_package_discovery_excludes_retired_legacy_namespaces():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'include = ["app", "app.analysis*", "app.data*"]' in pyproject
    assert 'include = ["app*"]' not in pyproject


def test_report_exposes_correlation_csv_with_raw_and_adjusted_p_values():
    template = (ROOT / "app/web/templates/reports/detail.html").read_text(encoding="utf-8")
    web = (ROOT / "app/web.py").read_text(encoding="utf-8")
    exports = (ROOT / "app/exports.py").read_text(encoding="utf-8")
    assert "kind='correlations-csv'" in template
    assert '"correlations-csv"' in web
    assert 'elif kind == "correlations-csv"' in exports
    assert "pearson_p_bh_adjusted" in exports
    assert "spearman_p_bh_adjusted" in exports
    audit = (ROOT / "scripts/visual_audit.py").read_text(encoding="utf-8")
    assert '"correlations-csv"' in audit
    assert '"pearson_p_bh_adjusted"' in audit
    assert '"spearman_p_bh_adjusted"' in audit


def test_unified_workspace_shell_matches_the_reference_design_across_routes():
    base = (ROOT / "app/web/templates/base.html").read_text(encoding="utf-8")
    css = (ROOT / "app/web/static/css/app.css").read_text(encoding="utf-8")

    for label in ("Overview", "Datasets", "Explorer", "Analysis", "Reports", "History", "Settings"):
        assert label in base
    assert 'class="brand-mark" aria-hidden="true">D</span>' in base
    assert 'class="sidebar-context"' in base
    assert 'class="topbar-actions"' in base
    assert "--surface: #151210" in css
    assert "--surface-raised: #211a13" in css
    assert ".sidebar {\n  width: 240px" in css
    assert ".overview-metrics" in css
    assert ".overview-workflow" in css
    assert ".overview-record" in css


def test_workspace_overview_uses_live_data_and_static_reference_layout():
    home = (ROOT / "app/web/templates/home.html").read_text(encoding="utf-8")
    workspace = (ROOT / "app/web/templates/workspace.html").read_text(encoding="utf-8")
    partial = (ROOT / "app/web/templates/partials/_workspace_overview.html").read_text(encoding="utf-8")
    web = (ROOT / "app/web.py").read_text(encoding="utf-8")

    assert "{% include 'partials/_workspace_overview.html' %}" in home
    assert "{% include 'partials/_workspace_overview.html' %}" in workspace
    assert "{{ dataset_count|number_format }}" in partial
    assert "{{ report_count|number_format }}" in partial
    assert "d.filename" in partial and "d.row_count|number_format" in partial
    assert "r.title" in partial and "r.filename" in partial
    assert "run.analysis_mode" in partial and "runs[0].created_at" in partial
    assert "quality_score" in partial and "missing_cells" in partial and "duplicate_rows" in partial
    assert 'def workspace_page()' in web and '"/workspace"' in web
    assert 'url_for(\'pages.workspace_page\')' in home
    assert "No datasets yet" in partial and "No reports generated" in partial


def test_cinematic_homepage_contains_seven_reversible_story_scenes_and_real_links():
    home = (ROOT / "app/web/templates/home.html").read_text(encoding="utf-8")
    expected = ("hero", "data", "brush", "beam", "hourglass", "iris", "dashboard")
    for scene in expected:
        assert f'data-story-panel="{scene}"' in home
    for label in ("OVERVIEW", "PLATFORM", "CAPABILITIES", "WORKSPACE", "REPORTS"):
        assert label in home
    for route in ("pages.workspace_page", "pages.datasets_page", "pages.reports_page", "pages.history_page", "pages.settings_page"):
        assert route in home
    assert "{{ explorer_href }}" in home and "{{ analysis_href }}" in home
    for capability in ("DATA QUALITY", "MISSING VALUES", "STATISTICAL TESTING", "OUTLIER REVIEW", "HISTORICAL"):
        assert capability in home
    assert "forecast" in home.lower()
    assert "Parquet" in home
    assert "<script nonce=" not in home and "<style" not in home
    assert "fibre-story.js" in home


def test_fibre_engine_uses_webgl2_smoothing_visibility_and_reduced_motion():
    script = (ROOT / "app/web/static/js/fibre-story.js").read_text(encoding="utf-8")
    assert 'getContext("webgl2"' in script
    assert "blendFunc(gl.ONE,gl.ONE)" in script
    assert "devicePixelRatio||1,mobile?1.15:1.6" in script
    assert "Math.exp(-dt/125)" in script
    assert "IntersectionObserver" in script
    assert "visibilitychange" in script
    assert "prefers-reduced-motion: reduce" in script
    assert "fibre-webgl-fallback" in script
    for method in ("fan(", "wall(", "brush(", "beam(", "hourglass(", "tube(", "iris("):
        assert method in script
    assert "cancelAnimationFrame" in script


def test_operational_navigation_exposes_analysis_as_a_real_dataset_route():
    base = (ROOT / "app/web/templates/base.html").read_text(encoding="utf-8")
    assert "pages.analysis_page" in base
    assert "<span>Analysis</span>" in base
    assert 'aria-label="Workspace"' in base
    assert 'aria-current="page"' in base


def test_all_operational_templates_inherit_the_same_visual_shell():
    template_root = ROOT / "app/web/templates"
    page_templates = (
        "datasets/list.html", "datasets/detail.html", "explorer/index.html",
        "analysis/configure.html", "reports/list.html", "reports/detail.html",
        "history/list.html", "settings/index.html",
    )
    for relative in page_templates:
        template = (template_root / relative).read_text(encoding="utf-8")
        assert "{% extends 'base.html' %}" in template, relative



def test_analysis_configuration_exposes_cancel_and_retry_job_controls():
    template = (ROOT / "app/web/templates/analysis/configure.html").read_text(encoding="utf-8")
    script = (ROOT / "app/web/static/js/analysis.js").read_text(encoding="utf-8")

    assert 'id="cancel-analysis"' in template
    assert 'id="retry-analysis"' in template
    assert 'id="analysis-status"' in template
    assert "/api/v1/jobs/${activeJobId}/cancel" in script
    assert "/api/v1/jobs/${activeJobId}/retry" in script
    assert "job.cancel_requested" in script
    assert "timed_out" in script
