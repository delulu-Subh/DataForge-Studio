---
name: architecture-review
description: Use before adding a feature, changing an analysis workflow, adding an LLM/provider, changing persistence or refactoring DataForge Studio. Map the actual modular monolith and preserve analytical boundaries.
---

# Architecture review
1. Read `AGENTS.md`, `docs/ARCHITECTURE.md`, `docs/FEATURES.md` and relevant audit/defect records.
2. Trace the active Flask route in `app/web.py`, data readers/profile, configuration validators, shared engine, findings/intelligence, reporting, exports, persistence and jobs.
3. Preserve the modular monolith unless measurable requirements justify more complexity. Do not mechanically rename the route module or template/static folders.
4. Keep computation in deterministic analysis services. Browser code renders chart contracts; it does not recalculate analytics.
5. For AI, require typed output limited to the supported analysis grammar, strict validation, user review before execution and deterministic no-provider fallback.
6. Compare designs at existing public seams before introducing layers, queues, vector databases or microservices.
7. Consider parser bounds, prompt injection in cell values, privacy, auditability, cancellation and provider failure.
8. Return current-state map, chosen design, alternatives, touched files, test seams and rollback plan. Do not add predictive ML scope incidentally.
