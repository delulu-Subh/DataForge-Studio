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
