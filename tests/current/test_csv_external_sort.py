import pandas as pd
import pytest

from app.data.readers import DatasetSortUnsupported, read_csv_sorted_page


def reader_options():
    return {
        "max_rows": 100,
        "max_columns": 10,
        "max_total_cells": 1_000,
        "max_file_bytes": 10_000,
        "max_field_chars": 1_000,
        "max_record_bytes": 2_000,
    }


def test_disk_backed_integer_sort_is_stable_and_keeps_nulls_last(tmp_path):
    path = tmp_path / "integer-sort.csv"
    path.write_text("customer,amount\nA,2\nB,1\nC,2\nD,\n", encoding="utf-8")
    frame, total_rows = read_csv_sorted_page(
        path, "csv", sort_by="amount", ascending=True,
        offset=0, limit=10,
        dtype_map={"customer": "object", "amount": "Int64"},
        reader_options=reader_options(), temp_dir=tmp_path,
    )
    assert total_rows == 4
    assert frame["customer"].tolist() == ["B", "A", "C", "D"]
    assert pd.isna(frame.iloc[-1]["amount"])


def test_disk_backed_float_sort_supports_descending_stable_pages(tmp_path):
    path = tmp_path / "float-sort.csv"
    path.write_text("customer,amount\nA,2.5\nB,1.0\nC,2.5\nD,\n", encoding="utf-8")
    frame, total_rows = read_csv_sorted_page(
        path, "csv", sort_by="amount", ascending=False,
        offset=1, limit=2,
        dtype_map={"customer": "object", "amount": "float64"},
        reader_options=reader_options(), temp_dir=tmp_path,
    )
    assert total_rows == 4
    assert frame["customer"].tolist() == ["C", "B"]


def test_disk_backed_sort_applies_filters_before_sort_and_pagination(tmp_path):
    path = tmp_path / "filtered-sort.csv"
    path.write_text("customer,amount\nA,4\nB,1\nC,3\nD,2\n", encoding="utf-8")
    frame, total_rows = read_csv_sorted_page(
        path, "csv", sort_by="amount", ascending=True,
        offset=1, limit=1,
        dtype_map={"customer": "object", "amount": "int64"},
        reader_options=reader_options(),
        transform=lambda chunk: chunk.loc[chunk["amount"] >= 2],
        temp_dir=tmp_path,
    )
    assert total_rows == 3
    assert frame["customer"].tolist() == ["C"]


def test_disk_backed_boolean_sort_handles_nullable_boolean_values(tmp_path):
    path = tmp_path / "boolean-sort.csv"
    path.write_text("customer,active\nA,true\nB,false\nC,\n", encoding="utf-8")
    frame, total_rows = read_csv_sorted_page(
        path, "csv", sort_by="active", ascending=True,
        offset=0, limit=10,
        dtype_map={"customer": "object", "active": "boolean"},
        reader_options=reader_options(), temp_dir=tmp_path,
    )
    assert total_rows == 3
    assert frame["customer"].tolist() == ["B", "A", "C"]


def test_disk_backed_sort_declines_object_columns_to_preserve_inference(tmp_path):
    path = tmp_path / "object-sort.csv"
    path.write_text("label\nbeta\nalpha\n", encoding="utf-8")
    with pytest.raises(DatasetSortUnsupported, match="numeric or boolean"):
        read_csv_sorted_page(
            path, "csv", sort_by="label", ascending=True,
            offset=0, limit=10,
            dtype_map={"label": "object"},
            reader_options=reader_options(), temp_dir=tmp_path,
        )


def test_disk_backed_sort_rejects_source_change_between_index_and_page_pass(tmp_path):
    from app.data.readers import DatasetReadError

    path = tmp_path / "mutated-source.csv"
    path.write_text("customer,amount\nA,2\nB,1\nC,3\n", encoding="utf-8")
    calls = 0

    def mutate_after_index_pass(frame):
        nonlocal calls
        calls += 1
        if calls == 2:
            # Keep the row count and file length unchanged while altering a sort key.
            path.write_text("customer,amount\nA,9\nB,1\nC,3\n", encoding="utf-8")
        return frame

    with pytest.raises(DatasetReadError, match="changed while the sorted page was being prepared"):
        read_csv_sorted_page(
            path,
            "csv",
            sort_by="amount",
            ascending=True,
            offset=0,
            limit=2,
            dtype_map={"customer": "object", "amount": "int64"},
            reader_options=reader_options(),
            transform=mutate_after_index_pass,
            temp_dir=tmp_path,
        )


def test_disk_backed_sorted_export_matches_pandas_sorted_csv_with_filters(tmp_path):
    import io
    import csv
    from app.data.readers import iter_csv_sorted_export
    from app.exports import iter_frame_csv

    path = tmp_path / "sorted-export.csv"
    path.write_text(
        'customer,amount,notes,formula\n'
        'A,2,"line one\nline two",=1+1\n'
        'B,1,plain,normal\n'
        'C,2,"contains,comma",@SUM(A1:A2)\n'
        'D,,missing,+1\n',
        encoding="utf-8",
    )
    options = reader_options()
    dtypes = {
        "customer": "object",
        "amount": "Int64",
        "notes": "object",
        "formula": "object",
    }
    columns = ["customer", "amount", "formula"]
    streamed = b"".join(
        iter_csv_sorted_export(
            path,
            "csv",
            sort_by="amount",
            ascending=True,
            columns=columns,
            dtype_map=dtypes,
            reader_options=options,
            transform=lambda frame: frame.loc[frame["customer"] != "B"],
            temp_dir=tmp_path,
        )
    )

    baseline = pd.read_csv(path, dtype=dtypes, low_memory=False)
    baseline = baseline.loc[baseline["customer"] != "B"]
    baseline = baseline.sort_values(
        "amount", ascending=True, na_position="last", kind="mergesort"
    )[columns]
    expected = b"".join(iter_frame_csv(baseline))
    assert streamed == expected

    parsed = list(csv.reader(io.StringIO(streamed.decode("utf-8-sig"))))
    assert [row[0] for row in parsed[1:]] == ["A", "C", "D"]
    assert parsed[1][2] == "'=1+1"
    assert parsed[2][2] == "'@SUM(A1:A2)"


