import math
import hashlib
import json
import numpy as np
import pandas as pd
from scipy import stats
from .validators import validate_config
from .expressions import evaluate_formula, FormulaError
from .questions import answer_supported_question
from ..data.profiling import build_profile


class AnalysisError(ValueError):
    pass


def run_analysis(frame, profile, config, dataset_id, run_id, max_chart_points=1500):
    config = validate_config(config, profile, list(frame.columns))
    working = _apply_filters(frame.copy(), config["filters"])

    # Preserve source-value semantics before normalising infinities and
    # coercing invalid numeric strings. Descriptive missing counts must report
    # actual source nulls, not values excluded later from numeric calculations.
    source_missing_counts = {
        column: int(working[column].isna().sum()) for column in working.columns
    }
    source_non_finite_counts = {}
    source_invalid_counts = {}
    custom_metric_warnings = []
    if working.empty:
        raise AnalysisError("The selected filters leave no rows to analyse.")
    for item in config["custom_metrics"]:
        name = str(item["name"]).strip()[:80]
        if name in working.columns:
            raise AnalysisError(f"Custom metric name {name!r} already exists as a source column.")
        try:
            value = evaluate_formula(str(item["formula"]), working)
            raw_metric = pd.to_numeric(value, errors="coerce")
            if not isinstance(raw_metric, pd.Series):
                raw_metric = pd.Series(raw_metric, index=working.index)
            metric_values = raw_metric.to_numpy(dtype=float, na_value=np.nan)
            source_missing_counts[name] = int(raw_metric.isna().sum())
            source_non_finite_counts[name] = int(np.isinf(metric_values).sum())
            source_invalid_counts[name] = 0
            working[name] = raw_metric.replace([np.inf, -np.inf], np.nan)
            invalid_count = int(working[name].isna().sum())
            if invalid_count:
                custom_metric_warnings.append(f"Custom metric {name!r} produced {invalid_count} missing or non-finite values; these observations were excluded from numeric summaries.")
        except FormulaError as exc:
            raise AnalysisError(f"Custom metric {name!r}: {exc}") from exc
        config["selected_columns"]["numeric"].append(name)

    selected = config["selected_columns"]
    ignored = set(selected["ignored"])
    numeric_cols = [c for c in selected["numeric"] if c not in ignored and c in working]
    for column in numeric_cols:
        source_series = working[column].copy()
        if not pd.api.types.is_numeric_dtype(working[column]):
            converted = pd.to_numeric(working[column].astype("string").str.replace(",", "", regex=False), errors="coerce")
            non_empty = int(working[column].notna().sum())
            valid_ratio = float(converted.notna().sum() / max(1, non_empty))
            if valid_ratio < 0.95:
                raise AnalysisError(f"Column {column!r} was selected as numeric but only {valid_ratio:.1%} of non-empty values can be parsed as numbers. Review its role or clean the values first.")
            working[column] = converted
        raw_numeric = pd.to_numeric(working[column], errors="coerce")
        raw_values = raw_numeric.to_numpy(dtype=float, na_value=np.nan)
        source_non_finite_counts.setdefault(
            column, int(np.isinf(raw_values).sum())
        )
        source_invalid_counts.setdefault(
            column,
            int((source_series.notna() & raw_numeric.isna()).sum()),
        )
        working[column] = raw_numeric.replace([np.inf, -np.inf], np.nan)
    categorical_cols = [c for c in selected["categorical"] + selected["identifier"] if c not in ignored and c in working]
    datetime_cols = [c for c in selected["datetime"] if c not in ignored and c in working]
    text_cols = [c for c in selected["text"] if c not in ignored and c in working]
    if config["analysis_mode"] == "automatic" and not any((numeric_cols, categorical_cols, datetime_cols, text_cols)):
        raise AnalysisError("No analysable columns were detected. Inspect the column roles and configure the analysis manually.")

    modules = config["analysis_modules"]
    data_quality = _quality_summary(frame) if modules.get("data_quality") else {}
    descriptive = (
        _descriptive(
            working,
            numeric_cols,
            categorical_cols,
            text_cols,
            config["metrics"],
            source_missing_counts=source_missing_counts,
            non_finite_counts=source_non_finite_counts,
            invalid_counts=source_invalid_counts,
        )
        if modules.get("descriptive")
        else {}
    )
    distributions = _distributions(working, numeric_cols, categorical_cols) if modules.get("distributions") else {}
    correlations = _correlations(working, numeric_cols) if modules.get("correlations") else {}
    groups = _group_analysis(working, config["group_by"], numeric_cols, config["metrics"]) if modules.get("group_analysis") else []
    outliers = _outlier_analysis(working, numeric_cols) if modules.get("outliers") else []
    statistical_tests = _statistical_tests(working, numeric_cols, categorical_cols) if modules.get("statistical_tests") else []
    date_analysis = _date_analysis(working, datetime_cols, numeric_cols, config["date_granularity"]) if modules.get("date_analysis") else []
    charts = _build_charts(
        working, numeric_cols, categorical_cols, datetime_cols, correlations, groups,
        outliers, config["charts"], max_chart_points, config["analysis_mode"],
        config["date_granularity"], modules, date_analysis=date_analysis,
    )
    findings = _build_findings(working, descriptive, correlations, groups, outliers, statistical_tests, date_analysis, data_quality)
    question_answer = answer_supported_question(config["question"], working, numeric_cols, categorical_cols, datetime_cols) if config["question"] else None
    if question_answer and question_answer["supported"]:
        findings.append({"finding_id": "finding_question_answer", "type": "custom_question", "title": "Answer to the selected analytical question", "description": question_answer["answer"], "evidence": question_answer["evidence"], "sample_size": question_answer["evidence"].get("sample_size", len(working)), "confidence": None, "limitations": question_answer["limitations"], "source_analysis": question_answer["method"]})
    warnings = list(custom_metric_warnings)
    suppressed_spearman_pairs = [
        pair for pair in correlations.get("pairs", [])
        if pair.get("spearman_p") is None
        and pair.get("pearson_p") is not None
        and pair.get("sample_size", 0) < SPEARMAN_INFERENCE_MIN_SAMPLE_SIZE
    ]
    if suppressed_spearman_pairs:
        warnings.append(
            f"Spearman p-values were suppressed for "
            f"{len(suppressed_spearman_pairs):,} pair(s) with fewer than "
            f"{SPEARMAN_INFERENCE_MIN_SAMPLE_SIZE:,} pairwise-complete observations. "
            "Pearson p-values remain available where their assumptions are appropriate."
        )
    for test in statistical_tests:
        for warning_key in ("reliability_warning", "distribution_warning"):
            warning = test.get(warning_key)
            if warning and warning not in warnings:
                warnings.append(warning)
    total_gap_periods = sum(item.get("gap_period_count", 0) for item in date_analysis)
    if total_gap_periods:
        warnings.append(
            f"Historical analysis explicitly marked {total_gap_periods:,} calendar periods with no source rows. "
            "Their sums are zero-filled for display, but this does not prove zero real-world activity; period changes are suppressed across these gaps."
        )
    if len(numeric_cols) > 30:
        warnings.append("Correlation diagnostics are limited to the first 30 selected numeric columns to bound pairwise computation.")
    if len(numeric_cols) > 20 or len(categorical_cols) > 10:
        warnings.append("Statistical group tests are bounded to the first 20 numeric and 10 categorical selected columns.")
    if len(working) < 30:
        warnings.append("The filtered dataset contains fewer than 30 observations; statistical conclusions may be unstable.")
    if not numeric_cols:
        warnings.append("No numeric measure columns are selected; numeric distributions and correlations are unavailable.")
    if not categorical_cols:
        warnings.append("No categorical columns are selected; category comparisons are unavailable.")
    if not datetime_cols:
        warnings.append("No datetime columns are selected; historical period analysis is unavailable.")
    if question_answer and not question_answer["supported"]:
        warnings.append(question_answer["answer"])
    return {
        "run_id": run_id, "dataset_id": dataset_id, "status": "completed", "analysis_type": config["analysis_mode"],
        "summary": {"source_rows": int(len(frame)), "analysed_rows": int(len(working)), "excluded_rows": int(len(frame)-len(working)), "analysed_columns": int(len(numeric_cols)+len(categorical_cols)+len(datetime_cols)+len(text_cols)), "selected_columns": numeric_cols+categorical_cols+datetime_cols+text_cols},
        "data_quality": data_quality, "statistics": {"descriptive": descriptive, "distributions": distributions, "correlations": correlations, "group_analysis": groups, "outliers": outliers, "statistical_tests": statistical_tests, "date_analysis": date_analysis},
        "findings": findings, "question_answer": question_answer, "charts": charts, "tables": {"group_analysis": groups, "statistical_tests": statistical_tests, "outliers": outliers},
        "recommendations": _recommendations(findings, data_quality), "warnings": warnings,
        "limitations": [
            "Descriptive associations do not establish causation.",
            "Outlier flags identify statistically unusual observations, not necessarily erroneous records.",
            "Statistical tests are exploratory. Independence, repeated-measure structure, sampling design, population representativeness and selection bias cannot be determined reliably from arbitrary tabular values.",
            "Benjamini-Hochberg adjusted correlation p-values control the false-discovery rate under independence or suitable positive dependence assumptions. Correlation tests can be dependent because pairs share variables and observations; treat adjusted results as exploratory, and do not interpret them as a correction for confounding or selective analysis outside the declared family.",
            "Normality diagnostics are sample-size sensitive and do not prove normality. Welch comparisons remain sensitive to severe skewness and influential observations; Kruskal-Wallis location interpretations require similarly shaped group distributions.",
            "For historical periods with no source rows, the displayed sum is zero-filled and marked as a calendar gap, not treated as evidence of zero real-world activity. Adjacent-period changes are suppressed across a gap or a period without a valid measure.",
        ],
        "metadata": {"row_count": int(len(working)), "columns": list(working.columns), "analysis_config": config}
    }


