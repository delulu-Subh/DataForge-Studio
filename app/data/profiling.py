import json
import re
import numpy as np
import pandas as pd
from .readers import read_dataset


def _stable_value(value):
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return value


def _hashable_series(series):
    return series.map(_stable_value)


def infer_column_role(series, name):
    lower = name.lower()
    non_missing = series.dropna().head(100)
    if any(isinstance(value, (dict, list, tuple)) for value in non_missing):
        return "text"
    unique_count = int(_hashable_series(series).nunique(dropna=True))
    name_tokens = set(re.split(r"[^a-z0-9]+", lower))
    identifier_hint = bool(name_tokens.intersection({"id", "uuid", "code", "key"})) or lower.endswith(("id", "uuid", "code", "key"))
    if identifier_hint and unique_count >= max(3, int(len(series) * 0.5)):
        return "identifier"
    if pd.api.types.is_bool_dtype(series):
        return "categorical"
    if pd.api.types.is_datetime64_any_dtype(series):
        return "datetime"
    if pd.api.types.is_numeric_dtype(series):
        return "numeric"
    if pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series):
        sample = series.dropna().astype(str).head(200)
        if len(sample) >= 3:
            parsed = pd.to_datetime(sample, errors="coerce", format="mixed")
            if parsed.notna().mean() >= 0.85:
                return "datetime"
            numeric = pd.to_numeric(sample.str.replace(",", "", regex=False), errors="coerce")
            if numeric.notna().mean() >= 0.95:
                return "numeric"
        unique_ratio = unique_count / max(1, series.notna().sum())
        if unique_ratio > 0.9 and unique_count > 20:
            return "text"
        return "categorical"
    return "unknown"


def build_profile(frame):
    rows, columns = frame.shape
    memory = int(frame.memory_usage(index=True, deep=True).sum())
    missing_total = int(frame.isna().sum().sum())
    non_finite_by_column = {}
    for column in frame.columns:
        if pd.api.types.is_numeric_dtype(frame[column]):
            values = pd.to_numeric(frame[column], errors="coerce")
            count = int((values.notna() & ~np.isfinite(values.to_numpy(dtype=float, na_value=np.nan))).sum())
            if count:
                non_finite_by_column[str(column)] = count
    stable_frame = frame.copy()
    for column in stable_frame.columns:
        if stable_frame[column].dtype == "object":
            stable_frame[column] = _hashable_series(stable_frame[column])
    duplicate_count = int(stable_frame.duplicated().sum())
    col_profiles = []
    roles = {"numeric": [], "categorical": [], "datetime": [], "identifier": [], "text": [], "unknown": []}
    for name in frame.columns:
        s = frame[name]
        role = infer_column_role(s, str(name))
        roles.setdefault(role, []).append(str(name))
        safe_values = _hashable_series(s)
        unique_count = int(safe_values.nunique(dropna=True))
        item = {
            "name": str(name), "dtype": str(s.dtype), "role": role,
            "missing_count": int(s.isna().sum()),
            "missing_percent": round(float(s.isna().mean() * 100), 3) if rows else 0.0,
            "unique_count": unique_count,
            "unique_percent": round(float(unique_count / max(1, s.notna().sum()) * 100), 3),
            "constant": bool(unique_count <= 1),
        }
        if role == "numeric":
            raw_numeric = pd.to_numeric(s, errors="coerce")
            finite_mask = np.isfinite(raw_numeric.to_numpy(dtype=float, na_value=np.nan))
            item["non_finite_count"] = int((raw_numeric.notna() & ~finite_mask).sum())
            numeric = raw_numeric.replace([np.inf, -np.inf], np.nan).dropna()
            item["statistics"] = {
                "mean": _number(numeric.mean()), "median": _number(numeric.median()),
                "std": _number(numeric.std()), "variance": _number(numeric.var()),
                "min": _number(numeric.min()), "q1": _number(numeric.quantile(.25)),
                "q3": _number(numeric.quantile(.75)), "max": _number(numeric.max()),
                "skewness": _number(numeric.skew()), "kurtosis": _number(numeric.kurt()),
            }
        if role in {"categorical", "text"} and s.map(lambda v: isinstance(v, (dict, list, tuple))).any():
            counts = safe_values.astype("string").value_counts(dropna=False).head(10)
            item["top_values"] = [{"value": "(Missing)" if pd.isna(k) else str(k), "count": int(v)} for k, v in counts.items()]
        elif role == "categorical":
            counts = s.astype("string").value_counts(dropna=False).head(10)
            item["top_values"] = [{"value": str(k) if not pd.isna(k) else "(Missing)", "count": int(v)} for k, v in counts.items()]
        if role == "datetime":
            dt = pd.to_datetime(s, errors="coerce", format="mixed")
            item["date_range"] = {"minimum": dt.min().isoformat() if dt.notna().any() else None, "maximum": dt.max().isoformat() if dt.notna().any() else None}
        col_profiles.append(item)
    completeness = 100.0 * (1 - missing_total / max(1, rows * columns))
    duplicate_pct = 100.0 * duplicate_count / max(1, rows)
    quality_score = max(0.0, min(100.0, completeness - min(20.0, duplicate_pct * .5)))
    return {
        "row_count": int(rows), "column_count": int(columns), "memory_bytes": memory,
        "missing_cells": missing_total, "non_finite_cells": int(sum(non_finite_by_column.values())),
        "non_finite_by_column": non_finite_by_column, "missing_percent": round(100 * missing_total / max(1, rows * columns), 3),
        "duplicate_rows": duplicate_count, "duplicate_percent": round(duplicate_pct, 3),
        "completeness_percent": round(completeness, 3),
        "quality_score": round(quality_score, 2), "quality_score_method": "Heuristic: completeness minus a capped duplicate penalty; not a universal data-quality standard.",
        "columns": col_profiles, "column_roles": roles,
        "sample_rows": _records(frame.head(10)),
    }


def _number(value):
    if value is None or pd.isna(value) or not np.isfinite(value):
        return None
    return float(value)


def _records(frame):
    return [{str(k): _json_value(v) for k, v in row.items()} for row in frame.to_dict(orient="records")]


def _json_value(value):
    if isinstance(value, dict):
        return {str(k): _json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(v) for v in value]
    missing = pd.isna(value)
    if isinstance(missing, (bool, np.bool_)) and missing:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return float(value) if np.isfinite(value) else None
    return value if isinstance(value, (str, int, bool)) else str(value)
