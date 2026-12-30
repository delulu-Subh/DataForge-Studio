import pytest
from app.analysis.engine import run_analysis, AnalysisError
from app.analysis.validators import AnalysisValidationError


def test_benjamini_hochberg_adjustment_preserves_positions_and_ignores_invalid_values():
    import math
    from app.analysis.engine import _benjamini_hochberg_adjust

    adjusted = _benjamini_hochberg_adjust([0.01, 0.04, 0.03, None, math.nan, -0.2, 1.2])

    assert adjusted[:3] == pytest.approx([0.03, 0.04, 0.04])
    assert adjusted[3:] == [None, None, None, None]


def test_benjamini_hochberg_adjustment_handles_ties_and_single_test():
    from app.analysis.engine import _benjamini_hochberg_adjust

    assert _benjamini_hochberg_adjust([0.05, 0.05, 0.2]) == pytest.approx([0.075, 0.075, 0.2])
    assert _benjamini_hochberg_adjust([0.0123]) == pytest.approx([0.0123])
    assert _benjamini_hochberg_adjust([None, float("nan")]) == [None, None]


def test_correlations_adjust_pearson_and_spearman_as_one_declared_family(monkeypatch):
    import numpy as np
    import pandas as pd
    from app.analysis import engine

    sample = np.arange(501, dtype=float)
    frame = pd.DataFrame({
        "A": sample,
        "B": sample * 2,
        "C": sample[::-1],
    })
    pearson_p = iter([0.01, 0.04, 0.03])
    spearman_p = iter([0.02, 0.20, 0.001])
    monkeypatch.setattr(engine.stats, "pearsonr", lambda left, right: (0.5, next(pearson_p)))
    monkeypatch.setattr(engine.stats, "spearmanr", lambda left, right: (0.6, next(spearman_p)))

    result = engine._correlations(frame, ["A", "B", "C"])
    pairs = result["pairs"]
    raw_family = [item["pearson_p"] for item in pairs] + [item["spearman_p"] for item in pairs]
    expected = engine._benjamini_hochberg_adjust(raw_family)

    assert len(pairs) == 3
    assert result["adjustment"]["method"] == "Benjamini-Hochberg"
    assert result["adjustment"]["total_tests"] == 6
    assert result["adjustment"]["pearson_tests"] == 3
    assert result["adjustment"]["spearman_tests"] == 3
    assert result["adjustment"]["alpha"] == 0.05
    for index, item in enumerate(pairs):
        assert item["pearson_p_bh_adjusted"] == pytest.approx(expected[index])
        assert item["spearman_p_bh_adjusted"] == pytest.approx(expected[len(pairs) + index])


def test_correlations_keep_raw_p_values_and_adjust_only_valid_reported_tests(monkeypatch):
    import math
    import numpy as np
    import pandas as pd
    from app.analysis import engine

    sample = np.arange(501, dtype=float)
    frame = pd.DataFrame({"A": sample, "B": sample[::-1], "C": np.sin(sample / 13.0)})
    pearson_p = iter([0.02, math.nan, 0.4])
    spearman_p = iter([0.03, 0.05, math.nan])
    monkeypatch.setattr(engine.stats, "pearsonr", lambda left, right: (0.5, next(pearson_p)))
    monkeypatch.setattr(engine.stats, "spearmanr", lambda left, right: (0.6, next(spearman_p)))

    result = engine._correlations(frame, ["A", "B", "C"])

    assert result["adjustment"]["total_tests"] == 4
    assert result["adjustment"]["pearson_tests"] == 2
    assert result["adjustment"]["spearman_tests"] == 2
    assert sum(item["pearson_p"] is not None for item in result["pairs"]) == 2
    assert sum(item["spearman_p"] is not None for item in result["pairs"]) == 2
    assert all(
        item["pearson_p"] is None or item["pearson_p_bh_adjusted"] is not None
        for item in result["pairs"]
    )
    assert all(
        item["spearman_p"] is None or item["spearman_p_bh_adjusted"] is not None
        for item in result["pairs"]
    )


def test_automatic_analysis_returns_expected_sections(sales_frame, sales_profile, auto_config):
    result = run_analysis(sales_frame, sales_profile, auto_config, "dataset-1", "run-1")
    assert result["status"] == "completed"
    assert result["summary"]["analysed_rows"] == 10
    assert "Amount" in result["statistics"]["descriptive"]["numeric"]
    assert result["statistics"]["correlations"]["pairs"]
    assert result["charts"]
    assert result["findings"]