def _filter_comparison_series(series):
    """Infer numeric/date comparison semantics for common object-typed columns."""
    if pd.api.types.is_numeric_dtype(series):
        return pd.to_numeric(series, errors="coerce"), "numeric"
    if pd.api.types.is_datetime64_any_dtype(series):
        return pd.to_datetime(series, errors="coerce"), "datetime"
    text = series.astype("string")
    numeric = pd.to_numeric(text.str.replace(",", "", regex=False), errors="coerce")
    non_empty = int(text.notna().sum())
    if non_empty and numeric.notna().sum() / non_empty >= 0.95:
        return numeric, "numeric"
    parsed_dates = pd.to_datetime(text, errors="coerce", format="mixed")
    if non_empty and parsed_dates.notna().sum() / non_empty >= 0.85:
        return parsed_dates, "datetime"
    return series.astype("string"), "text"


def _apply_filters(frame, filters):
    for item in filters:
        col, op, value = item["column"], item["operator"], item.get("value")
        if col not in frame.columns:
            raise AnalysisError(f"Unknown filter column: {col!r}.")
        series = frame[col]
        if op == "is_null":
            mask = series.isna()
        elif op == "not_null":
            mask = series.notna()
        elif op in {"eq", "ne", "gt", "gte", "lt", "lte", "between"}:
            comparable, kind = _filter_comparison_series(series)
            if op in {"eq", "ne"}:
                if kind == "numeric":
                    try: right = float(value)
                    except (TypeError, ValueError): raise AnalysisError(f"Filter value for numeric column {col!r} must be numeric.")
                elif kind == "datetime":
                    try: right = pd.to_datetime(value, errors="raise")
                    except Exception as exc: raise AnalysisError(f"Filter value for date column {col!r} must be a valid date.") from exc
                else:
                    right = str(value)
                mask = comparable.eq(right) if op == "eq" else comparable.ne(right)
            elif op == "between":
                if not isinstance(value, list) or len(value) != 2:
                    raise AnalysisError("The 'between' filter requires exactly two values.")
                try:
                    if kind == "numeric":
                        lower, upper = float(value[0]), float(value[1])
                    elif kind == "datetime":
                        lower, upper = pd.to_datetime(value[0]), pd.to_datetime(value[1])
                    else:
                        raise AnalysisError("The 'between' filter is supported only for numeric or date columns.")
                except (TypeError, ValueError) as exc:
                    raise AnalysisError("The 'between' filter bounds are invalid for the selected column.") from exc
                if lower > upper:
                    raise AnalysisError("The lower 'between' bound must not exceed the upper bound.")
                mask = comparable.between(lower, upper)
            else:
                if kind == "numeric":
                    try: right = float(value)
                    except (TypeError, ValueError): raise AnalysisError(f"Filter value for numeric column {col!r} must be numeric.")
                elif kind == "datetime":
                    try: right = pd.to_datetime(value, errors="raise")
                    except Exception as exc: raise AnalysisError(f"Filter value for date column {col!r} must be a valid date.") from exc
                else:
                    right = str(value)
                mask = {"gt": comparable.gt, "gte": comparable.ge, "lt": comparable.lt, "lte": comparable.le}[op](right)
        elif op == "contains":
            mask = series.astype("string").str.contains(str(value), case=False, na=False, regex=False)
        elif op == "in":
            if not isinstance(value, list):
                raise AnalysisError("The 'in' filter requires a list value.")
            mask = series.astype(str).isin([str(v) for v in value])
        else:
            raise AnalysisError(f"Unsupported filter operator: {op}")
        frame = frame.loc[mask.fillna(False)]
    return frame


def _quality_summary(frame):
    cells = max(1, frame.shape[0] * frame.shape[1])
    missing = int(frame.isna().sum().sum())
    stable = frame.copy()
    for column in stable.columns:
        if stable[column].dtype == "object":
            stable[column] = stable[column].map(_stable_group_value)
    duplicates = int(stable.duplicated().sum())
    missing_by_column = {str(c): int(frame[c].isna().sum()) for c in frame.columns if frame[c].isna().any()}
    unique_counts = {c: int(stable[c].nunique(dropna=True)) for c in stable.columns}
    constant_columns = [str(c) for c in frame if unique_counts[c] <= 1]
    empty_columns = [str(c) for c in frame if frame[c].isna().all()]
    high_cardinality = [str(c) for c in frame if unique_counts[c] > 20 and unique_counts[c] / max(1, frame[c].notna().sum()) > .9]
    non_finite_by_column = {}
    for c in frame.columns:
        if pd.api.types.is_numeric_dtype(frame[c]):
            values = pd.to_numeric(frame[c], errors="coerce")
            count = int(np.isinf(values.to_numpy(dtype=float, na_value=np.nan)).sum())
            if count:
                non_finite_by_column[str(c)] = count
    whitespace_values = {}
    for c in frame.select_dtypes(include=["object", "string"]).columns:
        values = frame[c].dropna().astype(str)
        count = int((values != values.str.strip()).sum())
        if count: whitespace_values[str(c)] = count
    return {"rows": int(len(frame)), "columns": int(frame.shape[1]), "missing_cells": missing, "missing_percent": round(100*missing/cells, 3), "missing_by_column": missing_by_column, "duplicate_rows": duplicates, "duplicate_percent": round(100*duplicates/max(1,len(frame)),3), "constant_columns": constant_columns, "empty_columns": empty_columns, "high_cardinality_columns": high_cardinality, "non_finite_cells": int(sum(non_finite_by_column.values())), "non_finite_by_column": non_finite_by_column, "whitespace_inconsistent_values": whitespace_values}


