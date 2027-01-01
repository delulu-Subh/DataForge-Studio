# Agentic workflows design — DataForge Studio

**Status:** Proposed design only. No LLM dependency or runtime agent is introduced by this document.

## Product direction
Add an opt-in **AI Data Analyst** that turns natural-language questions into reviewable analysis configurations and explains completed deterministic results. DataForge remains a statistical analysis and reporting product; it does not become an AutoML or arbitrary code-execution platform.

## Current architecture to preserve
DataForge is a Flask modular monolith. Its readers/profile service, configuration validators, shared analysis engine, findings/intelligence, report builder, exports, persistence and bounded jobs remain authoritative. Automatic and custom analysis use the same engine. Charts and reports consume structured results.

## Proposed user journey
1. User uploads a dataset and inspects its deterministic profile.
2. User asks a natural-language analytical question.
3. The assistant returns a draft plan: candidate columns, supported methods, filters/groupings, chart choices, assumptions and ambiguity questions.
4. User reviews/edits the plan in the existing Analysis Configuration UI.
5. Existing validators and engine execute it.
6. Assistant drafts an explanation using persisted result/evidence references.
7. User reviews and exports through existing pathways.

No silent execution or automatic modification of saved configuration.

## Target architecture
```text
Question + dataset profile
 -> Analysis Copilot application service
 -> Optional planner provider (structured output only)
 -> Draft-plan schema + supported-grammar validator
 -> Existing analysis validators
 -> User review
 -> Existing job manager + deterministic engine
 -> Persisted structured result
 -> Evidence selector + grounding validator
 -> Optional narrative provider
 -> Existing report builder / exports
```

Start with a provider adapter inside the modular monolith. Do not introduce multi-agent orchestration, vector databases, microservices or a new queue before evaluation proves they are needed.

## Allow-listed tools
- `get_dataset_profile_summary`
- `list_supported_analysis_methods`
- `get_supported_question_grammar`
- `validate_draft_analysis_config`
- `get_completed_run_evidence`
- `draft_report_narrative`

Only the existing validated services execute analysis. No generic Python, SQL, filesystem, shell, URL-fetch or arbitrary HTTP tool.

## Privacy and prompt injection
- Offline deterministic workflows remain fully usable without a provider.
- Do not send raw uploads or row-level data externally by default; start with structural profiles and approved aggregates.
- External inference requires explicit opt-in and disclosure of data categories.
- Treat cell values, headers, filenames and retrieved documents as untrusted data.
- Mask direct identifiers/sensitive values before provider context assembly.
- Validate provider output against strict schemas/current supported grammar.
- Bound request/response size, latency, rate and cost. Invalid output fails closed to manual configuration.

## Evaluation plan
| Test | Required result |
|---|---|
| Supported natural-language request | Correct draft method and columns. |
| Ambiguous column/question | Ask for clarification. |
| Unsupported request | State scope boundary; do not invent AutoML/forecasting. |
| Numerical fixture | Report exactly matches engine values. |
| Sparse contingency table | Follow implemented Fisher/Monte Carlo rule. |
| Multiple testing | Preserve adjusted p-values. |
| Historical gap | Do not present it as observed zero activity. |
| Cell-level prompt injection | Cannot add tools or alter policy. |
| Invalid structured output | Reject and allow manual workflow. |
| Provider unavailable | Core analysis/reporting continues. |
| Report grounding | Every quantitative claim references persisted evidence. |

Track config validity, method-selection accuracy, ambiguity abstention, grounded-claim rate, unsupported-claim rate, provider cost/latency and offline parity. Use deterministic graders for numeric/policy checks, human review for narrative usefulness.

## Delivery sequence
- **D0 — Foundation:** repository instructions, portable skills and this design/evaluation plan (this PR).
- **D1 — Contracts:** typed draft-plan and evidence schemas with offline fixtures.
- **D2 — Planner:** opt-in provider adapter creating drafts only.
- **D3 — Grounded narrative:** evidence references and claim validation.
- **D4 — Controlled rollout:** prompt-injection tests, privacy review, observability and provider cost limits.

## Explicit non-goals
No predictive AutoML, forecasting, model registry, Qlib, GS Quant or agentic trading dependencies are added. Existing product exclusions remain in force.

## Research references
Patterns were informed by [Anthropic Skills](https://github.com/anthropics/skills), [Everything Claude Code](https://github.com/WorldFlowAI/everything-claude-code), [Matt Pocock's skills](https://github.com/mattpocock/skills), [Jane Street Agent Skills](https://github.com/janestreet/agent_skills), [Understand Anything](https://github.com/KnowifyLab/Understand-Anything), [Graphify](https://github.com/Graphify-Labs/graphify) and [Headroom](https://github.com/headroomlabs-ai/headroom). No third-party skill text is copied into this design.
