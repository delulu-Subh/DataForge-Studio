def test_profile_detects_dimensions_and_roles(sales_frame, sales_profile):
    assert sales_profile["row_count"] == 10
    assert sales_profile["column_count"] == 6
    assert "Amount" in sales_profile["column_roles"]["numeric"]
    assert "Category" in sales_profile["column_roles"]["categorical"]
    assert "OrderDate" in sales_profile["column_roles"]["datetime"]
    assert "OrderID" in sales_profile["column_roles"]["identifier"]


def test_profile_counts_missing_and_duplicates():
    import pandas as pd
    from app.data.profiling import build_profile
    frame = pd.DataFrame({"x": [1, 1, 2, None], "group": ["a", "a", "b", "c"]})
    profile = build_profile(frame)
    assert profile["missing_cells"] == 1
    assert profile["duplicate_rows"] == 1
    assert profile["columns"][0]["missing_count"] == 1


def test_numeric_strings_are_suggested_as_numeric():
    import pandas as pd
    from app.data.profiling import build_profile
    profile = build_profile(pd.DataFrame({"Amount": ["1.5", "2.5", "3.5"]}))
    assert profile["column_roles"]["numeric"] == ["Amount"]


def test_default_analysis_excludes_identifier_columns(sales_profile):
    from app.analysis.validators import default_config
    config=default_config(sales_profile)
    assert config["selected_columns"]["identifier"] == []
    assert "OrderID" in config["selected_columns"]["ignored"]


def test_profile_handles_nested_json_values():
    import pandas as pd
    from app.data.profiling import build_profile
    frame = pd.DataFrame({"Order": [1, 2, 3], "Attributes": [{"colour":"red"}, {"colour":"blue"}, {"colour":"red"}], "Tags": [["new", "sale"], ["sale"], []]})
    profile = build_profile(frame)
    roles = {column["name"]:column["role"] for column in profile["columns"]}
    assert roles["Attributes"] == "text"
    assert roles["Tags"] == "text"
    assert profile["sample_rows"][0]["Attributes"] == {"colour":"red"}


def test_default_configuration_suggests_low_cardinality_grouping(sales_profile):
    from app.analysis.validators import default_config
    config=default_config(sales_profile)
    assert config["group_by"] == ["Category"]


def test_identifier_name_detection_does_not_misclassify_numeric_words():
    import pandas as pd
    from app.data.profiling import build_profile

    profile = build_profile(pd.DataFrame({
        "validity": [0.1, 0.2, 0.3, 0.4],
        "CustomerID": [1001, 1002, 1003, 1004],
    }))
    roles = {column["name"]: column["role"] for column in profile["columns"]}
    assert roles["validity"] == "numeric"
    assert roles["CustomerID"] == "identifier"


def test_profile_counts_non_finite_numeric_values_separately_from_missing():
    import numpy as np
    import pandas as pd
    from app.data.profiling import build_profile

    profile = build_profile(pd.DataFrame({"Amount": [10.0, np.inf, -np.inf, np.nan]}))
    assert profile["missing_cells"] == 1
    assert profile["non_finite_cells"] == 2
    assert profile["non_finite_by_column"] == {"Amount": 2}
    amount = next(column for column in profile["columns"] if column["name"] == "Amount")
    assert amount["statistics"]["mean"] == 10.0
    assert amount["non_finite_count"] == 2


def test_profile_serializes_pandas_nullable_values():
    import pandas as pd
    from app.data.profiling import build_profile

    frame = pd.DataFrame({"Label": pd.Series(["East", pd.NA, "West"], dtype="string")})
    profile = build_profile(frame)
    assert profile["sample_rows"][1]["Label"] is None


def test_profile_sample_rows_convert_infinity_to_json_null():
    import numpy as np
    import pandas as pd
    from app.data.profiling import build_profile

    profile = build_profile(pd.DataFrame({"Amount": [1.0, np.inf]}))
    assert profile["sample_rows"][1]["Amount"] is None
