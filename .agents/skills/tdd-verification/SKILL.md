---
name: tdd-verification
description: Use for every DataForge feature, bug fix, statistical change, parser change, AI-assisted configuration or report change. Enforce vertical-slice TDD at public service boundaries.
---

# TDD and verification
- Test observable behavior through reader, validated configuration, analysis engine, findings, report builder, Flask endpoint or export. Avoid tests coupled to private helpers.
- Write one behavior-level failing test, run it, implement the smallest slice, rerun focused and adjacent regression tests, then refactor only after green.
- Use independent expected values. Avoid tautological assertions and mocks that do not reflect real dependency behavior.
- Preserve parser limits and format-specific preflight protections; distinguish missing values, non-finite values and time gaps.
- Keep statistical assumptions, sample sizes, effect sizes, confidence intervals and multiple-testing corrections explicit.
- Keep the analysis engine as the only numeric source of truth; chart/report exports must reflect stored results.
- Preserve the restricted calculated-field parser and offline operation.
- Use configured tests (currently under `tests/current`) and available security/lint tools. Report exact counts, skips, failures and unavailable checks. Passing unit tests do not prove statistical or production validity.
