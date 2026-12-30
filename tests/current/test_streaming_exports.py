import pandas as pd

from app.exports import export_frame_csv, iter_frame_csv


def test_streaming_frame_csv_matches_compatibility_export():
    frame = pd.DataFrame({
        "name": ["Ada", "Linus", "Grace"],
        "formula": ["=1+1", "ordinary", "@SUM(A1:A2)"],
        "amount": [1.25, 2.5, 3.75],
    })
    streamed = b"".join(iter_frame_csv(frame, flush_bytes=8))
    assert streamed == export_frame_csv(frame)
    assert streamed.startswith(b"\\xef\\xbb\\xbf")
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
