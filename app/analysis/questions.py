import re
import numpy as np
import pandas as pd


def answer_supported_question(question, frame, numeric_columns, categorical_columns, datetime_columns):
    """Map a small, explicit set of natural-language questions to validated calculations.

    Unsupported phrasing returns an explanation instead of guessing an answer.
    """
    question = (question or "").strip()
    if not question:
        return None
    text = question.casefold()
    numeric = _mentioned_columns(text, numeric_columns)
    categorical = _mentioned_columns(text, categorical_columns)
    dates = _mentioned_columns(text, datetime_columns)
    date_trend_terms = (
        "trend", "over time", "daily", "day", "weekly", "week",
        "monthly", "month", "yearly", "annual", "annually", "year", "changed",
    )
    if not dates and len(datetime_columns) == 1 and any(
        term in text for term in date_trend_terms
    ):
        # A sole date column is an unambiguous choice for an explicit time-trend
        # question; multiple date columns must still be named by the user.
        dates = list(datetime_columns)

    relation_terms = ("related", "relationship", "correlation", "correlate", "associated")
    if any(term in text for term in relation_terms):
        if len(numeric) >= 2:
            left, right = numeric[:2]
            pair = frame[[left, right]].apply(pd.to_numeric, errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
            if len(pair) < 3 or pair[left].nunique() < 2 or pair[right].nunique() < 2:
                return _unsupported(question, "The selected numeric columns do not contain enough variation and complete observations to calculate a correlation.")
            pearson = float(pair[left].corr(pair[right], method="pearson"))
            spearman = float(pair[left].corr(pair[right], method="spearman"))
            return {"supported": True, "question": question, "method": "Pearson and Spearman correlation", "answer": f"{left} and {right} have a Pearson correlation of {pearson:.3f} and a Spearman correlation of {spearman:.3f} across {len(pair):,} complete observations. Correlation does not establish causation.", "evidence": {"column_a": left, "column_b": right, "pearson_r": pearson, "spearman_rho": spearman, "sample_size": int(len(pair))}, "limitations": ["The result is a pairwise association and does not establish causation."]}
        return _unsupported(question, "To answer a relationship question, select at least two numeric columns and mention their names in the question.")

    if categorical and numeric:
        group_col, measure = categorical[0], numeric[0]
        if any(term in text for term in ("highest", "maximum", "largest", "most", "top", "lowest", "minimum", "smallest", "least", "average", "mean", "total", "sum", "contribute", "revenue", "sales", "profit")):
            if any(term in text for term in ("average", "mean")):
                metric = "mean"
            else:
                metric = "sum"
            numeric_values = pd.to_numeric(frame[measure], errors="coerce").replace([np.inf, -np.inf], np.nan)
            grouped = pd.DataFrame({"__group": frame[group_col], "__value": numeric_values}).groupby("__group", dropna=False, observed=True)["__value"].agg(metric).dropna()
            if grouped.empty:
                return _unsupported(question, "No valid numeric observations remain for the selected measure and grouping.")
            descending = not any(term in text for term in ("lowest", "minimum", "smallest", "least"))
            ordered = grouped.sort_values(ascending=not descending)
            value = ordered.index[0]
            result_value = float(ordered.iloc[0])
            label = "(Missing)" if pd.isna(value) else str(value)
            direction = "highest" if descending else "lowest"
            return {"supported": True, "question": question, "method": f"Group {metric} comparison", "answer": f"{label} has the {direction} {metric} {measure} among the selected {group_col} groups ({result_value:,.4g}).", "evidence": {"group_column": group_col, "group_value": label, "measure": measure, "metric": metric, "value": result_value, "group_count": int(len(grouped)), "sample_size": int(frame[[group_col, measure]].dropna().shape[0])}, "limitations": ["This comparison is descriptive and depends on the selected measure and grouping."]}

    if dates and numeric and any(term in text for term in ("trend", "over time", "monthly", "month", "year", "weekly", "week", "daily", "day", "changed")):
        date_col, measure = dates[0], numeric[0]
        dates_parsed = pd.to_datetime(frame[date_col], errors="coerce", format="mixed")
        valid = dates_parsed.notna()
        if valid.sum() < 2:
            return _unsupported(question, "The selected date column contains fewer than two valid timestamps.")
        if any(term in text for term in ("daily", "day")):
            granularity, frequency = "daily", "D"
        elif any(term in text for term in ("weekly", "week")):
            granularity, frequency = "weekly", "W"
        elif any(term in text for term in ("yearly", "annual", "annually", "year")) and not any(term in text for term in ("monthly", "month")):
            granularity, frequency = "yearly", "Y"
        else:
            granularity, frequency = "monthly", "M"
        temp = pd.DataFrame({
            "period": dates_parsed.loc[valid].dt.to_period(frequency).astype(str),
            "value": pd.to_numeric(frame.loc[valid, measure], errors="coerce"),
        }).dropna()
        grouped = temp.groupby("period")["value"].sum().sort_index()
        if grouped.empty:
            return _unsupported(question, "No valid numeric observations remain for the selected date and measure columns.")
        return {
            "supported": True,
            "question": question,
            "method": f"{granularity.title()} historical aggregation",
            "answer": f"The analysis calculated {granularity} totals for {measure} across {len(grouped)} observed periods. The first period is {grouped.index[0]} ({grouped.iloc[0]:,.4g}) and the latest is {grouped.index[-1]} ({grouped.iloc[-1]:,.4g}). This is historical description, not a forecast.",
            "evidence": {"date_column": date_col, "measure": measure, "granularity": granularity, "period_count": int(len(grouped)), "first_period": grouped.index[0], "first_total": float(grouped.iloc[0]), "last_period": grouped.index[-1], "last_total": float(grouped.iloc[-1])},
            "limitations": ["Historical aggregation does not forecast future values."],
        }

    return _unsupported(question, "The question could not be mapped confidently to a supported calculation. Select the relevant columns and use a supported comparison, aggregation, relationship or historical-analysis question.")


def _mentioned_columns(text, columns):
    candidates = sorted(columns, key=len, reverse=True)
    matches = []
    for column in candidates:
        name = str(column).casefold()
        if re.search(r"(?<![\w])" + re.escape(name) + r"(?![\w])", text):
            matches.append(column)
    return matches


def _unsupported(question, reason):
    return {"supported": False, "question": question, "method": None, "answer": reason, "evidence": {}, "limitations": ["No answer was generated because the question could not be mapped to a validated calculation."]}
