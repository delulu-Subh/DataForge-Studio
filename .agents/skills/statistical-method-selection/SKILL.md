---
name: statistical-method-selection
description: Use when selecting, reviewing or explaining DataForge statistical analyses, including correlations, group comparisons, sparse contingency tables, normality, effect sizes, confidence intervals and multiple testing.
---

# Statistical method selection
1. Identify the question, outcome, grouping variables, data types, sample size and observational unit.
2. Inspect missingness, non-finite values, outliers, duplicates, category counts, repeated measures and dependence risks.
3. Select only methods implemented by the current engine: Pearson/Spearman correlation; Welch unequal-variance t-test for two-group mean comparisons; Kruskal-Wallis for suitable three-plus group comparisons; Fisher exact for sparse 2x2 tables; fixed-margin Monte Carlo chi-square for larger sparse tables; asymptotic chi-square only when expected-cell requirements are satisfied.
4. State assumptions and what uploaded values cannot establish: independence, sampling design, representativeness and causal identification.
5. Report sample size, estimate, p-value, effect size and interval only when computed by the engine.
6. Preserve configured Benjamini-Hochberg adjustment. Do not cherry-pick unadjusted p-values.
7. Outlier flags are review signals, not automatic corrections. Do not turn missing historical periods into observed zero activity.
8. Never invent p-values, confidence intervals or effect sizes. Never claim correlation proves causation.
9. If the question exceeds implemented methods, state the limitation and offer a supported alternative.