def _descriptive(
    frame,
    numeric_cols,
    categorical_cols,
    text_cols,
    metrics,
    source_missing_counts=None,
    non_finite_counts=None,
    invalid_counts=None,
):
    """Summarise finite numeric values while keeping exclusion reasons distinct.

    ``missing_count`` retains its established meaning: source null values in
    the analysed rows. Infinite values and non-null values that could not be
    parsed as numbers are reported separately. ``non_missing_count`` counts
    the finite observations actually used by the numeric statistics.
    """
    source_missing_counts = source_missing_counts or {}
    non_finite_counts = non_finite_counts or {}
    invalid_counts = invalid_counts or {}
    numeric = {}
    for col in numeric_cols:
        s = pd.to_numeric(frame[col], errors="coerce").dropna()
        values = {}
        for metric in metrics:
            if metric == "count": value = int(s.count())
            elif metric == "sum": value = _finite(s.sum())
            elif metric == "mean": value = _finite(s.mean())
            elif metric == "median": value = _finite(s.median())
            elif metric == "mode": value = _finite(s.mode().iloc[0]) if not s.mode().empty else None
            elif metric == "minimum": value = _finite(s.min())
            elif metric == "maximum": value = _finite(s.max())
            elif metric == "standard_deviation": value = _finite(s.std())
            elif metric == "variance": value = _finite(s.var())
            elif metric == "distinct_count": value = int(s.nunique())
            else: continue
            values[metric] = value
        ci_low = ci_high = None
        if len(s) >= 2:
            sem = stats.sem(s)
            margin = stats.t.ppf(.975, len(s)-1) * sem if np.isfinite(sem) else np.nan
            ci_low, ci_high = _finite(s.mean()-margin), _finite(s.mean()+margin)
        values.update({
            "non_missing_count": int(s.count()),
            "missing_count": int(source_missing_counts.get(col, frame[col].isna().sum())),
            "non_finite_count": int(non_finite_counts.get(col, 0)),
            "invalid_count": int(invalid_counts.get(col, 0)),
            "q1": _finite(s.quantile(.25)),
            "q3": _finite(s.quantile(.75)),
            "skewness": _finite(s.skew()),
            "kurtosis": _finite(s.kurt()),
            "mean_ci_95": [ci_low, ci_high],
        })
        numeric[col] = values
    categorical = {}
    for col in categorical_cols + text_cols:
        counts = frame[col].astype("string").value_counts(dropna=False).head(20)
        categorical[col] = {"unique_count": int(frame[col].nunique(dropna=True)), "top_values": [{"value": "(Missing)" if pd.isna(k) else str(k), "count": int(v), "percent": round(100*int(v)/max(1,len(frame)),3)} for k,v in counts.items()]}
    return {"numeric": numeric, "categorical": categorical}


def _distributions(frame, numeric_cols, categorical_cols):
    result = {"numeric": {}, "categorical": {}}
    for col in numeric_cols:
        s = pd.to_numeric(frame[col], errors="coerce").dropna()
        if len(s):
            bins = min(20, max(5, int(np.sqrt(len(s)))))
            hist, edges = np.histogram(s, bins=bins)
            result["numeric"][col] = {"histogram": [{"start": _finite(edges[i]), "end": _finite(edges[i+1]), "count": int(hist[i])} for i in range(len(hist))], "minimum": _finite(s.min()), "maximum": _finite(s.max())}
    for col in categorical_cols:
        counts = frame[col].astype("string").fillna("(Missing)").value_counts().head(30)
        result["categorical"][col] = [{"category": str(k), "count": int(v)} for k,v in counts.items()]
    return result


def _benjamini_hochberg_adjust(p_values):
    """Return BH-adjusted p-values, preserving positions and invalid entries.

    Only finite p-values in [0, 1] enter the testing family. Missing, invalid,
    and non-finite values remain ``None`` and do not inflate its size.
    """
    raw_values = list(p_values)
    adjusted = [None] * len(raw_values)
    valid = []
    for index, value in enumerate(raw_values):
        try:
            numeric_value = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(numeric_value) and 0.0 <= numeric_value <= 1.0:
            valid.append((index, numeric_value))

    if not valid:
        return adjusted

    ordered = sorted(valid, key=lambda item: (item[1], item[0]))
    family_size = len(ordered)
    running_minimum = 1.0
    for rank in range(family_size, 0, -1):
        index, p_value = ordered[rank - 1]
        running_minimum = min(running_minimum, p_value * family_size / rank)
        adjusted[index] = min(1.0, max(0.0, running_minimum))
    return adjusted


# SciPy cautions that its default Spearman p-value is accurate only for
# very large samples (n > 500). Pearson's default p-value uses its exact
# beta-distribution null under the independent-normality assumptions.
SPEARMAN_INFERENCE_MIN_SAMPLE_SIZE = 501