def test_disk_backed_sorted_export_supports_descending_and_header_only(tmp_path):
    from app.data.readers import iter_csv_sorted_export

    path = tmp_path / "descending-export.csv"
    path.write_text("name,amount\nA,2.5\nB,1.0\nC,3.0\n", encoding="utf-8")
    options = reader_options() | {"max_rows": 100}
    output = b"".join(
        iter_csv_sorted_export(
            path,
            "csv",
            sort_by="amount",
            ascending=False,
            columns=["name", "amount"],
            dtype_map={"name": "object", "amount": "float64"},
            reader_options=options,
            transform=lambda frame: frame.loc[frame["amount"] > 10],
            temp_dir=tmp_path,
        )
    )
    assert output.startswith(b"\xef\xbb\xbfname,amount\r\n")
    assert output.count(b"\r\n") == 1


def test_disk_backed_sorted_export_declines_object_sort_columns(tmp_path):
    from app.data.readers import iter_csv_sorted_export, DatasetSortUnsupported

    path = tmp_path / "object-sort-export.csv"
    path.write_text("name,amount\nbeta,2\nalpha,1\n", encoding="utf-8")
    with pytest.raises(DatasetSortUnsupported, match="numeric or boolean"):
        b"".join(
            iter_csv_sorted_export(
                path,
                "csv",
                sort_by="name",
                ascending=True,
                columns=["name", "amount"],
                dtype_map={"name": "object", "amount": "int64"},
                reader_options=reader_options(),
                temp_dir=tmp_path,
            )
        )



def test_disk_backed_sorted_export_enforces_temporary_database_limit(tmp_path):
    from app.data.readers import DatasetReadError, iter_csv_sorted_export

    path = tmp_path / "spool-limit.csv"
    path.write_text(
        "name,amount\n"
        + "".join(f"{'x' * 90 + str(index)}, {index}\n".replace(", ", ",") for index in range(250)),
        encoding="utf-8",
    )
    options = reader_options() | {
        "max_rows": 500,
        "max_total_cells": 1_000,
        "max_file_bytes": 100_000,
        "max_field_chars": 1_000,
        "max_record_bytes": 2_000,
    }
    with pytest.raises(DatasetReadError, match="temporary-database limit"):
        b"".join(
            iter_csv_sorted_export(
                path,
                "csv",
                sort_by="amount",
                ascending=True,
                columns=["name", "amount"],
                dtype_map={"name": "object", "amount": "int64"},
                reader_options=options,
                temp_dir=tmp_path,
                max_spool_bytes=16 * 1024,
            )
        )


def test_disk_backed_text_sort_is_stable_and_uses_unicode_binary_order(tmp_path):
    path = tmp_path / "text-sort.csv"
    path.write_text("label\\nbeta\\nalpha\\nä\\nalpha\\n", encoding="utf-8")
    frame, total_rows = read_csv_sorted_page(
        path,
        "csv",
        sort_by="label",
        ascending=True,
        offset=0,
        limit=10,
        dtype_map={"label": "object"},
        reader_options=reader_options(),
        temp_dir=tmp_path,
    )
    assert total_rows == 4
    assert frame["label"].tolist() == ["alpha", "alpha", "beta", "ä"]


def test_disk_backed_text_sort_declines_non_string_transform_values(tmp_path):
    path = tmp_path / "mixed-object-sort.csv"
    path.write_text("label\\nbeta\\nalpha\\n", encoding="utf-8")
    with pytest.raises(DatasetSortUnsupported, match="non-string values"):
        read_csv_sorted_page(
            path,
            "csv",
            sort_by="label",
            ascending=True,
            offset=0,
            limit=10,
            dtype_map={"label": "object"},
            reader_options=reader_options(),
            transform=lambda frame: frame.assign(label=[1, "alpha"][:len(frame)]),
            temp_dir=tmp_path,
        )


def test_disk_backed_text_sorted_export_preserves_stable_order_and_formula_safety(tmp_path):
    from app.data.readers import iter_csv_sorted_export
    from app.exports import iter_frame_csv

    path = tmp_path / "text-sort-export.csv"
    path.write_text(
        "label,amount\\n"
        "beta,2\\n"
        "alpha,1\\n"
        "@formula,3\\n"
        "alpha,4\\n",
        encoding="utf-8",
    )
    streamed = b"".join(
        iter_csv_sorted_export(
            path,
            "csv",
            sort_by="label",
            ascending=True,
            columns=["label", "amount"],
            dtype_map={"label": "object", "amount": "int64"},
            reader_options=reader_options(),
            temp_dir=tmp_path,
        )
    )
    baseline = pd.DataFrame({
        "label": ["beta", "alpha", "@formula", "alpha"],
        "amount": [2, 1, 3, 4],
    }).sort_values("label", kind="mergesort")[["label", "amount"]]
    assert streamed == b"".join(iter_frame_csv(baseline))