def test_correlation_is_calculated_from_source_values(sales_frame, sales_profile, auto_config):
    result = run_analysis(sales_frame, sales_profile, auto_config, "d", "r")
    pair = result["statistics"]["correlations"]["pairs"][0]
    assert pair["column_a"] == "Amount"
    assert pair["column_b"] == "Profit"
    assert pair["pearson_r"] == pytest.approx(1.0)
    assert pair["pearson_p"] is not None
    assert pair["pearson_p_bh_adjusted"] is not None
    assert pair["spearman_p"] is None
    assert pair["spearman_p_bh_adjusted"] is None
    assert pair["inference_status"] == "pearson_available_spearman_suppressed"
    assert pair["sample_size"] == 10
    adjustment = result["statistics"]["correlations"]["adjustment"]
    assert adjustment["method"] == "Benjamini-Hochberg"
    assert adjustment["total_tests"] == 1
    assert adjustment["suppressed_pairs"] > 0


def test_custom_filter_changes_analysed_row_count(sales_frame, sales_profile, auto_config):
    config = {**auto_config, "analysis_mode":"custom", "filters":[{"column":"Category","operator":"eq","value":"A"}]}
    result = run_analysis(sales_frame, sales_profile, config, "d", "r")
    assert result["summary"]["analysed_rows"] == 4
    assert result["summary"]["excluded_rows"] == 6
    assert result["data_quality"]["rows"] == 10  # quality describes the original source table


def test_custom_metric_uses_safe_expression(sales_frame, sales_profile, auto_config):
    config = {**auto_config, "analysis_mode":"custom", "custom_metrics":[{"name":"MarginPercent","formula":"Profit / Amount * 100"}]}
    result = run_analysis(sales_frame, sales_profile, config, "d", "r")
    assert "MarginPercent" in result["statistics"]["descriptive"]["numeric"]
    assert result["statistics"]["descriptive"]["numeric"]["MarginPercent"]["mean"] == pytest.approx(20.0)


def test_custom_mode_respects_empty_chart_selection(sales_frame, sales_profile, auto_config):
    config = {**auto_config, "analysis_mode":"custom", "charts":[]}
    result = run_analysis(sales_frame, sales_profile, config, "d", "r")
    assert result["charts"] == []


def test_filters_that_remove_every_row_fail_clearly(sales_frame, sales_profile, auto_config):
    config = {**auto_config, "filters":[{"column":"Category","operator":"eq","value":"NOT-A-CATEGORY"}]}
    with pytest.raises(AnalysisError, match="no rows"):
        run_analysis(sales_frame, sales_profile, config, "d", "r")


def test_unknown_selected_column_is_rejected(sales_frame, sales_profile, auto_config):
    config = {**auto_config, "selected_columns":{**auto_config["selected_columns"],"numeric":["NotAColumn"]}}
    with pytest.raises(AnalysisValidationError):
        run_analysis(sales_frame, sales_profile, config, "d", "r")


def test_grouping_high_cardinality_is_rejected(sales_profile, auto_config):
    import pandas as pd
    frame=pd.DataFrame({"Value":range(250),"Group":[f"g{i}" for i in range(250)]})
    from app.data.profiling import build_profile
    profile=build_profile(frame)
    config={**auto_config,"selected_columns":{"numeric":["Value"],"categorical":["Group"],"datetime":[],"identifier":[],"text":[],"ignored":[]},"group_by":["Group"]}
    with pytest.raises(AnalysisError,match="200 distinct"):
        run_analysis(frame,profile,config,"d","r")



def test_statistical_tests_include_effect_sizes_and_adjustment(sales_frame, sales_profile, auto_config):
    from app.data.profiling import build_profile
    frame = sales_frame.assign(BinaryGroup=["X"] * 5 + ["Y"] * 5)
    profile = build_profile(frame)
    config = {**auto_config, "selected_columns": {**auto_config["selected_columns"], "categorical": ["Category", "PaymentMode", "BinaryGroup"]}}
    result = run_analysis(frame, profile, config, "d", "r")
    tests = result["statistics"]["statistical_tests"]
    assert tests
    assert all("p_value_bh_adjusted" in item for item in tests)
    welch = next((item for item in tests if item["method"] == "Welch independent-samples t-test"), None)
    assert welch is not None
    assert "cohens_d" in welch
    assert len(welch["mean_difference_ci_95"]) == 2
    normality = next((item for item in tests if "normality" in item["method"].lower()), None)
    assert normality is not None


