"""Run a real-browser UI and component audit against a temporary DataForge instance.

Install the optional UI test extra and Chromium first:
    python -m pip install -e ".[ui-test]"
    python -m playwright install chromium
Then:
    python scripts/visual_audit.py

The script starts an isolated in-process Flask server, uploads the sample CSV through
the UI, runs a custom analysis, checks routes/components/chart geometry/page overflow,
and writes screenshots plus ui-audit-results.json under artifacts/ui-audit/.
"""
from __future__ import annotations

import json
import tempfile
import threading
from datetime import datetime
from pathlib import Path

from werkzeug.serving import make_server

try:
    from playwright.sync_api import sync_playwright
except ImportError as exc:
    raise SystemExit(
        'Playwright is not installed. Run: python -m pip install -e ".[ui-test]" '
        "and python -m playwright install chromium"
    ) from exc

from app import create_app


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "examples" / "sales_demo.csv"
VIEWPORTS = [
    (375, 812),
    (768, 1024),
    (1024, 900),
    (1280, 900),
    (1440, 1000),
]


def main() -> int:
    if not SAMPLE.is_file():
        raise SystemExit(f"Sample dataset not found: {SAMPLE}")

    with tempfile.TemporaryDirectory(prefix="dataforge-ui-audit-") as tmp:
        storage = Path(tmp)
        config = {
            "TESTING": False,
            "SECRET_KEY": "dataforge-ui-audit-only-secret",
            "DATABASE_PATH": str(storage / "database" / "dataforge.sqlite3"),
            "UPLOAD_FOLDER": str(storage / "uploads"),
            "DATASET_FOLDER": str(storage / "datasets"),
            "PROFILE_FOLDER": str(storage / "profiles"),
            "RUN_FOLDER": str(storage / "analysis_runs"),
            "REPORT_FOLDER": str(storage / "reports"),
            "EXPORT_FOLDER": str(storage / "exports"),
            "CHART_FOLDER": str(storage / "charts"),
            "TEMP_FOLDER": str(storage / "temporary"),
            "LOG_FOLDER": str(storage / "logs"),
            "JOB_WORKERS": 1,
        }
        app = create_app(config)
        server = make_server("127.0.0.1", 0, app, threaded=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base_url = f"http://127.0.0.1:{server.server_port}"

        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        output_dir = ROOT / "artifacts" / "ui-audit" / timestamp
        output_dir.mkdir(parents=True, exist_ok=True)

        results: dict = {
            "base_url": base_url,
            "viewports": [],
            "component_checks": {},
            "console_errors": [],
            "page_errors": [],
            "layout_issues": [],
        }

        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                context = browser.new_context(viewport={"width": 1440, "height": 1000})
                page = context.new_page()
                page.on(
                    "console",
                    lambda message: results["console_errors"].append(message.text)
                    if message.type == "error" else None,
                )
                page.on("pageerror", lambda error: results["page_errors"].append(str(error)))

                # Exercise the upload form itself, including its required-file validation.
                response = page.goto(f"{base_url}/datasets", wait_until="networkidle")
                assert response and response.status == 200
                empty_valid = page.locator("#upload-form").evaluate("(form) => form.checkValidity()")
                results["component_checks"]["upload_empty_validation"] = not empty_valid
                page.locator("#dataset-file").set_input_files(str(SAMPLE))
                page.locator("#upload-button").click()
                page.wait_for_url("**/datasets/*", timeout=30000)
                dataset_url = page.url
                dataset_id = dataset_url.rstrip("/").split("/")[-1]
                results["component_checks"]["upload_form"] = True

                # Exercise explorer search, filtering and column controls.
                page.goto(f"{base_url}/datasets/{dataset_id}/explorer", wait_until="networkidle")
                page.wait_for_selector("#data-table tbody tr")
                page.locator("#table-search").fill("UPI")
                page.wait_for_timeout(500)
                search_text = page.locator("#data-table tbody").inner_text()
                results["component_checks"]["explorer_search"] = "UPI" in search_text or "No matching records" in search_text
                page.locator("#filter-column").select_option(label="Category")
                page.locator("#filter-operator").select_option("eq")
                page.locator("#filter-value").fill("A")
                page.locator("#add-filter").click()
                page.wait_for_timeout(250)
                results["component_checks"]["explorer_filter_chip"] = page.locator("#active-filters .chip").count() == 1
                page.locator(".column-manager summary").click()
                results["component_checks"]["column_manager"] = page.locator("#column-toggles").is_visible()
                page.locator("#export-view").wait_for(state="visible")

                # Exercise custom analysis, calculated metric, question and report navigation.
                page.goto(f"{base_url}/datasets/{dataset_id}/analysis", wait_until="networkidle")
                page.locator('input[name="analysis_mode"][value="custom"]').check()
                page.locator("#custom-name").fill("ProfitMargin")
                page.locator("#custom-formula").fill("Profit / Amount * 100")
                page.locator("#add-custom-metric").click()
                results["component_checks"]["custom_metric_chip"] = page.locator("#custom-metric-list .chip").count() == 1
                page.locator("#analysis-question").fill("Which category contributes the highest total profit?")
                page.locator("#run-analysis").click()
                page.wait_for_url("**/reports/*", timeout=90000)
                report_url = page.url
                run_id = report_url.rstrip("/").split("/")[-1]
                page.wait_for_selector(".chart-card .chart-svg", timeout=30000)
                results["component_checks"]["custom_analysis_and_report"] = True
                results["dataset_id"] = dataset_id
                results["run_id"] = run_id

                # Exercise chart export and all report download endpoints.
                with page.expect_download(timeout=15000) as download_info:
                    page.locator(".chart-actions button").filter(has_text="Export SVG").first.click()
                download = download_info.value
                download.save_as(str(output_dir / "first-chart.svg"))
                results["component_checks"]["chart_svg_export"] = (output_dir / "first-chart.svg").is_file()
                exported_html = None
                for kind in ("html", "pdf", "xlsx", "json", "findings-csv", "numeric-summary-csv", "correlations-csv"):
                    file_response = page.request.get(
                        f"{base_url}/api/v1/reports/{run_id}/download/{kind}"
                    )
                    if kind == "correlations-csv":
                        results["component_checks"][f"report_download_{kind}"] = (
                            file_response.status == 200
                            and "pearson_p_bh_adjusted" in file_response.text()
                            and "spearman_p_bh_adjusted" in file_response.text()
                        )
                    else:
                        results["component_checks"][f"report_download_{kind}"] = file_response.status == 200
                    if kind == "html" and file_response.status == 200:
                        exported_html = file_response.text()

                # Settings diagnostic action.
                page.goto(f"{base_url}/settings", wait_until="networkidle")
                page.locator("#run-diagnostics").click()
                results["component_checks"]["settings_diagnostics"] = page.locator("#diagnostics-output").is_visible()

                # Run through every page at every requested width and capture screenshots.
                # The cinematic landing page and the actual standalone workspace use live data.
                page.goto(f"{base_url}/", wait_until="networkidle")
                results["component_checks"]["seven_scene_homepage"] = (
                    page.locator("[data-story-panel]").count() == 7
                    and page.locator("#fibre-canvas").count() == 1
                    and page.locator(".ambrel-links a").count() == 5
                )
                page.screenshot(path=str(output_dir / "homepage-story-hero.png"), animations="disabled")
                page.goto(f"{base_url}/workspace", wait_until="networkidle")
                results["component_checks"]["standalone_workspace"] = (
                    page.locator(".workspace-overview").is_visible()
                    and page.locator(".forge-kpis .forge-kpi").count() == 4
                )
                page.screenshot(path=str(output_dir / "workspace-overview.png"), full_page=True, animations="disabled")

                # Reduced motion must expose the complete content without requiring scroll animation.
                reduced_page = context.new_page()
                reduced_page.emulate_media(reduced_motion="reduce")
                reduced_page.goto(f"{base_url}/", wait_until="networkidle")
                reduced_page.wait_for_selector(".ambrel-stage.fibre-reduced-motion")
                results["component_checks"]["reduced_motion_static_story"] = (
                    reduced_page.locator("[data-story-panel]:visible").count() == 7
                    and reduced_page.locator(".forge-dashboard").is_visible()
                )
                reduced_page.screenshot(path=str(output_dir / "homepage-reduced-motion.png"), full_page=True, animations="disabled")
                reduced_page.close()

                # Exercise the no-WebGL2 fallback in an isolated context.
                fallback_context = browser.new_context(viewport={"width": 1280, "height": 900})
                fallback_context.add_init_script("""
                  const originalGetContext = HTMLCanvasElement.prototype.getContext;
                  HTMLCanvasElement.prototype.getContext = function(type, ...args) {
                    if (type === "webgl2") return null;
                    return originalGetContext.call(this, type, ...args);
                  };
                """)
                fallback_page = fallback_context.new_page()
                fallback_page.goto(f"{base_url}/", wait_until="networkidle")
                results["component_checks"]["webgl2_fallback"] = fallback_page.locator(".ambrel-stage.fibre-webgl-fallback").is_visible()
                fallback_page.screenshot(path=str(output_dir / "homepage-webgl-fallback.png"), animations="disabled")
                fallback_context.close()

                routes = [
                    "/", "/workspace", "/datasets", f"/datasets/{dataset_id}",
                    f"/datasets/{dataset_id}/explorer",
                    f"/datasets/{dataset_id}/analysis",
                    "/reports", report_url.replace(base_url, ""),
                    "/history", "/settings",
                ]
                for width, height in VIEWPORTS:
                    page.set_viewport_size({"width": width, "height": height})
                    for index, route in enumerate(routes, start=1):
                        response = page.goto(f"{base_url}{route}", wait_until="networkidle", timeout=30000)
                        if not response or response.status != 200:
                            results["layout_issues"].append({
                                "viewport": width, "route": route,
                                "issue": f"page status {response.status if response else 'no response'}",
                            })
                            continue
                        page.wait_for_timeout(150)
                        layout = page.evaluate("""() => {
                          const viewport = innerWidth;
                          const root = document.documentElement;
                          const cards = [...document.querySelectorAll('.chart-card')];
                          const geometry = cards.map((card, index) => {
                            const head = card.querySelector('.chart-card-head')?.getBoundingClientRect();
                            const plot = card.querySelector('.chart-viewport')?.getBoundingClientRect();
                            const footer = card.querySelector('.chart-footer')?.getBoundingClientRect();
                            const svg = card.querySelector('.chart-svg')?.getBoundingClientRect();
                            const cardRect = card.getBoundingClientRect();
                            return {
                              index,
                              cardWidth: cardRect.width,
                              headBottom: head?.bottom ?? null,
                              plotTop: plot?.top ?? null,
                              plotBottom: plot?.bottom ?? null,
                              footerTop: footer?.top ?? null,
                              viewportWidth: plot?.width ?? null,
                              plotScrollWidth: card.querySelector('.chart-viewport')?.scrollWidth ?? null,
                              plotClientWidth: card.querySelector('.chart-viewport')?.clientWidth ?? null,
                              svgWidth: svg?.width ?? null
                            };
                          });
                          return {
                            viewport,
                            pageScrollWidth: root.scrollWidth,
                            pageHeight: root.scrollHeight,
                            chartCount: cards.length,
                            svgCount: document.querySelectorAll('.chart-svg').length,
                            geometry
                          };
                        }""")
                        screenshot_name = f"{width}-{index:02d}-{route.strip('/').replace('/', '-') or 'home'}.png"
                        await_path = output_dir / screenshot_name
                        page.screenshot(path=str(await_path), full_page=(route != "/"), animations="disabled")
                        if layout["pageScrollWidth"] > width:
                            results["layout_issues"].append({
                                "viewport": width, "route": route,
                                "issue": f"page horizontal overflow {layout['pageScrollWidth']} > {width}",
                            })
                        if layout["chartCount"] and layout["svgCount"] != layout["chartCount"]:
                            results["layout_issues"].append({
                                "viewport": width, "route": route,
                                "issue": f"chart renderer produced {layout['svgCount']} SVGs for {layout['chartCount']} chart cards",
                            })
                        for item in layout["geometry"]:
                            if item["headBottom"] is not None and item["plotTop"] is not None and item["headBottom"] > item["plotTop"] + 2:
                                results["layout_issues"].append({
                                    "viewport": width, "route": route, "chart": item["index"],
                                    "issue": "chart title/description overlaps plot region",
                                })
                            if item["plotBottom"] is not None and item["footerTop"] is not None and item["plotBottom"] > item["footerTop"] + 2:
                                results["layout_issues"].append({
                                    "viewport": width, "route": route, "chart": item["index"],
                                    "issue": "chart plot region overlaps footer",
                                })
                            if item["viewportWidth"] is not None and item["viewportWidth"] < 280:
                                results["layout_issues"].append({
                                    "viewport": width, "route": route, "chart": item["index"],
                                    "issue": f"chart viewport is too narrow ({item['viewportWidth']:.1f}px; minimum 280px)",
                                })
                            if item["svgWidth"] is not None and item["svgWidth"] < min(720, item["viewportWidth"] or 720) - 2:
                                results["layout_issues"].append({
                                    "viewport": width, "route": route, "chart": item["index"],
                                    "issue": f"chart drawing is narrower than its viewport ({item['svgWidth']:.1f}px)",
                                })
                        results["viewports"].append({
                            "width": width, "height": height, "route": route,
                            "page_status": response.status, **layout,
                            "screenshot": screenshot_name,
                        })

                # Audit the standalone HTML export as a separate responsive surface.
                results["report_export_viewports"] = []
                export_scroll_accessibility_passed = True
                export_keyboard_scroll_passed = True
                export_keyboard_scroll_checks = 0
                if exported_html:
                    export_page = context.new_page()
                    export_page.on(
                        "console",
                        lambda message: results["console_errors"].append("HTML export: " + message.text)
                        if message.type == "error" else None,
                    )
                    export_page.on("pageerror", lambda error: results["page_errors"].append("HTML export: " + str(error)))
                    for width, height in VIEWPORTS:
                        export_page.set_viewport_size({"width": width, "height": height})
                        export_page.set_content(exported_html, wait_until="load")
                        export_page.wait_for_selector(".chart-card .chart-svg", timeout=30000)
                        export_layout = export_page.evaluate("""() => {
                          const root = document.documentElement;
                          const cards = [...document.querySelectorAll('.chart-card')];
                          const geometry = cards.map((card, index) => {
                            const head = card.querySelector('.chart-card-head')?.getBoundingClientRect();
                            const plot = card.querySelector('.chart-viewport')?.getBoundingClientRect();
                            const footer = card.querySelector('.chart-footer')?.getBoundingClientRect();
                            const svg = card.querySelector('.chart-svg')?.getBoundingClientRect();
                            const scrollArea = card.querySelector('.chart-viewport');
                            return {
                              index,
                              headBottom: head?.bottom ?? null,
                              plotTop: plot?.top ?? null,
                              plotBottom: plot?.bottom ?? null,
                              footerTop: footer?.top ?? null,
                              viewportWidth: plot?.width ?? null,
                              plotScrollWidth: scrollArea?.scrollWidth ?? null,
                              plotClientWidth: scrollArea?.clientWidth ?? null,
                              scrollAreaTabIndex: scrollArea?.tabIndex ?? null,
                              scrollAreaRole: scrollArea?.getAttribute('role') ?? null,
                              scrollAreaLabel: scrollArea?.getAttribute('aria-label') ?? null,
                              scrollAreaDescription: scrollArea?.getAttribute('aria-describedby') ?? null,
                              scrollAreaDescriptionText: scrollArea?.getAttribute('aria-describedby')
                                ? document.getElementById(scrollArea.getAttribute('aria-describedby'))?.textContent ?? null
                                : null,
                              svgWidth: svg?.width ?? null
                            };
                          });
                          return {
                            pageScrollWidth: root.scrollWidth,
                            chartCount: cards.length,
                            svgCount: document.querySelectorAll('.chart-svg').length,
                            geometry
                          };
                        }""")
                        if export_layout["pageScrollWidth"] > width:
                            results["layout_issues"].append({
                                "viewport": width, "route": "standalone HTML report",
                                "issue": f"page horizontal overflow {export_layout['pageScrollWidth']} > {width}",
                            })
                        if export_layout["chartCount"] != export_layout["svgCount"]:
                            results["layout_issues"].append({
                                "viewport": width, "route": "standalone HTML report",
                                "issue": f"chart renderer produced {export_layout['svgCount']} SVGs for {export_layout['chartCount']} chart cards",
                            })
                        for item in export_layout["geometry"]:
                            if (
                                item["scrollAreaTabIndex"] != 0
                                or item["scrollAreaRole"] != "region"
                                or not item["scrollAreaLabel"]
                                or not item["scrollAreaDescription"]
                                or not item["scrollAreaDescriptionText"]
                            ):
                                export_scroll_accessibility_passed = False
                                results["layout_issues"].append({
                                    "viewport": width, "route": "standalone HTML report", "chart": item["index"],
                                    "issue": "chart scroll region is not keyboard-focusable or has incomplete accessible naming/help",
                                })
                            if (
                                item["plotScrollWidth"] is not None
                                and item["plotClientWidth"] is not None
                                and item["plotScrollWidth"] > item["plotClientWidth"] + 2
                            ):
                                area = export_page.locator(".chart-viewport").nth(item["index"])
                                area.evaluate("el => { el.scrollLeft = 0; el.focus(); }")
                                area.press("ArrowRight")
                                arrow_position = area.evaluate("el => el.scrollLeft")
                                area.press("End")
                                end_position = area.evaluate("el => el.scrollLeft")
                                max_scroll = area.evaluate("el => el.scrollWidth - el.clientWidth")
                                area.press("Home")
                                home_position = area.evaluate("el => el.scrollLeft")
                                export_keyboard_scroll_checks += 1
                                if not (
                                    arrow_position > 0
                                    and end_position >= max_scroll - 1
                                    and home_position <= 1
                                ):
                                    export_keyboard_scroll_passed = False
                                    results["layout_issues"].append({
                                        "viewport": width, "route": "standalone HTML report", "chart": item["index"],
                                        "issue": "chart scroll region did not respond to ArrowRight, End and Home keyboard controls",
                                    })
                            if item["viewportWidth"] is not None and item["viewportWidth"] < 280:
                                results["layout_issues"].append({
                                    "viewport": width, "route": "standalone HTML report", "chart": item["index"],
                                    "issue": f"chart viewport is too narrow ({item['viewportWidth']:.1f}px; minimum 280px)",
                                })
                            if item["headBottom"] is not None and item["plotTop"] is not None and item["headBottom"] > item["plotTop"] + 2:
                                results["layout_issues"].append({
                                    "viewport": width, "route": "standalone HTML report", "chart": item["index"],
                                    "issue": "chart title/description overlaps plot region",
                                })
                            if item["plotBottom"] is not None and item["footerTop"] is not None and item["plotBottom"] > item["footerTop"] + 2:
                                results["layout_issues"].append({
                                    "viewport": width, "route": "standalone HTML report", "chart": item["index"],
                                    "issue": "chart plot region overlaps footer",
                                })
                            if item["svgWidth"] is not None and item["svgWidth"] < min(720, item["viewportWidth"] or 720) - 2:
                                results["layout_issues"].append({
                                    "viewport": width, "route": "standalone HTML report", "chart": item["index"],
                                    "issue": f"chart drawing is too narrow ({item['svgWidth']:.1f}px)",
                                })
                        export_page.locator(".chart-card").first.scroll_into_view_if_needed()
                        export_screenshot = output_dir / f"export-{width}-report.png"
                        export_page.screenshot(path=str(export_screenshot), animations="disabled")
                        results["report_export_viewports"].append({
                            "width": width, "height": height, **export_layout,
                            "screenshot": export_screenshot.name,
                        })
                    export_page.close()
                    results["component_checks"]["standalone_html_report_responsive"] = True
                    results["component_checks"]["standalone_html_chart_scrolling_accessible"] = (
                        bool(results["report_export_viewports"]) and export_scroll_accessibility_passed
                    )
                    results["component_checks"]["standalone_html_chart_keyboard_scrolling"] = (
                        export_keyboard_scroll_checks > 0 and export_keyboard_scroll_passed
                    )
                else:
                    results["component_checks"]["standalone_html_report_responsive"] = False
                    results["component_checks"]["standalone_html_chart_scrolling_accessible"] = False
                    results["component_checks"]["standalone_html_chart_keyboard_scrolling"] = False

                results["screenshot_directory"] = str(output_dir)
                results["passed"] = (
                    not results["layout_issues"]
                    and not results["console_errors"]
                    and not results["page_errors"]
                    and all(results["component_checks"].values())
                )
                (output_dir / "ui-audit-results.json").write_text(
                    json.dumps(results, indent=2), encoding="utf-8"
                )
                browser.close()
        finally:
            server.shutdown()
            thread.join(timeout=5)
            app.extensions["dataforge_jobs"].executor.shutdown(wait=True, cancel_futures=True)

        print(json.dumps(results, indent=2))
        return 0 if results.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