def _correlations(frame, numeric_cols):
    adjustment_metadata = {
        "method": "Benjamini-Hochberg",
        "family_definition": (
            "One family containing every valid Pearson and Spearman correlation "
            "p-value across eligible numeric-column pairs reported in this run. "
            "The two correlation methods are adjusted together. Spearman p-values "
            "are suppressed below 501 pairwise-complete observations; Pearson p-values "
            "are retained from n >= 3 under their stated distributional assumptions."
        ),
        "alpha": 0.05,
        "minimum_sample_size_for_inference": {"pearson": 3, "spearman": SPEARMAN_INFERENCE_MIN_SAMPLE_SIZE},
        "inference_method": (
            "Pearson exact beta-null p-value under independent-normality assumptions "
            "for n >= 3; SciPy Spearman p-value only for n > 500."
        ),
        "total_tests": 0,
        "pearson_tests": 0,
        "spearman_tests": 0,
        "suppressed_pairs": 0,
    }
    if len(numeric_cols) < 2:
        return {
            "pearson": {}, "spearman": {}, "pairs": [],
            "omitted_columns": numeric_cols[30:],
            "adjustment": adjustment_metadata,
        }

    used_cols = numeric_cols[:30]
    numeric = frame[used_cols].apply(pd.to_numeric, errors="coerce").replace([np.inf, -np.inf], np.nan)
    pearson = numeric.corr(method="pearson").replace({np.nan: None})
    # Build Spearman coefficients from pairwise-complete average ranks. This
    # avoids relying on pandas' internal scipy.stats.spearmanr call and ensures
    # each pair is ranked only after rows missing either value are removed.
    # The SciPy spearmanr call below is reserved for eligible p-value inference.
    spearman = pd.DataFrame(index=used_cols, columns=used_cols, dtype=object)
    for column in used_cols:
        spearman.loc[column, column] = (
            1.0 if numeric[column].nunique(dropna=True) > 1 else None
        )

    pairs = []
    for i, a in enumerate(used_cols):
        for b in used_cols[i+1:]:
            pair = numeric[[a, b]].dropna()
            if len(pair) < 3 or pair[a].nunique() < 2 or pair[b].nunique() < 2:
                spearman.loc[a, b] = None
                spearman.loc[b, a] = None
                continue

            sample_size = int(len(pair))
            # Coefficients remain useful as descriptive measures at smaller n.
            # Average ranks correctly handle tied observations.
            pearson_r = _finite(pair[a].corr(pair[b], method="pearson"))
            ranked_a = pair[a].rank(method="average")
            ranked_b = pair[b].rank(method="average")
            spearman_rho = _finite(ranked_a.corr(ranked_b, method="pearson"))
            spearman.loc[a, b] = spearman_rho
            spearman.loc[b, a] = spearman_rho

            _, pearson_p_value = stats.pearsonr(pair[a], pair[b])
            pearson_p = _finite(pearson_p_value)
            if sample_size >= SPEARMAN_INFERENCE_MIN_SAMPLE_SIZE:
                _, spearman_p_value = stats.spearmanr(pair[a], pair[b])
                spearman_p = _finite(spearman_p_value)
                inference_status = "pearson_and_spearman_p_values_available"
                p_value_method = (
                    "Pearson exact beta-null test under independent-normality assumptions; "
                    "SciPy Spearman large-sample test"
                )
                suppression_reason = None
            else:
                spearman_p = None
                inference_status = "pearson_available_spearman_suppressed"
                p_value_method = "Pearson exact beta-null test under independent-normality assumptions"
                suppression_reason = (
                    "Spearman p-value is suppressed because the pair has fewer than "
                    "501 pairwise-complete observations; SciPy documents its default "
                    "approximation as accurate only for n > 500. "
                    "The Pearson p-value is retained under its distributional assumptions."
                )
                adjustment_metadata["suppressed_pairs"] += 1

            pairs.append({
                "column_a": a,
                "column_b": b,
                "pearson_r": pearson_r,
                "pearson_p": pearson_p,
                "pearson_p_bh_adjusted": None,
                "spearman_rho": spearman_rho,
                "spearman_p": spearman_p,
                "spearman_p_bh_adjusted": None,
                "sample_size": sample_size,
                "inference_status": inference_status,
                "p_value_method": p_value_method,
                "p_value_suppression_reason": suppression_reason,
            })

    spearman = spearman.replace({np.nan: None})
    pairs.sort(key=lambda x: abs(x["pearson_r"] or 0), reverse=True)

    # Adjust all available Pearson and Spearman p-values together.
    # Suppressed/invalid p-values remain None and do not enter the BH family.
    raw_family = (
        [item["pearson_p"] for item in pairs]
        + [item["spearman_p"] for item in pairs]
    )
    adjusted_family = _benjamini_hochberg_adjust(raw_family)
    pair_count = len(pairs)
    for index, item in enumerate(pairs):
        item["pearson_p_bh_adjusted"] = adjusted_family[index]
        item["spearman_p_bh_adjusted"] = adjusted_family[pair_count + index]

    adjustment_metadata.update({
        "total_tests": sum(value is not None for value in adjusted_family),
        "pearson_tests": sum(value is not None for value in adjusted_family[:pair_count]),
        "spearman_tests": sum(value is not None for value in adjusted_family[pair_count:]),
    })
    return {
        "pearson": _matrix_dict(pearson),
        "spearman": _matrix_dict(spearman),
        "pairs": pairs,
        "omitted_columns": numeric_cols[30:],
        "adjustment": adjustment_metadata,
    }


def _matrix_dict(frame):
    return {str(i): {str(j): _finite(frame.loc[i,j]) for j in frame.columns} for i in frame.index}


def _stable_group_value(value):
    if isinstance(value, (dict, list, tuple)):
        import json
        return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return value


def _group_analysis(frame, group_by, numeric_cols, metrics):
    """Return complete grouped summaries for one or more dimensions.

    Results are deliberately rejected when they exceed the documented output
    bound; silently truncating groups would make totals and findings misleading.
    """
    if not group_by or not numeric_cols:
        return []

    group_columns = list(dict.fromkeys(group_by))
    stable_columns = {}
    for index, column in enumerate(group_columns):
        stable = frame[column].map(_stable_group_value)
        distinct = int(stable.nunique(dropna=False))
        if distinct > 200:
            raise AnalysisError(
                f"Grouping column {column!r} has more than 200 distinct values. "
                "Select a lower-cardinality dimension or apply a filter."
            )
        stable_columns[f"__dataforge_group_{index}"] = stable

    grouped_frame = pd.DataFrame(stable_columns, index=frame.index)
    grouped_frame["__dataforge_row"] = np.arange(len(frame))
    grouping_keys = list(stable_columns)
    grouped = grouped_frame.groupby(
        grouping_keys[0] if len(grouping_keys) == 1 else grouping_keys,
        dropna=False,
        observed=True,
        sort=True,
    )
    group_count = int(grouped.ngroups)
    allowed_metrics = [
        metric for metric in metrics
        if metric in {"count", "sum", "mean", "median", "minimum", "maximum", "standard_deviation"}
    ]
    expected_rows = group_count * len(numeric_cols)
    if expected_rows > 2000:
        raise AnalysisError(
            f"The selected grouping dimensions produce {expected_rows:,} result rows, "
            "exceeding the 2,000-row analysis limit. Add filters or use fewer grouping dimensions. "
            "No groups were silently omitted."
        )

    rows = []
    for key, row_indexes in grouped["__dataforge_row"]:
        key_values = key if isinstance(key, tuple) else (key,)
        group_values = {
            column: ("(Missing)" if pd.isna(value) else str(value))
            for column, value in zip(group_columns, key_values)
        }
        selected_rows = frame.iloc[row_indexes.to_numpy()]
        for measure in numeric_cols:
            values = pd.to_numeric(selected_rows[measure], errors="coerce")
            values = values.replace([np.inf, -np.inf], np.nan).dropna()
            item = {
                "group_columns": group_columns,
                "group_values": group_values,
                "measure": measure,
                "valid_count": int(values.count()),
            }
            # Preserve the original single-dimension schema for existing clients.
            if len(group_columns) == 1:
                item["group_column"] = group_columns[0]
                item["group_value"] = group_values[group_columns[0]]
            for metric in allowed_metrics:
                if metric == "count":
                    value = int(values.count())
                elif metric == "sum":
                    value = _finite(values.sum()) if not values.empty else None
                elif metric == "mean":
                    value = _finite(values.mean())
                elif metric == "median":
                    value = _finite(values.median())
                elif metric == "minimum":
                    value = _finite(values.min())
                elif metric == "maximum":
                    value = _finite(values.max())
                else:
                    value = _finite(values.std())
                item[metric] = value
            rows.append(item)
    return rows


def _outlier_analysis(frame, numeric_cols):
    output = []
    for col in numeric_cols:
        s = pd.to_numeric(frame[col], errors="coerce").replace([np.inf, -np.inf], np.nan)
        valid = s.dropna()
        if len(valid) < 4:
            continue
        q1, q3 = valid.quantile([.25,.75])
        iqr = q3-q1
        lower, upper = q1-1.5*iqr, q3+1.5*iqr
        mask = (s < lower) | (s > upper)
        count = int(mask.sum())
        std = valid.std(ddof=1)
        z_count = int(((s - valid.mean()).abs() > 3 * std).sum()) if std and np.isfinite(std) else 0
        output.append({"column": col, "method": "IQR 1.5x", "lower_bound": _finite(lower), "upper_bound": _finite(upper), "outlier_count": count, "outlier_percent": round(100*count/max(1,int(s.notna().sum())),3), "zscore_threshold": 3, "zscore_outlier_count": z_count, "sample_values": [_finite(v) for v in s[mask].head(20).tolist()]})
    return output