def test_custom_question_maps_to_supported_group_calculation(sales_frame, sales_profile, auto_config):
    config = {**auto_config, "analysis_mode":"custom", "question":"Which Category contributes the highest total Amount?"}
    result = run_analysis(sales_frame, sales_profile, config, "d", "r")
    answer = result["question_answer"]
    assert answer["supported"] is True
    assert answer["evidence"]["group_value"] == "A"
    assert answer["evidence"]["value"] == pytest.approx(1120)
    assert any(f["type"] == "custom_question" for f in result["findings"])


def test_unsupported_custom_question_is_not_guessed(sales_frame, sales_profile, auto_config):
    config = {**auto_config, "analysis_mode":"custom", "question":"Predict next year's revenue."}
    result = run_analysis(sales_frame, sales_profile, config, "d", "r")
    assert result["question_answer"]["supported"] is False
    assert any("could not be mapped" in warning for warning in result["warnings"])



def test_historical_analysis_supports_quarterly_granularity(sales_frame, sales_profile, auto_config):
    config = {**auto_config, "date_granularity":"quarterly"}
    result = run_analysis(sales_frame, sales_profile, config, "d", "r")
    date_result = result["statistics"]["date_analysis"][0]
    assert date_result["granularity"] == "quarterly"
    assert date_result["period_count"] >= 2
    assert "change_percent" in date_result["periods"][-1]


def test_selected_identifier_can_be_reclassified_as_categorical(sales_frame, sales_profile, auto_config):
    config = {**auto_config, "analysis_mode":"custom", "selected_columns":{**auto_config["selected_columns"], "identifier":["OrderID"], "ignored":[]}}
    result = run_analysis(sales_frame, sales_profile, config, "d", "r")
    assert "OrderID" in result["statistics"]["descriptive"]["categorical"]


def test_numeric_strings_selected_as_numeric_are_coerced_for_analysis(auto_config, sales_frame):
    from app.analysis.engine import run_analysis
    from app.data.profiling import build_profile
    frame = sales_frame.copy()
    frame["Amount"] = frame["Amount"].map(lambda value: f"{value:,}")
    profile = build_profile(frame)
    result = run_analysis(frame, profile, auto_config, "dataset", "run")
    assert result["statistics"]["descriptive"]["numeric"]["Amount"]["mean"] is not None


def test_filters_infer_numeric_and_datetime_strings(sales_frame):
    from app.analysis.engine import _apply_filters
    numeric = _apply_filters(sales_frame, [{"column":"Amount", "operator":"gt", "value":"50"}])
    assert len(numeric) == 6
    dates = _apply_filters(sales_frame, [{"column":"OrderDate", "operator":"gte", "value":"2026-03-01"}])
    assert len(dates) == 6


def test_duplicate_selected_roles_are_rejected(sales_profile, auto_config):
    from app.analysis.validators import validate_config, AnalysisValidationError
    config = {**auto_config, "selected_columns": {**auto_config["selected_columns"], "categorical":["Amount"]}}
    with pytest.raises(AnalysisValidationError, match="only one analytical role"):
        validate_config(config, sales_profile, [c["name"] for c in sales_profile["columns"]])


def test_quality_and_group_analysis_handle_nested_json_values():
    import pandas as pd
    from app.analysis.engine import _quality_summary, _group_analysis
    frame = pd.DataFrame({"Group":[{"region":"east"},{"region":"west"},{"region":"east"}],"Amount":[10,20,30]})
    quality = _quality_summary(frame)
    assert quality["duplicate_rows"] == 0
    groups = _group_analysis(frame, ["Group"], ["Amount"], ["sum"])
    assert len(groups) == 2
    assert sum(item["sum"] for item in groups) == 60


def test_in_and_between_filters(sales_frame):
    from app.analysis.engine import _apply_filters
    selected = _apply_filters(sales_frame, [{"column":"Category", "operator":"in", "value":["A", "C"]}])
    assert set(selected["Category"]) == {"A", "C"}
    bounded = _apply_filters(sales_frame, [{"column":"Amount", "operator":"between", "value":[20, 80]}])
    assert bounded["Amount"].tolist() == [20, 30, 40, 60, 70, 80]


