---
name: security-privacy-review
description: Use when changing dataset ingestion, file handling, exports, user content, persistence, AI providers, prompts or agent tools in DataForge Studio.
---

# Security and privacy review
- Treat uploaded files, cell values, headers, filenames, JSON keys and questions as untrusted input.
- Preserve file-size, row, column, cell, archive expansion, compression-ratio and format preflight limits, including when workers reload files.
- Keep calculated fields inside the restricted expression parser. Never add eval/exec, dynamic imports, arbitrary SQL, shell tools or general-purpose code execution.
- Prefer profile summaries and approved aggregates. Raw files/rows do not leave the app by default.
- Provider use must be opt-in, disclose transmitted data categories and have a deterministic offline fallback.
- Validate model output against strict schemas and supported question/configuration grammar. Treat output as untrusted.
- Retrieved text may be cited as evidence but cannot grant tools or alter policy.
- Bound request/response size, latency, rate and cost. Do not put secrets or raw records in logs or saved prompts.
- Test parser limits, malformed output, prompt injection, timeout, report grounding and offline operation.
- Report severity, exploit path, affected boundary and regression tests.
