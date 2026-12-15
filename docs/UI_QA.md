# UI/UX and Responsive QA Report

## Scope reviewed

- Home
- Datasets
- Dataset Profile
- Data Explorer
- Analysis Configuration
- Reports list
- Generated Report
- Analysis History
- Settings

## Design changes applied

1. Added one dark DataForge design system with the required eleven color tokens and four font-stack tokens.
2. Reworked the application shell with a consistent navigation, top bar, content width and footer.
3. Restyled panels, metrics, tables, forms, buttons, tags, notices and page headings.
4. Reworked the report page into separately spaced report sections.
5. Added report table captions, row counts, a dedicated scroll container and display-only numerical formatting.
6. Limited in-page report table previews to 15 visible rows with an expandable section through 100 rows. The complete tables remain available through Excel exports.
7. Added separate chart title, description, plot area, legend/renderer area and footer regions.
8. Added dedicated chart card sizing and a full-width treatment for correlation heatmaps.
9. Added internal horizontal scrolling for chart plot regions on narrow screens. The page itself is not intended to scroll horizontally.
10. Increased SVG axis/label text sizing and corrected negative values in bar charts and line/scatter axes.
11. Removed the external Plotly runtime dependency. The browser and standalone HTML report use the local SVG chart renderer.
12. Added a scroll hint for mobile chart cards.
13. Added an export menu for the additional CSV result exports.
14. Added reduced-motion CSS and visible focus styling.

## Exact color token check

The automated frontend contract tests verify:
- `--bg: #08111F`
- `--bg-2: #0C1A2E`
- `--bg-3: #101F36`
- `--fg: #F4F7FA`
- `--muted: #A9B6C6`
- `--silver: #CBD3DC`
- `--accent: #E58A3A`
- `--blue: #3C78D8`
- `--line: rgba(203, 211, 220, 0.16)`
- `--pill-bg: #E58A3A`
- `--pill-fg: #08111F`

The active UI source was checked for unapproved hexadecimal colors.

## Responsive implementation

CSS includes breakpoints at:
- 1180 px
- 900 px
- 700 px
- 390 px

Tables use their own horizontal scroll area. Chart plot areas use their own scroll area on narrower screens. The sidebar navigation switches to a horizontal mobile navigation.

## Browser visual verification scope and limitation

Full Playwright navigation through the local application is blocked in this execution environment (`ERR_BLOCKED_BY_ADMINISTRATOR`). The report itself was subsequently tested in Chromium by fetching the actual Flask-rendered markup, stylesheet and chart renderer, then rendering them with Playwright `set_content`.

Verified in Chromium:
- All 18 in-app report charts at 375, 768, 1024, 1280 and 1440 px.
- All 18 standalone HTML-export charts at the same widths.
- Chart title/plot/footer separation and minimum plot viewport widths.
- No page-level horizontal overflow on either report surface.
- Screenshots reviewed at mobile, tablet and desktop sizes.

Still outstanding:
- Full navigation through all nine application routes in the target Windows browser.
- Browser-level keyboard and touch interaction inspection across all pages.
- Full visual review of every non-report page.
- Lighthouse, real-device performance and full accessibility audits.

The report-specific chart geometry is browser-verified; this does not substitute for the remaining full application audit on Windows.

## Chart-width defect retest — 13 December 2026

The subsequent Playwright audit data showed a severe chart-width defect that the previous audit had not detected. Investigation found two causes: native `figure` margins removed 80 px from each chart grid cell, and the report contents sidebar left too little room at tablet widths. A second inspection found that the SVG viewBox was being scaled down with the card, making axis text too small.

### Corrections

- Reset `.chart-card` figure margins to `0` and make each chart card fill its grid track.
- Use a 680 px minimum chart-card track so another grid column is only created when a sufficiently wide card is available.
- Stack the report contents navigation above the report at widths up to 1180 px.
- Retain a 720 px minimum SVG canvas and keep overflow inside each chart viewport, not on the whole page.
- Apply the same figure reset, chart grid and SVG canvas rules to standalone HTML reports.
- Reduce standalone mobile chart-card padding so the visible plotting viewport remains at least 280 px at 375 px.
- Update `scripts/visual_audit.py` to report chart card and SVG dimensions, fail when any plot viewport is below 280 px, verify every chart has an SVG, and audit the standalone HTML export as well as the application report page.

### Chromium layout measurements

Measurements below were taken in Chromium using the actual report HTML, stylesheet and chart renderer fetched from the running Flask application and composed in the browser with Playwright `set_content`. This bypassed the environment's navigation restriction while still measuring browser layout and producing screenshots. All charts were checked for title/plot/footer separation.

**Historical application report page — 18-chart generation (13 December; superseded by AN-005):**

| Viewport | Smallest plot viewport | SVG drawing width | Page scroll width | Result |
|---:|---:|---:|---:|---|
| 375 px | 295 px | 720 px | 375 px | Pass; chart-local horizontal scrolling |
| 768 px | 472 px | 720 px | 768 px | Pass; chart-local horizontal scrolling |
| 1024 px | 679.1 px | 720 px | 1024 px | Pass; slight chart-local scrolling |
| 1280 px | 635.5 px | 720 px | 1280 px | Pass; chart-local scrolling |
| 1440 px | 784.8 px | 784.8 px | 1440 px | Pass; no chart-local scrolling needed |