def test_generated_finding_ids_are_unique_for_multiple_group_tests(sales_frame, sales_profile, auto_config):
    from app.analysis.engine import run_analysis
    result = run_analysis(sales_frame, sales_profile, auto_config, "dataset", "run")
    finding_ids = [finding["finding_id"] for finding in result["findings"]]
    assert len(finding_ids) == len(set(finding_ids))


def test_non_finite_source_numbers_are_excluded_and_reported(sales_profile, auto_config):
    import numpy as np
    import pandas as pd
    from app.data.profiling import build_profile
    frame = pd.DataFrame({"Amount": [1.0, 2.0, np.inf, 4.0], "Group": ["A", "A", "B", "B"]})
    profile = build_profile(frame)
    config = {**auto_config, "selected_columns": {"numeric": ["Amount"], "categorical": ["Group"], "datetime": [], "identifier": [], "text": [], "ignored": []}, "group_by": ["Group"]}
    result = run_analysis(frame, profile, config, "d", "r")
    assert result["data_quality"]["non_finite_cells"] == 1
    assert result["statistics"]["descriptive"]["numeric"]["Amount"]["mean"] == pytest.approx(7 / 3)
    assert any("Non-finite numeric values" in finding["title"] for finding in result["findings"])


def test_custom_metric_divide_by_zero_is_excluded_and_warned(sales_frame, sales_profile, auto_config):
    frame = sales_frame.copy()
    frame.loc[0, "Amount"] = 0
    profile = __import__("app.data.profiling", fromlist=["build_profile"]).build_profile(frame)
    config = {**auto_config, "analysis_mode": "custom", "custom_metrics": [{"name": "ProfitMargin", "formula": "Profit / Amount"}]}
    result = run_analysis(frame, profile, config, "d", "r")
    margin = result["statistics"]["descriptive"]["numeric"]["ProfitMargin"]
    assert margin["missing_count"] == 0
    assert margin["non_finite_count"] == 1
    assert margin["invalid_count"] == 0
    assert any("Custom metric 'ProfitMargin' produced" in warning for warning in result["warnings"])


def test_custom_module_selection_controls_chart_generation(sales_frame, sales_profile, auto_config):
    config = {**auto_config, "analysis_mode": "custom", "charts": ["histogram", "scatter", "line"], "analysis_modules": {"distributions": False, "correlations": False, "group_analysis": False, "date_analysis": False}}
    result = run_analysis(sales_frame, sales_profile, config, "d", "r")
    assert result["charts"] == []


def test_multi_column_grouping_uses_every_selected_dimension(sales_frame, sales_profile, auto_config):
    config = {**auto_config, "group_by": ["Category", "PaymentMode"]}
    result = run_analysis(sales_frame, sales_profile, config, "d", "r")
    groups = result["statistics"]["group_analysis"]
    assert len([row for row in groups if row["measure"] == "Amount"]) == 5
    assert all(row["group_columns"] == ["Category", "PaymentMode"] for row in groups)
    totals = {
        (row["group_values"]["Category"], row["group_values"]["PaymentMode"]): row["sum"]
        for row in groups if row["measure"] == "Amount"
    }
    assert totals[("A", "Card")] == 1100
    assert totals[("B", "Cash")] == 120
    assert totals[("C", "UPI")] == 230
    assert any("Category × PaymentMode" in chart["title"] for chart in result["charts"])


def test_group_analysis_refuses_to_silently_truncate_results():
    import pandas as pd
    from app.analysis.engine import _group_analysis, AnalysisError
    frame = pd.DataFrame({"A": [f"a{i % 45}" for i in range(2025)], "B": [f"b{i // 45}" for i in range(2025)], "Value": range(2025)})
    with pytest.raises(AnalysisError, match="No groups were silently omitted"):
        _group_analysis(frame, ["A", "B"], ["Value"], ["sum"])


def test_date_percentage_change_uses_signed_previous_period_base():
    import pandas as pd
    from app.analysis.engine import _date_analysis
    frame = pd.DataFrame({"Date": ["2026-01-01", "2026-02-01"], "Value": [-100.0, -50.0]})
    result = _date_analysis(frame, ["Date"], ["Value"], "monthly")[0]
    assert result["periods"][1]["change_from_previous"] == 50
    assert result["periods"][1]["change_percent"] == pytest.approx(-50.0)