def _shapiro_diagnostic(values, label):
    """Return a bounded, deterministic Shapiro-Wilk diagnostic for one sample."""
    sample = np.asarray(values, dtype=float)
    sample = sample[np.isfinite(sample)]
    if len(sample) < 3:
        return {
            "group": str(label), "sample_size": int(len(sample)),
            "status": "not_run_sample_too_small", "p_value": None,
        }
    if np.unique(sample).size < 2:
        return {
            "group": str(label), "sample_size": int(len(sample)),
            "status": "not_applicable_constant_values", "p_value": None,
            "note": "A normality test is not informative for a constant-valued group.",
        }
    sampled = len(sample) > 5000
    if sampled:
        rng = np.random.default_rng(42)
        sample = rng.choice(sample, size=5000, replace=False)
    try:
        statistic, p_value = stats.shapiro(sample)
        return {
            "group": str(label), "sample_size": int(len(sample)),
            "status": "sampled_5000" if sampled else "calculated",
            "statistic": _finite(statistic), "p_value": _finite(p_value),
            "interpretation": (
                "Evidence of non-normality at the 0.05 level; this diagnostic is sample-size sensitive."
                if np.isfinite(p_value) and p_value < 0.05
                else "No evidence of non-normality at the 0.05 level; this does not prove normality."
            ),
        }
    except (ValueError, FloatingPointError) as exc:
        return {
            "group": str(label), "sample_size": int(len(sample)),
            "status": "not_calculated", "p_value": None,
            "note": str(exc),
        }


def _monte_carlo_chi_square(table, simulations=9999, random_state=42, batch_size=500):
    """Estimate a fixed-margin chi-square p-value for an r×c contingency table."""
    observed = np.asarray(table, dtype=np.int64)
    row_totals = observed.sum(axis=1)
    column_totals = observed.sum(axis=0)
    total = int(observed.sum())
    expected = np.outer(row_totals, column_totals) / total
    observed_statistic = float(np.sum((observed - expected) ** 2 / expected))
    rng = np.random.default_rng(random_state)
    extreme = 0
    completed = 0
    while completed < simulations:
        count = min(batch_size, simulations - completed)
        generated = stats.random_table.rvs(
            row_totals, column_totals, size=count, random_state=rng,
        )
        generated = np.asarray(generated, dtype=float)
        simulated_statistics = np.sum(
            (generated - expected) ** 2 / expected, axis=(1, 2),
        )
        extreme += int(np.count_nonzero(simulated_statistics >= observed_statistic - 1e-12))
        completed += count
    # The plus-one correction prevents a zero Monte Carlo p-value.
    p_value = (extreme + 1) / (simulations + 1)
    standard_error = math.sqrt(p_value * (1 - p_value) / (simulations + 1))
    return observed_statistic, p_value, standard_error


