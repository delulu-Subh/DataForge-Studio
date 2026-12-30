import pandas as pd
import pytest

from app.exports import export_frame_csv, iter_frame_csv


def test_streaming_frame_csv_matches_compatibility_export():
    frame = pd.DataFrame({
        "name": ["Ada", "Linus", "Grace"],
        "formula": ["=1+1", "ordinary", "@SUM(A1:A2)"],
        "amount": [1.25, 2.5, 3.75],
    })
    streamed = b"".join(iter_frame_csv(frame, flush_bytes=8))
    assert streamed == export_frame_csv(frame)
    assert streamed.startswith(b"\xef\xbb\xbf")
    assert b"'=1+1" in streamed
    assert b"'@SUM(A1:A2)" in streamed


def test_streaming_frame_csv_rejects_invalid_flush_size():
    frame = pd.DataFrame({"x": [1]})
    try:
        list(iter_frame_csv(frame, flush_bytes=0))
    except ValueError as exc:
        assert "positive integer" in str(exc)
    else:
        raise AssertionError("Expected invalid flush size to fail.")



def test_csv_chunks_and_single_header_match_full_export(tmp_path):
    from app.data.readers import iter_csv_chunks, read_dataset

    path = tmp_path / "many-rows.csv"
    path.write_text(
        "id,value,formula\n"
        + "".join(
            f"{index},value-{index},"
            + ("=1+1" if index == 3 else f"plain-{index}")
            + "\n"
            for index in range(53)
        ),
        encoding="utf-8",
    )
    kwargs = {
        "max_rows": 100,
        "max_columns": 3,
        "max_total_cells": 300,
        "max_file_bytes": 20_000,
        "max_field_chars": 100,
        "max_record_bytes": 1_000,
    }
    chunks = iter_csv_chunks(path, "csv", chunk_size=7, dtype_map={"id": "int64", "value": "object", "formula": "object"}, **kwargs)
    streamed_parts = []
    first = True
    for chunk in chunks:
        streamed_parts.extend(
            iter_frame_csv(
                chunk,
                flush_bytes=32,
                include_bom=first,
                include_header=first,
            )
        )
        first = False
    streamed = b"".join(streamed_parts)
    legacy = export_frame_csv(read_dataset(path, max_rows=100))
    assert streamed == legacy
    assert streamed.count(b"\xef\xbb\xbf") == 1
    assert streamed.count(b"id,value,formula") == 1
    assert b"'=1+1" in streamed


def test_csv_chunk_iterator_preflights_before_yielding_any_chunk(tmp_path, monkeypatch):
    from app.data.readers import iter_csv_chunks, DatasetReadError

    path = tmp_path / "oversized.csv"
    path.write_text("a,b,c\n1,2,3\n", encoding="utf-8")

    def pandas_must_not_run(*args, **kwargs):
        raise AssertionError("Preflight should reject before opening Pandas chunks.")

    monkeypatch.setattr(pd, "read_csv", pandas_must_not_run)
    with pytest.raises(DatasetReadError, match="limit of 2 columns"):
        iter_csv_chunks(
            path,
            "csv",
            max_rows=100,
            max_columns=2,
            max_total_cells=1_000,
            max_file_bytes=1_000,
            max_field_chars=100,
            max_record_bytes=1_000,
        )


def test_serialize_csv_row_matches_single_row_streamed_export():
    from app.exports import serialize_csv_row

    frame = pd.DataFrame([["=SUM(A1:A2)", "line one\nline two", 3.5]], columns=["formula", "notes", "amount"])
    expected = b"".join(iter_frame_csv(frame, include_bom=False, include_header=False))
    assert serialize_csv_row(frame.iloc[0].tolist()) == expected