def test_date_percentage_change_is_undefined_after_zero_base():
    import pandas as pd
    from app.analysis.engine import _date_analysis
    frame = pd.DataFrame({"Date": ["2026-01-01", "2026-02-01"], "Value": [0.0, 50.0]})
    result = _date_analysis(frame, ["Date"], ["Value"], "monthly")[0]
    assert result["periods"][1]["change_from_previous"] == 50
    assert result["periods"][1]["change_percent"] is None


def test_sparse_two_by_two_table_uses_fisher_exact_test():
    import pandas as pd
    from scipy import stats
    from app.analysis.engine import _statistical_tests
    frame = pd.DataFrame({
        "Group": ["A"] * 18 + ["B"] * 2,
        "Segment": ["X"] * 19 + ["Y"],
        "Value": list(range(20)),
    })
    result = _statistical_tests(frame, ["Value"], ["Group", "Segment"])
    fisher = next(row for row in result if row["method"] == "Fisher exact test (2×2)")
    expected = stats.fisher_exact([[18, 0], [1, 1]], alternative="two-sided")
    assert fisher["minimum_expected_frequency"] < 5
    assert fisher["reliability_status"] == "exact_fisher"
    assert fisher["p_value"] == pytest.approx(expected.pvalue)
    assert fisher["interpretation"].startswith("Exploratory result:")
    assert "independence" in " ".join(fisher["assumption_review"]).lower()


def test_sparse_larger_contingency_table_uses_deterministic_monte_carlo_test():
    import pandas as pd
    from app.analysis.engine import _statistical_tests
    frame = pd.DataFrame({
        "Region": ["A"] * 31 + ["B"] * 11 + ["C"] * 26,
        "Segment": ["X"] * 30 + ["Y"] + ["X"] * 10 + ["Y"] + ["X"] + ["Y"] * 25,
    })
    first = _statistical_tests(frame, [], ["Region", "Segment"])
    second = _statistical_tests(frame, [], ["Region", "Segment"])
    monte_carlo = next(row for row in first if row["reliability_status"] == "monte_carlo_fixed_margins")
    repeat = next(row for row in second if row["reliability_status"] == "monte_carlo_fixed_margins")
    assert monte_carlo["method"] == "Monte Carlo chi-square test (fixed margins)"
    assert monte_carlo["minimum_expected_frequency"] < 5
    assert monte_carlo["monte_carlo_simulations"] == 9999
    assert 0 < monte_carlo["p_value"] <= 1
    assert monte_carlo["p_value"] == repeat["p_value"]
    assert monte_carlo["p_value_bh_adjusted"] is not None


def test_group_comparison_tests_disclose_unverifiable_assumptions_and_distribution_diagnostics():
    import pandas as pd
    from app.analysis.engine import _statistical_tests
    frame = pd.DataFrame({
        "Group": ["A"] * 12 + ["B"] * 12,
        "Value": list(range(1, 13)) + list(range(20, 32)),
    })
    result = _statistical_tests(frame, ["Value"], ["Group"])
    welch = next(row for row in result if row["method"] == "Welch independent-samples t-test")
    assert welch["reliability_status"] == "exploratory_assumptions_unverified"
    assert any("independence" in item.lower() for item in welch["assumption_review"])
    assert len(welch["group_normality_diagnostics"]) == 2


def test_three_group_comparison_uses_rank_based_kruskal_wallis_test():
    import pandas as pd
    from app.analysis.engine import _statistical_tests
    frame = pd.DataFrame({
        "Group": ["A"] * 8 + ["B"] * 8 + ["C"] * 8,
        "Value": list(range(1, 9)) + list(range(11, 19)) + list(range(21, 29)),
    })
    result = _statistical_tests(frame, ["Value"], ["Group"])
    kruskal = next(row for row in result if row["method"] == "Kruskal-Wallis H-test (exploratory)")
    assert kruskal["epsilon_squared"] is not None
    assert kruskal["group_count"] == 3
    assert kruskal["reliability_status"] == "exploratory_assumptions_unverified"


