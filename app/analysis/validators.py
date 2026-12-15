from dataclasses import dataclass

SUPPORTED_METRICS = {"count", "sum", "mean", "median", "mode", "minimum", "maximum", "standard_deviation", "variance", "distinct_count"}
SUPPORTED_CHARTS = {"bar", "histogram", "box", "scatter", "line", "heatmap", "pie"}
SUPPORTED_MODULES = {"data_quality", "descriptive", "distributions", "correlations", "group_analysis", "outliers", "statistical_tests", "date_analysis"}


class AnalysisValidationError(ValueError):
    pass


def default_config(profile):
    roles = profile.get("column_roles", {})
    suggested_group = next((
        column.get("name") for column in profile.get("columns", [])
        if column.get("name") in roles.get("categorical", [])
        and 1 < int(column.get("unique_count", 0)) <= 20
    ), None)
    return {
        "analysis_mode": "automatic",
        "selected_columns": {
            "numeric": roles.get("numeric", [])[:],
            "categorical": roles.get("categorical", [])[:],
            "datetime": roles.get("datetime", [])[:],
            "identifier": [],
            "text": roles.get("text", [])[:],
            "ignored": roles.get("identifier", [])[:],
        },
        "analysis_modules": {name: True for name in SUPPORTED_MODULES},
        "metrics": ["count", "sum", "mean", "median", "minimum", "maximum", "standard_deviation"],
        "group_by": [suggested_group] if suggested_group else [], "filters": [], "charts": [], "report_sections": [],
        "custom_metrics": [], "question": "", "date_granularity": "monthly",
    }


def validate_config(config, profile, columns):
    if not isinstance(config, dict):
        raise AnalysisValidationError("Analysis configuration must be an object.")
    merged = default_config(profile)
    merged.update({k: v for k, v in config.items() if k in merged})
    mode = merged.get("analysis_mode", "automatic")
    if mode not in {"automatic", "custom"}:
        raise AnalysisValidationError("analysis_mode must be 'automatic' or 'custom'.")
    selected = merged.get("selected_columns") or {}
    if not isinstance(selected, dict):
        raise AnalysisValidationError("selected_columns must be an object.")
    all_selected = []
    normalized = {}
    for role in ("numeric", "categorical", "datetime", "identifier", "text", "ignored"):
        values = selected.get(role, [])
        if not isinstance(values, list):
            raise AnalysisValidationError(f"selected_columns.{role} must be a list.")
        clean = []
        for name in values:
            if not isinstance(name, str) or name not in columns:
                raise AnalysisValidationError(f"Unknown selected column: {name!r}.")
            clean.append(name)
        normalized[role] = list(dict.fromkeys(clean))
        if role != "ignored":
            all_selected.extend(clean)
    duplicated_roles = sorted({name for name in all_selected if all_selected.count(name) > 1})
    if duplicated_roles:
        raise AnalysisValidationError(f"Each column can have only one analytical role: {', '.join(duplicated_roles)}.")
    merged["selected_columns"] = normalized
    modules = merged.get("analysis_modules") or {}
    if not isinstance(modules, dict):
        raise AnalysisValidationError("analysis_modules must be an object.")
    merged["analysis_modules"] = {name: bool(modules.get(name, mode == "automatic")) for name in SUPPORTED_MODULES}
    metrics = merged.get("metrics") or []
    if not isinstance(metrics, list) or any(m not in SUPPORTED_METRICS for m in metrics):
        raise AnalysisValidationError(f"metrics must contain only: {', '.join(sorted(SUPPORTED_METRICS))}.")
    merged["metrics"] = list(dict.fromkeys(metrics))
    charts = merged.get("charts") or []
    if not isinstance(charts, list) or any(c not in SUPPORTED_CHARTS for c in charts):
        raise AnalysisValidationError(f"charts must contain only: {', '.join(sorted(SUPPORTED_CHARTS))}.")
    merged["charts"] = list(dict.fromkeys(charts))
    group_by = merged.get("group_by") or []
    if not isinstance(group_by, list) or any(not isinstance(c, str) or c not in columns for c in group_by):
        raise AnalysisValidationError("group_by contains an unknown column.")
    merged["group_by"] = list(dict.fromkeys(group_by))
    for column in merged["group_by"]:
        if column in normalized["ignored"]:
            raise AnalysisValidationError(f"Ignored column {column!r} cannot be used for grouping.")
    filters = merged.get("filters") or []
    if not isinstance(filters, list):
        raise AnalysisValidationError("filters must be a list.")
    for item in filters:
        if not isinstance(item, dict) or item.get("column") not in columns:
            raise AnalysisValidationError("Every filter must reference an existing column.")
        if item.get("operator") not in {"eq", "ne", "gt", "gte", "lt", "lte", "contains", "in", "is_null", "not_null", "between"}:
            raise AnalysisValidationError("Unsupported filter operator.")
        if item.get("operator") == "in" and (not isinstance(item.get("value"), list) or len(item["value"]) > 1000):
            raise AnalysisValidationError("An 'in' filter must contain at most 1,000 values.")
        if item.get("operator") == "contains" and len(str(item.get("value", ""))) > 250:
            raise AnalysisValidationError("A 'contains' filter value is limited to 250 characters.")
    merged["filters"] = filters
    custom = merged.get("custom_metrics") or []
    if not isinstance(custom, list) or len(custom) > 20:
        raise AnalysisValidationError("custom_metrics must be a list with at most 20 expressions.")
    for item in custom:
        if not isinstance(item, dict) or not str(item.get("name", "")).strip() or not str(item.get("formula", "")).strip():
            raise AnalysisValidationError("Each custom metric requires a name and formula.")
        if len(str(item.get("name", ""))) > 80 or len(str(item.get("formula", ""))) > 500:
            raise AnalysisValidationError("Custom metric names are limited to 80 characters and formulas to 500 characters.")
    merged["custom_metrics"] = custom
    question = merged.get("question", "")
    if not isinstance(question, str) or len(question) > 1000:
        raise AnalysisValidationError("question must be text of at most 1,000 characters.")
    merged["question"] = question
    sections = merged.get("report_sections") or []
    allowed_sections = {"executive_summary", "dataset_overview", "data_quality", "descriptive_analysis", "relationships", "group_comparisons", "statistical_tests", "outliers", "historical_analysis", "question_answer", "findings", "recommendations", "charts", "methodology"}
    if not isinstance(sections, list) or any(not isinstance(s, str) or s not in allowed_sections for s in sections):
        raise AnalysisValidationError("report_sections contains an unsupported section identifier.")
    merged["report_sections"] = list(dict.fromkeys(sections))
    granularity = merged.get("date_granularity", "monthly")
    if granularity not in {"daily", "weekly", "monthly", "quarterly", "yearly"}:
        raise AnalysisValidationError("date_granularity must be daily, weekly, monthly, quarterly or yearly.")
    merged["date_granularity"] = granularity
    if len(filters) > 20:
        raise AnalysisValidationError("At most 20 filters can be applied to one analysis.")
    return merged