**Historical standalone HTML export — 18-chart generation (13 December; superseded by AN-005):**

| Viewport | Smallest plot viewport | SVG drawing width | Page scroll width | Result |
|---:|---:|---:|---:|---|
| 375 px | 285 px | 720 px | 375 px | Pass; chart-local horizontal scrolling |
| 768 px | 637.9 px | 720 px | 768 px | Pass; chart-local horizontal scrolling |
| 1024 px | 880 px | 880 px | 1024 px | Pass |
| 1280 px | 1136 px | 1136 px | 1280 px | Pass |
| 1440 px | 1144 px | 1144 px | 1440 px | Pass |

The in-app report screenshot at 375 px, 768 px and 1440 px and the standalone HTML report screenshot at 375 px were inspected. The chart titles, plot regions and footers remain separate. No page-level horizontal overflow was measured.

### Verification scope and limitation

- Historical pre-AN-005 pytest run: 75 passed. This is not the test result for AN-005 or P3-002.
- Python compilation: passed.
- Chart-renderer JavaScript syntax: passed.
- In-app and standalone report rendering in Chromium: passed at all five target widths.
- Browser navigation to the local server remains blocked in this execution environment. The screenshots and geometry checks used fetched route markup/CSS/JS with `set_content`; this verifies browser rendering but is not a substitute for the full on-machine navigation, keyboard/touch and Lighthouse audits.

## Standalone report chart scrolling accessibility — 14 December 2026

The R2 Windows browser evidence showed that standalone report charts retained a 720 px SVG canvas inside narrower chart viewports (285 px at a 375 px browser width and 637.9 px at 768 px). This is intentional to preserve chart labels and plotting detail; the exported report does not create page-level horizontal overflow.

The follow-up correction retains that readable canvas and improves how users discover and operate the chart-local scroll area:

- Each standalone chart viewport is a named, keyboard-focusable region (`tabindex="0"`, `role="region"`, and a chart-specific accessible name).
- Each chart region references shared instructions explaining touch/trackpad scrolling and keyboard navigation. Left/Right scroll by 120 px; Home and End jump to the first and last horizontal positions.
- Keyboard focus has a visible accent outline.
- Horizontal scrollbar styling, touch scrolling and horizontal overscroll containment make the local scroll behavior easier to discover without moving the page itself.
- The visual audit now fails the standalone chart check if the scroll region is not focusable, named and associated with the instructions, or if ArrowRight, Home and End do not move the chart viewport as expected.

The 720 px minimum canvas is deliberately retained. This avoids shrinking SVG labels to unreadable sizes on small screens; charts requiring more horizontal space continue to scroll within their own region.

Static validation for this follow-up passed: Python compilation, JavaScript syntax checks, standalone HTML generation/markup checks and 13 dependency-free frontend contract checks. A full pytest run and a fresh Chromium/Playwright execution were not completed in the authoring environment because Flask/Playwright were unavailable and package installation was blocked by network DNS. The updated Windows visual audit is therefore required before this follow-up can be treated as browser-verified.


## Correlation export QA

The report browser audit downloads `correlations-csv` and verifies that the response includes both `pearson_p_bh_adjusted` and `spearman_p_bh_adjusted` columns. The report-page export menu exposes this download beside the other CSV formats.


## AN-005 Windows verification — 14 December 2026

The owner-side Windows QA run for AN-005 completed successfully. The supplied browser report ended with `"passed": true`, and the PowerShell runner ended with `QA commands completed successfully.` The supplied report-export measurements contained 15 charts and 15 SVGs. Each measured chart scroll area exposed `tabIndex=0`, `role=region`, a chart-specific accessible label and keyboard instructions. At the supplied 880 px viewport, the document and measured chart viewports were 880 px wide. At 1280 px, the document was 1280 px and chart viewports were 1136 px. At 1440 px, the document was 1440 px and chart viewports were 1144 px. No page-level horizontal overflow is shown by those measurements.

The negative heading coordinates in some 880 px entries are viewport-relative positions: those chart headings were above the viewport at measurement time. The values alone do not establish a clipping or overlap defect.

The historical 18-chart geometry tables above document an earlier report build and must not be interpreted as the chart count in AN-005. The historical 75-test result likewise predates the AN-005/P3-002 release sequence.

## P3-002 changes — verification pending

The P3-002 candidate introduces a restrictive nonce-based Content Security Policy, private no-store cache headers, bounded dataset pagination, and a Settings diagnostics live region. Static/package validation has been completed, but the Flask regression suite and fresh Chromium browser audit for this candidate have not yet been run. Refer to `COMPONENT_TEST_MATRIX.md`, `TEST_REPORT.md` and `BUILD_STATUS.md` for the current verification boundary. Screen-reader validation remains outstanding even after the browser tests pass.