def test_group_analysis_excludes_unused_pandas_category_levels():
    import pandas as pd
    from app.analysis.engine import _group_analysis
    frame = pd.DataFrame({
        "Region": pd.Categorical(["East", "West", "East"], categories=["East", "West", "North"]),
        "Value": [10, 20, 30],
    })
    rows = _group_analysis(frame, ["Region"], ["Value"], ["sum"])
    assert {row["group_value"] for row in rows} == {"East", "West"}
    assert sum(row["sum"] for row in rows) == 60



def test_date_analysis_materialises_calendar_gaps_and_suppresses_invalid_gap_comparisons():
    import pandas as pd
    from app.analysis.engine import _date_analysis
    frame = pd.DataFrame({"Date": ["2026-01-10", "2026-03-10", "2026-04-10"], "Value": [10.0, 30.0, 40.0]})
    result = _date_analysis(frame, ["Date"], ["Value"], "monthly")[0]
    periods = result["periods"]
    assert [row["period"] for row in periods] == ["2026-01", "2026-02", "2026-03", "2026-04"]
    february = periods[1]
    assert february["is_gap"] is True
    assert february["source_row_count"] == 0
    assert february["sum"] == 0
    assert february["change_from_previous"] is None
    assert february["comparison_status"] == "current_period_has_no_source_rows"
    march = periods[2]
    assert march["is_gap"] is False
    assert march["change_from_previous"] is None
    assert march["comparison_status"] == "previous_calendar_period_has_no_source_rows"
    april = periods[3]
    assert april["change_from_previous"] == 10
    assert april["change_percent"] == pytest.approx(100 / 3)
    assert april["comparison_status"] == "adjacent_observed_periods"
    assert result["gap_period_count"] == 1


def test_date_analysis_does_not_convert_observed_missing_measures_to_zero():
    import pandas as pd
    from app.analysis.engine import _date_analysis
    frame = pd.DataFrame({"Date": ["2026-01-10", "2026-02-10", "2026-03-10"], "Value": [10.0, None, 30.0]})
    result = _date_analysis(frame, ["Date"], ["Value"], "monthly")[0]
    february = result["periods"][1]
    assert february["is_gap"] is False
    assert february["source_row_count"] == 1
    assert february["count"] == 0
    assert february["sum"] is None
    assert february["period_status"] == "source_rows_without_valid_measure"
    assert february["comparison_status"] == "current_period_has_no_valid_measure"
    march = result["periods"][2]
    assert march["change_from_previous"] is None
    assert march["comparison_status"] == "previous_period_has_no_valid_measure"


def test_date_analysis_rejects_excessive_calendar_expansion():
    import pandas as pd
    from app.analysis.engine import _date_analysis, AnalysisError
    frame = pd.DataFrame({"Date": ["2000-01-01", "2020-01-01"], "Value": [1, 2]})
    with pytest.raises(AnalysisError, match="safety limit"):
        _date_analysis(frame, ["Date"], ["Value"], "daily", max_periods=100)


def test_historical_line_chart_does_not_plot_synthetic_gaps_as_zero(sales_profile, auto_config):
    import pandas as pd
    from app.analysis.engine import run_analysis
    from app.data.profiling import build_profile
    frame = pd.DataFrame({"Date": ["2026-01-10", "2026-03-10"], "Value": [10.0, 30.0]})
    profile = build_profile(frame)
    config = {
        **auto_config,
        "analysis_mode": "custom",
        "selected_columns": {"numeric": ["Value"], "categorical": [], "datetime": ["Date"], "identifier": [], "text": [], "ignored": []},
        "analysis_modules": {key: key == "date_analysis" for key in auto_config["analysis_modules"]},
        "group_by": [],
        "charts": ["line"],
        "date_granularity": "monthly",
    }
    result = run_analysis(frame, profile, config, "d", "r")
    line = next(chart for chart in result["charts"] if chart["type"] == "line")
    assert line["data"][0]["x"] == ["2026-01", "2026-02", "2026-03"]
    assert line["data"][0]["y"] == [10.0, None, 30.0]



def test_welch_test_does_not_report_a_false_p_value_for_zero_variance_groups():
    import pandas as pd
    from app.analysis.engine import _statistical_tests
    frame = pd.DataFrame({"Group": ["A"] * 5 + ["B"] * 5, "Value": [1.0] * 5 + [2.0] * 5})
    tests = _statistical_tests(frame, ["Value"], ["Group"])
    welch = next(row for row in tests if row["method"] == "Welch independent-samples t-test")
    assert welch["p_value"] is None
    assert welch["p_value_bh_adjusted"] is None
    assert welch["reliability_status"] == "not_estimable_degenerate_variance"
    assert "No inferential p-value" in welch["interpretation"]