def _statistical_tests(frame, numeric_cols, categorical_cols):
    tests = []
    p_values = []
    common_review = [
        "Independence cannot be established from column values; verify that rows are independent observations and that repeated measures or clustered sampling are not present.",
        "Sampling design, population representativeness, and selection bias cannot be inferred from the uploaded table.",
        "P-values are exploratory evidence and do not establish causation or practical importance.",
    ]

    for num in numeric_cols[:20]:
        values = pd.to_numeric(frame[num], errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
        if len(values) >= 8 and values.nunique() > 2:
            sample = values.sample(n=min(len(values), 5000), random_state=42) if len(values) > 5000 else values
            statistic, p_value = stats.normaltest(sample)
            row = {
                "method": "D'Agostino-Pearson normality test", "numeric_column": num,
                "statistic": _finite(statistic), "p_value": _finite(p_value),
                "sample_size": int(len(sample)),
                "assumptions": [
                    "The test is intended for continuous observations.",
                    "Large samples can detect practically small deviations from normality.",
                ],
                "reliability_status": "exploratory_diagnostic",
                "assumption_review": common_review + [
                    "Normality is assessed on the observed marginal distribution; this does not validate the distribution within every comparison group."
                ],
            }
            tests.append(row)
            p_values.append(p_value)

    for cat in categorical_cols[:10]:
        if frame[cat].nunique(dropna=True) > 20:
            continue
        for num in numeric_cols[:20]:
            subset = frame[[cat, num]].copy()
            subset[num] = pd.to_numeric(subset[num], errors="coerce").replace([np.inf, -np.inf], np.nan)
            subset = subset.dropna()
            grouped = list(subset.groupby(cat, observed=True, sort=True)[num])
            groups = [(str(label), values.to_numpy(dtype=float)) for label, values in grouped if len(values) >= 2]
            if len(groups) < 2:
                continue
            group_labels = [label for label, _ in groups]
            group_values = [values for _, values in groups]
            group_normality = [_shapiro_diagnostic(values, label) for label, values in groups]
            distribution_warning = any(
                item.get("p_value") is not None and item["p_value"] < 0.05
                for item in group_normality
            )

            if len(groups) == 2:
                method = "Welch independent-samples t-test"
                n1, n2 = len(group_values[0]), len(group_values[1])
                m1, m2 = np.mean(group_values[0]), np.mean(group_values[1])
                v1, v2 = np.var(group_values[0], ddof=1), np.var(group_values[1], ddof=1)
                standard_error = np.sqrt(v1 / n1 + v2 / n2)
                degenerate_variance = not np.isfinite(standard_error) or np.isclose(standard_error, 0.0)
                if degenerate_variance:
                    statistic, p_value = None, None
                    degrees_freedom = None
                    margin = None
                    effect = None
                else:
                    statistic, p_value = stats.ttest_ind(group_values[0], group_values[1], equal_var=False)
                    degrees_freedom = (v1 / n1 + v2 / n2) ** 2 / max(
                        1e-15,
                        ((v1 / n1) ** 2 / (n1 - 1)) + ((v2 / n2) ** 2 / (n2 - 1)),
                    )
                    margin = stats.t.ppf(0.975, degrees_freedom) * standard_error
                    pooled = np.sqrt(((n1 - 1) * v1 + (n2 - 1) * v2) / max(1, n1 + n2 - 2))
                    effect = (m1 - m2) / pooled if pooled > 0 else None
                extra = {
                    "mean_difference": _finite(m1 - m2),
                    "mean_difference_ci_95": [
                        _finite((m1 - m2) - margin) if margin is not None else None,
                        _finite((m1 - m2) + margin) if margin is not None else None,
                    ],
                    "cohens_d": _finite(effect),
                    "group_normality_diagnostics": group_normality,
                    "distribution_warning": (
                        "Welch's test is not estimable because both groups have zero or numerically negligible within-group variance. No p-value is reported."
                        if degenerate_variance else (
                            "At least one group has a Shapiro-Wilk diagnostic p-value below 0.05. Treat the Welch result cautiously; the diagnostic is not a definitive assumption test."
                            if distribution_warning else None
                        )
                    ),
                    "test_status": "not_estimable_degenerate_variance" if degenerate_variance else "calculated",
                }
                assumptions = [
                    "Welch's test does not assume equal group variances.",
                    "Observations are assumed independent; this must be checked from the sampling design.",
                    "The mean-based inference can be sensitive to severe skewness and influential outliers, especially in small samples.",
                ]
            else:
                combined_values = np.concatenate(group_values)
                if np.unique(combined_values).size < 2:
                    statistic, p_value = 0.0, 1.0
                else:
                    statistic, p_value = stats.kruskal(*group_values, nan_policy="omit")
                method = "Kruskal-Wallis H-test (exploratory)"
                total_n = int(sum(len(values) for values in group_values))
                epsilon_squared = max(0.0, (float(statistic) - len(groups) + 1) / max(1, total_n - len(groups)))
                extra = {
                    "epsilon_squared": _finite(epsilon_squared),
                    "group_normality_diagnostics": group_normality,
                    "distribution_warning": (
                        "At least one group has a Shapiro-Wilk diagnostic p-value below 0.05. Review group distributions and interpret rank-based results cautiously."
                        if distribution_warning else None
                    ),
                }
                assumptions = [
                    "The test compares independent groups using ranks; independence is not verifiable from the table.",
                    "A location-shift interpretation additionally assumes similarly shaped group distributions.",
                    "Ties and very small group sizes can affect the approximation.",
                ]
            row = {
                "method": method, "numeric_column": num, "group_column": cat,
                "statistic": _finite(statistic), "p_value": _finite(p_value),
                "sample_size": int(sum(len(values) for values in group_values)),
                "group_count": len(groups), "group_labels": group_labels,
                "assumptions": assumptions,
                "assumption_review": common_review + assumptions,
                "reliability_status": (
                    "not_estimable_degenerate_variance"
                    if extra.get("test_status") == "not_estimable_degenerate_variance"
                    else "exploratory_assumptions_unverified"
                ),
                **extra,
            }
            tests.append(row)
            p_values.append(p_value)

    categorical = categorical_cols[:10]
    for i, a in enumerate(categorical):
        for b in categorical[i + 1:]:
            subset = frame[[a, b]].dropna()
            if subset[a].nunique() > 20 or subset[b].nunique() > 20 or len(subset) < 5:
                continue
            table = pd.crosstab(subset[a], subset[b])
            if table.shape[0] < 2 or table.shape[1] < 2:
                continue
            observed = table.to_numpy(dtype=np.int64)
            chi2, asymptotic_p, dof, expected = stats.chi2_contingency(table, correction=False)
            denominator = len(subset) * min(table.shape[0] - 1, table.shape[1] - 1)
            cramers_v = np.sqrt(chi2 / denominator) if denominator > 0 else None
            minimum_expected = float(expected.min())
            reliability_warning = None
            extra = {}
            if minimum_expected < 5 and table.shape == (2, 2):
                fisher = stats.fisher_exact(observed, alternative="two-sided")
                method = "Fisher exact test (2×2)"
                statistic = _finite(fisher.statistic)
                p_value = _finite(fisher.pvalue)
                test_statistic_type = "odds_ratio"
                extra = {"odds_ratio": _finite(fisher.statistic)}
                reliability_status = "exact_fisher"
                reliability_warning = (
                    "Sparse 2×2 table: the p-value uses Fisher's exact test, not the asymptotic chi-square approximation. "
                    "The odds ratio may be infinite when a cell is zero. Independence and sampling-design assumptions remain unverified."
                )
            elif minimum_expected < 5:
                statistic, p_value, monte_carlo_se = _monte_carlo_chi_square(
                    observed, simulations=9999, random_state=42 + i * 101 + categorical.index(b),
                )
                method = "Monte Carlo chi-square test (fixed margins)"
                test_statistic_type = "pearson_chi_square"
                reliability_status = "monte_carlo_fixed_margins"
                reliability_warning = (
                    "Sparse table: the p-value is estimated by fixed-margin Monte Carlo sampling (9,999 tables), "
                    "not the asymptotic chi-square approximation. Review the Monte Carlo error and the independence assumption."
                )
                extra = {
                    "monte_carlo_simulations": 9999,
                    "monte_carlo_standard_error": _finite(monte_carlo_se),
                }
            else:
                method = "Chi-square test of independence"
                statistic = _finite(chi2)
                p_value = _finite(asymptotic_p)
                test_statistic_type = "pearson_chi_square"
                reliability_status = "asymptotic_expected_counts_ok"
            row = {
                "method": method, "column_a": a, "column_b": b,
                "statistic": _finite(statistic), "test_statistic_type": test_statistic_type,
                "p_value": _finite(p_value), "degrees_of_freedom": int(dof),
                "sample_size": int(table.to_numpy().sum()),
                "minimum_expected_frequency": _finite(minimum_expected),
                "cramers_v": _finite(cramers_v),
                "assumptions": [
                    "Rows are assumed to represent independent observations; this cannot be verified from the table.",
                    "The contingency table excludes rows missing either tested category.",
                ],
                "assumption_review": common_review,
                "reliability_status": reliability_status,
                **extra,
            }
            if reliability_warning:
                row["reliability_warning"] = reliability_warning
            tests.append(row)
            p_values.append(p_value)

    adjusted = _benjamini_hochberg_adjust(p_values)

    for index, row in enumerate(tests):
        adjusted_p = _finite(adjusted[index])
        row["p_value_bh_adjusted"] = adjusted_p
        if row.get("reliability_warning"):
            row["interpretation"] = (
                "Exploratory result: a Fisher exact or Monte Carlo p-value was used for sparse expected counts. "
                "Independence and sampling-design assumptions still require external verification."
            )
        elif row.get("reliability_status") == "exploratory_diagnostic":
            row["interpretation"] = (
                "Normality diagnostic only. Review the distribution and sample size; this result does not establish whether a downstream analysis is valid."
            )
        elif row.get("reliability_status") == "not_estimable_degenerate_variance":
            row["interpretation"] = (
                "No inferential p-value is reported because the within-group variance is zero or numerically negligible; inspect the observed values and sample design."
            )
        elif adjusted_p is not None and adjusted_p < 0.05:
            row["interpretation"] = (
                "BH-adjusted p-value is below 0.05. This is exploratory statistical evidence conditional on the stated assumptions; "
                "independence and sampling design are not verified, and the result is not causal."
            )
        else:
            row["interpretation"] = (
                "No statistically significant result at the 0.05 level after BH adjustment, or insufficient data. "
                "A non-significant result does not establish equivalence or absence of an effect."
            )
    return tests

def _date_analysis(frame, datetime_cols, numeric_cols, granularity="monthly", max_periods=10000):
    """Aggregate observed history and explicitly materialise calendar gaps.

    A missing calendar period is emitted with sum=0 and count=0, plus is_gap=True.
    A period containing source rows but no valid measure is kept null instead of
    being misrepresented as a zero-activity period.
    """
    results = []
    period_map = {"daily": "D", "weekly": "W", "monthly": "M", "quarterly": "Q", "yearly": "Y"}
    frequency = period_map.get(granularity, "M")
    for date_col in datetime_cols:
        dates = pd.to_datetime(frame[date_col], errors="coerce", format="mixed")
        valid = dates.notna()
        if valid.sum() < 2:
            continue
        date_periods = dates.loc[valid].dt.to_period(frequency)
        first_period, last_period = date_periods.min(), date_periods.max()
        complete_periods = pd.period_range(first_period, last_period, freq=frequency)
        if len(complete_periods) > max_periods:
            raise AnalysisError(
                f"Historical analysis for {date_col!r} spans {len(complete_periods):,} {granularity} periods, "
                f"exceeding the {max_periods:,}-period safety limit. Use a coarser date granularity or filter the date range."
            )
        source_row_counts = date_periods.value_counts().reindex(complete_periods, fill_value=0)
        for num in numeric_cols[:6]:
            values = pd.to_numeric(frame.loc[valid, num], errors="coerce").replace([np.inf, -np.inf], np.nan)
            period_frame = pd.DataFrame({"period": date_periods, "measure": values.to_numpy()}, index=date_periods.index)
            observed = period_frame.dropna(subset=["measure"]).groupby("period", observed=True)["measure"].agg(
                count="count", sum=lambda series: series.sum(min_count=1), mean="mean",
            ).reindex(complete_periods)
            records = []
            for period in complete_periods:
                source_count = int(source_row_counts.loc[period])
                is_gap = source_count == 0
                if is_gap:
                    count, total, mean = 0, 0.0, None
                    period_status = "no_source_rows_zero_filled"
                else:
                    observed_row = observed.loc[period] if period in observed.index else None
                    if observed_row is None or pd.isna(observed_row["count"]) or int(observed_row["count"]) == 0:
                        count, total, mean = 0, None, None
                        period_status = "source_rows_without_valid_measure"
                    else:
                        count = int(observed_row["count"])
                        total = _finite(observed_row["sum"])
                        mean = _finite(observed_row["mean"])
                        period_status = "observed"
                records.append({
                    "period": str(period),
                    "count": count,
                    "sum": total,
                    "mean": mean,
                    "source_row_count": source_count,
                    "is_gap": bool(is_gap),
                    "period_status": period_status,
                })
            for index, record in enumerate(records):
                previous_record = records[index - 1] if index else None
                previous = previous_record.get("sum") if previous_record else None
                if previous_record is None:
                    comparison_status = "first_period"
                elif record["is_gap"]:
                    comparison_status = "current_period_has_no_source_rows"
                elif previous_record["is_gap"]:
                    comparison_status = "previous_calendar_period_has_no_source_rows"
                elif record["sum"] is None:
                    comparison_status = "current_period_has_no_valid_measure"
                elif previous is None:
                    comparison_status = "previous_period_has_no_valid_measure"
                else:
                    comparison_status = "adjacent_observed_periods"
                comparable = comparison_status == "adjacent_observed_periods"
                record["change_from_previous"] = _finite(record["sum"] - previous) if comparable else None
                record["change_percent"] = (
                    _finite((record["sum"] - previous) / previous * 100)
                    if comparable and previous != 0 else None
                )
                record["comparison_status"] = comparison_status
            gap_count = sum(record["is_gap"] for record in records)
            results.append({
                "date_column": date_col,
                "measure": num,
                "granularity": granularity,
                "periods": records,
                "period_count": len(records),
                "gap_period_count": int(gap_count),
                "gap_treatment": (
                    "Calendar periods with no source rows are explicitly represented with count=0 and sum=0, "
                    "and marked is_gap=true. This represents an absence of records, not proof of zero real-world activity. "
                    "Periods with source rows but no valid numeric measure remain null."
                ),
            })
    return results

def _build_findings(frame, descriptive, correlations, groups, outliers, tests, dates, quality):
    findings = []
    if quality:
        if quality.get("non_finite_cells", 0):
            findings.append(_finding("data_quality", "Non-finite numeric values detected", f"{quality['non_finite_cells']:,} positive or negative infinite numeric values were found across the source dataset. These values are excluded from selected numeric calculations.", {"non_finite_cells": quality["non_finite_cells"], "by_column": quality.get("non_finite_by_column", {})}, len(frame)))
        if quality["missing_cells"]:
            findings.append(_finding("data_quality", "Missing values detected", f"{quality['missing_cells']:,} cells ({quality['missing_percent']:.2f}% of the dataset) are missing.", {"missing_cells": quality["missing_cells"], "missing_percent": quality["missing_percent"]}, len(frame)))
        if quality["duplicate_rows"]:
            findings.append(_finding("data_quality", "Exact duplicate rows detected", f"{quality['duplicate_rows']:,} exact duplicate rows were found ({quality['duplicate_percent']:.2f}% of source rows).", {"duplicate_rows": quality["duplicate_rows"], "duplicate_percent": quality["duplicate_percent"]}, len(frame)))
    for col, values in descriptive.get("numeric", {}).items():
        mean = values.get("mean")
        median = values.get("median")
        if mean is not None and median is not None and values.get("non_missing_count",0) >= 3:
            diff = abs(mean-median) / max(abs(median), 1e-12)
            if diff >= .25:
                findings.append(_finding("distribution", f"Mean and median differ for {col}", f"The mean ({mean:,.4g}) and median ({median:,.4g}) differ materially relative to the median; the distribution may be skewed or influenced by extreme values.", {"column": col, "mean": mean, "median": median, "relative_difference": round(diff,4)}, values["non_missing_count"]))
    for col, data in descriptive.get("categorical", {}).items():
        top = data.get("top_values", [])
        if top:
            item = top[0]
            share = item["percent"]
            findings.append(_finding("category", f"Most frequent value in {col}", f"{item['value']} is the most frequent value in {col}, representing {share:.1f}% of rows.", {"column": col, **item}, len(frame)))
    for pair in correlations.get("pairs", [])[:5]:
        r = pair["pearson_r"]
        if r is not None and abs(r) >= .5:
            strength = "strong" if abs(r) >= .7 else "moderate"
            direction = "positive" if r > 0 else "negative"
            findings.append(_finding("relationship", f"{strength.title()} {direction} association: {pair['column_a']} and {pair['column_b']}", f"{pair['column_a']} and {pair['column_b']} have a {strength} {direction} Pearson correlation (r={r:.3f}, n={pair['sample_size']}). This is an association, not evidence of causation.", pair, pair["sample_size"]))
    for item in outliers:
        if item["outlier_count"]:
            findings.append(_finding("outlier", f"Potential outliers in {item['column']}", f"{item['outlier_count']} observations ({item['outlier_percent']:.2f}% of non-missing values) fall outside the IQR review bounds for {item['column']}. These records require contextual review.", item, len(frame)))
    for item in tests:
        if item.get("p_value_bh_adjusted") is not None and item["p_value_bh_adjusted"] < .05:
            if "normality" in item["method"].lower():
                title = f"Distribution differs from normality: {item.get('numeric_column')}"
                description = f"{item['method']} returned BH-adjusted p={item['p_value_bh_adjusted']:.4g}; this indicates evidence of a departure from normality, not a group difference."
            else:
                title = f"Statistical difference or association: {item.get('numeric_column', item.get('column_a'))}"
                reliability_note = item.get("reliability_warning") or "Independence and sampling design cannot be verified from the uploaded table."
                description = f"{item['method']} returned BH-adjusted p={item['p_value_bh_adjusted']:.4g}. Treat this as exploratory evidence; review assumptions and effect size. {reliability_note}"
            findings.append(_finding("statistical_test", title, description, item, item["sample_size"]))
    grouped_totals = {}
    for item in groups:
        if item.get("sum") is not None:
            dimensions = tuple(item.get("group_columns", [item.get("group_column")]))
            grouped_totals.setdefault((dimensions, item["measure"]), []).append(item)
    for (dimensions, measure), relevant in grouped_totals.items():
        maximum = max(row["sum"] for row in relevant)
        for item in relevant:
            if item["sum"] == maximum:
                labels = item.get("group_values") or {dimensions[0]: item.get("group_value")}
                group_label = ", ".join(f"{column}={value}" for column, value in labels.items())
                findings.append(_finding(
                    "group_comparison",
                    f"Highest {measure} total by {', '.join(dimensions)}",
                    f"{group_label} has the highest {measure} total among the analysed groups.",
                    item,
                    item["valid_count"],
                ))
    for item in dates:
        periods = item.get("periods", [])
        if len(periods) >= 2:
            first, last = periods[0], periods[-1]
            if first.get("sum") is not None and last.get("sum") is not None:
                findings.append(_finding("historical", f"Historical summary for {item['measure']}", f"The analysed period total for {item['measure']} was {first['sum']:,.4g} in {first['period']} and {last['sum']:,.4g} in {last['period']}. This describes the observed period values and is not a forecast.", item, len(frame)))
    return findings[:100]


def _recommendations(findings, quality):
    recommendations = []
    if quality and quality.get("non_finite_cells", 0) > 0:
        recommendations.append({"title":"Review non-finite numeric values", "description":"Inspect positive or negative infinite values and identify whether they arise from source-system errors, overflow or calculations before deciding how to handle them.", "basis":"data_quality"})
    if quality and quality.get("missing_percent",0) > 0:
        recommendations.append({"title":"Review missing values", "description":"Inspect missingness by column and determine whether values are structurally absent, not recorded or unavailable before choosing a treatment.", "basis":"data_quality"})
    if quality and quality.get("duplicate_rows",0) > 0:
        recommendations.append({"title":"Review exact duplicate records", "description":"Confirm whether repeated rows are valid repeated events or accidental duplicate records before removing any data.", "basis":"data_quality"})
    if any(f["type"] == "outlier" for f in findings):
        recommendations.append({"title":"Investigate unusual observations", "description":"Review flagged records against source context; statistical outliers are not automatically data errors.", "basis":"outlier"})
    if any(f["type"] == "relationship" for f in findings):
        recommendations.append({"title":"Investigate observed relationships", "description":"Consider domain context and possible confounding variables before interpreting correlations as business explanations.", "basis":"relationship"})
    if not recommendations:
        recommendations.append({"title":"Validate interpretations with domain context", "description":"Review the report's assumptions and confirm that the selected measures and groups represent the intended business questions.", "basis":"general"})
    return recommendations


def _build_charts(frame, numeric, categorical, datetimes, correlations, groups, outliers, requested, max_points, mode="automatic", date_granularity="monthly", modules=None, date_analysis=None):
    charts = []
    selected_types = set(requested)
    modules = modules or {"distributions": True, "correlations": True, "group_analysis": True, "date_analysis": True}
    # Empty selection means sensible defaults in automatic mode and no charts in custom mode.
    def allowed(kind): return (not selected_types and mode == "automatic") or kind in selected_types
    for col in numeric[:8]:
        s = pd.to_numeric(frame[col], errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
        if modules.get("distributions") and len(s) and allowed("histogram"):
            charts.append({"id": f"hist_{len(charts)+1}", "title": f"Distribution of {col}", "type":"histogram", "data":[{"type":"histogram","x":_sample(s.astype(float).tolist(),max_points),"name":col}], "layout":{"xaxis":{"title":col},"yaxis":{"title":"Frequency"}}})
        if modules.get("distributions") and len(s) and allowed("box"):
            charts.append({"id": f"box_{len(charts)+1}", "title": f"Spread of {col}", "type":"box", "data":[{"type":"box","y":_sample(s.astype(float).tolist(),max_points),"name":col,"boxpoints":"outliers"}], "layout":{"yaxis":{"title":col}}})
    for col in categorical[:6]:
        counts = frame[col].astype("string").fillna("(Missing)").value_counts().head(15)
        if modules.get("distributions") and len(counts) and allowed("bar"):
            charts.append({"id":f"bar_{len(charts)+1}","title":f"{col} frequency","type":"bar","data":[{"type":"bar","x":[str(x) for x in counts.index],"y":[int(x) for x in counts.values]}],"layout":{"xaxis":{"title":col},"yaxis":{"title":"Count"}}})
        if modules.get("distributions") and len(counts) and len(counts) <= 8 and allowed("pie"):
            charts.append({"id":f"pie_{len(charts)+1}","title":f"{col} category share","type":"pie","data":[{"type":"pie","labels":[str(x) for x in counts.index],"values":[int(x) for x in counts.values],"hole":0.35}],"layout":{}})
    if modules.get("correlations") and len(numeric) >= 2 and allowed("scatter"):
        pair = frame[numeric[:2]].apply(pd.to_numeric,errors="coerce").dropna().head(max_points)
        if len(pair):
            charts.append({"id":f"scatter_{len(charts)+1}","title":f"{numeric[0]} vs {numeric[1]}","type":"scatter","data":[{"type":"scatter","mode":"markers","x":pair[numeric[0]].astype(float).tolist(),"y":pair[numeric[1]].astype(float).tolist(),"name":"Observations"}],"layout":{"xaxis":{"title":numeric[0]},"yaxis":{"title":numeric[1]}}})
    if modules.get("correlations") and correlations.get("pearson") and allowed("heatmap"):
        cols = list(correlations["pearson"])
        z = [[correlations["pearson"].get(a,{}).get(b) for b in cols] for a in cols]
        if cols:
            charts.append({"id":f"heatmap_{len(charts)+1}","title":"Pearson correlation matrix","type":"heatmap","data":[{"type":"heatmap","x":cols,"y":cols,"z":z,"zmin":-1,"zmax":1,"colorscale":"RdBu","reversescale":True}],"layout":{"xaxis":{"title":"Column"},"yaxis":{"title":"Column"}}})
    if modules.get("group_analysis") and groups and allowed("bar"):
        first_measure = numeric[0] if numeric else None
        group_items = [x for x in groups if x["measure"] == first_measure and x.get("sum") is not None]
        if group_items:
            dimensions = group_items[0].get("group_columns", [group_items[0].get("group_column")])
            x_values = []
            for item in group_items[:30]:
                values = item.get("group_values") or {dimensions[0]: item.get("group_value")}
                x_values.append(" | ".join(str(values.get(column, "")) for column in dimensions))
            dimension_label = " × ".join(dimensions)
            charts.append({"id":f"group_{len(charts)+1}","title":f"{first_measure} by {dimension_label}","type":"bar","data":[{"type":"bar","x":x_values,"y":[x["sum"] for x in group_items[:30]],"name":"Total"}],"layout":{"xaxis":{"title":dimension_label},"yaxis":{"title":f"Total {first_measure}"}}})
    if modules.get("date_analysis") and numeric and allowed("line"):
        date_results = date_analysis or []
        for item in date_results:
            if item.get("measure") != numeric[0]:
                continue
            periods = item.get("periods", [])
            if periods:
                visible_periods = periods[:max_points]
                charts.append({
                    "id": f"line_{len(charts)+1}",
                    "title": f"{numeric[0]} over time",
                    "type": "line",
                    "data": [{
                        "type": "scatter", "mode": "lines+markers",
                        "x": [period["period"] for period in visible_periods],
                        "y": [None if period.get("is_gap") or period.get("sum") is None else period.get("sum") for period in visible_periods],
                        "name": numeric[0],
                    }],
                    "layout": {
                        "xaxis": {"title": date_granularity.capitalize()},
                        "yaxis": {"title": f"Total {numeric[0]}"},
                    },
                })
    return charts[:30]


def _finding(kind, title, description, evidence, sample_size):
    evidence_key = json.dumps(evidence, ensure_ascii=False, sort_keys=True, default=str, allow_nan=False)
    stable_id = hashlib.sha256(f"{kind}|{title}|{evidence_key}".encode("utf-8")).hexdigest()[:16]
    return {"finding_id": f"finding_{stable_id}", "type":kind, "title":title, "description":description, "evidence":evidence, "sample_size":int(sample_size), "confidence":None, "limitations":[], "source_analysis":kind}


def _sample(values, limit):
    if len(values) <= limit: return values
    step = max(1, len(values)//limit)
    return values[::step][:limit]


def _finite(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None
