---
name: evidence-grounded-reporting
description: Use when creating or reviewing DataForge findings, recommendations, executive summaries, AI explanations, charts or exported reports.
---

# Evidence-grounded reporting
1. Consume structured results from the shared analysis engine. Do not recalculate metrics or infer unseen data.
2. Trace each material claim to a finding ID, result table, statistic, sample size, chart or profile field.
3. Separate observed result, statistical interpretation, recommendation, limitation and unresolved question.
4. Preserve units, rounding, signs, denominators, sample sizes, missingness and period-gap semantics.
5. Do not imply causation from correlation, representativeness from convenience data, or business importance from statistical significance alone.
6. For LLM explanations, provide bounded evidence objects, require structured output with evidence references and reject ungrounded claims.
7. Abstain when evidence is absent or contradictory. Never fill missing values with plausible-sounding numbers.
8. Keep executive wording concise while retaining methods, assumptions and warnings in technical detail.
9. Verify HTML, PDF and Excel exports preserve the same evidence and limitations.