def test_custom_question_excludes_unused_categorical_levels():
    import pandas as pd
    from app.analysis.questions import answer_supported_question
    frame = pd.DataFrame({
        "Region": pd.Categorical(["East", "West"], categories=["East", "West", "North"]),
        "Amount": [-10.0, -5.0],
    })
    answer = answer_supported_question(
        "Which Region has the highest total Amount?",
        frame,
        ["Amount"],
        ["Region"],
        [],
    )
    assert answer["supported"] is True
    assert answer["evidence"]["group_value"] == "West"
    assert answer["evidence"]["value"] == -5.0


@pytest.mark.parametrize(
    "values",
    [
        [1.0, 2.0, float("inf"), float("nan")],
        [float("-inf"), 0.0, 2.0, None],
    ],
)
def test_source_missing_and_non_finite_counts_are_distinct_across_outputs(
    values, auto_config
):
    import csv
    import io

    import pandas as pd

    from app.analysis.engine import run_analysis
    from app.data.profiling import build_profile
    from app.exports import export_result_csv
    from app.reporting import build_report

    frame = pd.DataFrame({"Value": values, "Group": ["A", "A", "B", "B"]})
    profile = build_profile(frame)
    config = {
        **auto_config,
        "selected_columns": {
            "numeric": ["Value"],
            "categorical": ["Group"],
            "datetime": [],
            "identifier": [],
            "text": [],
            "ignored": [],
        },
        "group_by": ["Group"],
    }

    result = run_analysis(frame, profile, config, "dataset-edge", "run-edge")
    descriptive = result["statistics"]["descriptive"]["numeric"]["Value"]

    assert profile["missing_cells"] == 1
    assert profile["non_finite_cells"] == 1
    assert result["data_quality"]["missing_cells"] == 1
    assert result["data_quality"]["non_finite_cells"] == 1
    assert descriptive["missing_count"] == 1
    assert descriptive["non_finite_count"] == 1
    assert descriptive["invalid_count"] == 0
    assert descriptive["non_missing_count"] == 2
    assert descriptive["count"] == 2

    report = build_report(
        {"id": "dataset-edge", "filename": "edge.csv", "profile": profile},
        {"id": "run-edge", "config": {}},
        result,
    )
    descriptive_section = next(
        section for section in report["sections"]
        if section["id"] == "descriptive_analysis"
    )
    table = descriptive_section["tables"][0]
    row = dict(zip(table["columns"], table["rows"][0]))
    assert row["Finite count"] == 2
    assert row["Source missing"] == 1
    assert row["Non-finite"] == 1
    assert row["Unparseable"] == 0

    csv_text = export_result_csv(result, "numeric-summary-csv").decode("utf-8-sig")
    csv_row = next(csv.DictReader(io.StringIO(csv_text)))
    assert int(csv_row["missing_count"]) == 1
    assert int(csv_row["non_finite_count"]) == 1
    assert int(csv_row["invalid_count"]) == 0
    assert int(csv_row["non_missing_count"]) == 2



def test_correlation_adjustment_covers_all_pairs_up_to_30_numeric_columns():
    import numpy as np
    import pandas as pd
    from app.analysis.engine import _correlations

    x = np.arange(501, dtype=float)
    frame = pd.DataFrame({
        f"V{index}": x * (index + 1) + np.sin(x * (index + 1) / 7.0)
        for index in range(31)
    })
    columns = list(frame.columns)

    result = _correlations(frame, columns)

    assert len(result["pairs"]) == 30 * 29 // 2 == 435
    assert result["omitted_columns"] == ["V30"]
    assert result["adjustment"]["pearson_tests"] == 435
    assert result["adjustment"]["spearman_tests"] == 435
    assert result["adjustment"]["total_tests"] == 870



