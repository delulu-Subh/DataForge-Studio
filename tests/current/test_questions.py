import pandas as pd

from app.analysis.questions import answer_supported_question


def test_yearly_trend_uses_yearly_not_monthly_aggregation():
    frame = pd.DataFrame({
        "date": ["2024-01-15", "2024-11-20", "2025-02-10", "2025-12-01"],
        "sales": [10, 20, 30, 40],
    })
    result = answer_supported_question(
        "Show the yearly trend in sales",
        frame,
        ["sales"],
        [],
        ["date"],
    )
    assert result["supported"] is True
    assert result["method"] == "Yearly historical aggregation"
    assert result["evidence"]["granularity"] == "yearly"
    assert result["evidence"]["period_count"] == 2
    assert result["evidence"]["first_total"] == 30
    assert result["evidence"]["last_total"] == 70


def test_monthly_trend_preserves_monthly_aggregation():
    frame = pd.DataFrame({
        "date": ["2025-01-15", "2025-01-20", "2025-02-10"],
        "sales": [10, 20, 30],
    })
    result = answer_supported_question(
        "Show the monthly trend in sales",
        frame,
        ["sales"],
        [],
        ["date"],
    )
    assert result["supported"] is True
    assert result["evidence"]["granularity"] == "monthly"
    assert result["evidence"]["period_count"] == 2