def test_three_observation_perfect_spearman_is_descriptive_not_significant():
    import pandas as pd
    from app.analysis.engine import _correlations

    result = _correlations(
        pd.DataFrame({"x": [1, 2, 3], "y": [1, 2, 3]}),
        ["x", "y"],
    )
    pair = result["pairs"][0]

    assert pair["spearman_rho"] == pytest.approx(1.0)
    assert pair["sample_size"] == 3
    assert pair["spearman_p"] is None
    assert pair["spearman_p_bh_adjusted"] is None
    assert pair["pearson_p"] is not None
    assert pair["pearson_p_bh_adjusted"] is not None
    assert pair["inference_status"] == "pearson_available_spearman_suppressed"
    assert "fewer than 501" in pair["p_value_suppression_reason"]
    assert result["adjustment"]["total_tests"] == 1
    assert result["adjustment"]["suppressed_pairs"] == 1


def test_correlation_inference_threshold_suppresses_n500_and_enables_n501(monkeypatch):
    import numpy as np
    import pandas as pd
    from app.analysis import engine

    calls = {"pearson": 0, "spearman": 0}

    def pearsonr(left, right):
        calls["pearson"] += 1
        return 0.8, 0.01

    def spearmanr(left, right):
        calls["spearman"] += 1
        return 0.8, 0.02

    monkeypatch.setattr(engine.stats, "pearsonr", pearsonr)
    monkeypatch.setattr(engine.stats, "spearmanr", spearmanr)

    for sample_size, expected_status in [
        (500, "pearson_available_spearman_suppressed"),
        (501, "pearson_and_spearman_p_values_available"),
    ]:
        values = np.arange(sample_size, dtype=float)
        result = engine._correlations(
            pd.DataFrame({"x": values, "y": values ** 2}),
            ["x", "y"],
        )
        pair = result["pairs"][0]
        assert pair["inference_status"] == expected_status
        if sample_size == 500:
            assert pair["pearson_p"] == pytest.approx(0.01)
            assert pair["spearman_p"] is None
            assert result["adjustment"]["total_tests"] == 1
        else:
            assert pair["pearson_p"] == pytest.approx(0.01)
            assert pair["spearman_p"] == pytest.approx(0.02)
            assert result["adjustment"]["total_tests"] == 2

    assert calls == {"pearson": 2, "spearman": 1}


def test_pairwise_missingness_uses_each_pairs_own_sample_size(monkeypatch):
    import numpy as np
    import pandas as pd
    from app.analysis import engine

    values = np.arange(501, dtype=float)
    frame = pd.DataFrame({
        "A": values,
        "B": values * 2,
        "C": values * 3,
    })
    frame.loc[500, "C"] = np.nan
    monkeypatch.setattr(engine.stats, "pearsonr", lambda left, right: (0.9, 0.01))
    monkeypatch.setattr(engine.stats, "spearmanr", lambda left, right: (0.9, 0.02))

    result = engine._correlations(frame, ["A", "B", "C"])
    by_pair = {(row["column_a"], row["column_b"]): row for row in result["pairs"]}

    assert by_pair[("A", "B")]["sample_size"] == 501
    assert by_pair[("A", "B")]["pearson_p"] == pytest.approx(0.01)
    assert by_pair[("A", "B")]["spearman_p"] == pytest.approx(0.02)
    assert by_pair[("A", "C")]["sample_size"] == 500
    assert by_pair[("A", "C")]["pearson_p"] == pytest.approx(0.01)
    assert by_pair[("A", "C")]["spearman_p"] is None
    assert by_pair[("B", "C")]["sample_size"] == 500
    assert by_pair[("B", "C")]["pearson_p"] == pytest.approx(0.01)
    assert by_pair[("B", "C")]["spearman_p"] is None
    assert result["adjustment"]["pearson_tests"] == 3
    assert result["adjustment"]["spearman_tests"] == 1
    assert result["adjustment"]["total_tests"] == 4


def test_small_sample_ties_non_finite_and_missing_values_never_get_asymptotic_p_values():
    import numpy as np
    import pandas as pd
    from app.analysis.engine import _correlations

    frame = pd.DataFrame({
        "x": [1.0, 1.0, 2.0, 3.0, np.inf, 5.0],
        "y": [2.0, 2.0, 1.0, 4.0, 5.0, np.nan],
    })
    result = _correlations(frame, ["x", "y"])
    assert len(result["pairs"]) == 1
    pair = result["pairs"][0]
    assert pair["sample_size"] == 4
    assert pair["pearson_r"] is not None
    assert pair["spearman_rho"] is not None
    assert pair["pearson_p"] is not None
    assert pair["spearman_p"] is None
    assert pair["inference_status"] == "pearson_available_spearman_suppressed"
