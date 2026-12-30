import pandas as pd
import pytest
from app.data.readers import read_dataset, DatasetReadError


def test_csv_reader_detects_delimiter(tmp_path):
    path=tmp_path/"sample.csv"
    path.write_text("name;amount\nA;10\nB;20\n",encoding="utf-8")
    frame=read_dataset(path)
    assert frame.shape==(2,2)
    assert frame["amount"].tolist()==[10,20]


def test_tsv_reader(tmp_path):
    path=tmp_path/"sample.tsv"
    path.write_text("name\tamount\nA\t10\n",encoding="utf-8")
    frame=read_dataset(path)
    assert frame.iloc[0]["name"]=="A"


def test_jsonl_reader(tmp_path):
    path=tmp_path/"sample.jsonl"
    path.write_text('{"name":"A","amount":10}\n{"name":"B","amount":20}\n',encoding="utf-8")
    frame=read_dataset(path)
    assert len(frame)==2
    assert frame["amount"].sum()==30


def test_row_limit_rejects_excess(tmp_path):
    path=tmp_path/"sample.csv"
    path.write_text("x\n1\n2\n3\n",encoding="utf-8")
    with pytest.raises(DatasetReadError,match="exceeds"):
        read_dataset(path,max_rows=2)


def test_unsupported_extension_rejected(tmp_path):
    path=tmp_path/"sample.exe"
    path.write_text("x",encoding="utf-8")
    with pytest.raises(DatasetReadError,match="Unsupported"):
        read_dataset(path)


def test_header_only_csv_is_rejected(tmp_path):
    path=tmp_path/"empty.csv"
    path.write_text("Amount,Category\n",encoding="utf-8")
    from app.data.readers import DatasetReadError
    with pytest.raises(DatasetReadError,match="no data rows"):
        read_dataset(path,"csv",max_rows=100)


def test_row_limited_json_array_is_streamed_and_rejects_excess(tmp_path):
    path = tmp_path / "records.json"
    path.write_text(
        '[{"name":"A","amount":10},{"name":"B","amount":20},{"name":"C","amount":30}]',
        encoding="utf-8",
    )
    with pytest.raises(DatasetReadError, match="exceeds the configured limit of 2 rows"):
        read_dataset(path, max_rows=2)


def test_row_limited_json_data_object_is_streamed(tmp_path):
    path = tmp_path / "records.json"
    path.write_text(
        '{"metadata":{"source":"test"},"data":[{"name":"A","amount":10},{"name":"B","amount":20}]}',
        encoding="utf-8",
    )
    frame = read_dataset(path, max_rows=2)
    assert frame.to_dict(orient="records") == [
        {"name": "A", "amount": 10},
        {"name": "B", "amount": 20},
    ]


def test_row_limited_json_object_without_data_array_fails_closed(tmp_path):
    path = tmp_path / "records.json"
    path.write_text('{"metadata":{"source":"test"}}', encoding="utf-8")
    with pytest.raises(DatasetReadError, match="top-level 'data' array"):
        read_dataset(path, max_rows=2)


def test_parquet_reader_caps_materialized_batches_before_dataframe_conversion(tmp_path, monkeypatch):
    """A configured Parquet row cap must bound Arrow materialization itself."""
    import sys
    import types

    path = tmp_path / "bounded.parquet"
    path.write_bytes(b"mock parquet marker")
    observed = {"batch_size": None, "converted_rows": 0, "batches_yielded": 0}

    class FakeBatch:
        def __init__(self, values):
            self.values = list(values)
            self.num_rows = len(self.values)

        def slice(self, offset, length):
            return FakeBatch(self.values[offset : offset + length])

    class FakeTable:
        @staticmethod
        def from_batches(batches, schema=None):
            values = [value for batch in batches for value in batch.values]
            observed["converted_rows"] = len(values)
            return FakeTable(values)

        def __init__(self, values):
            self.values = values

        def to_pandas(self):
            return pd.DataFrame({"value": self.values})

    class FakeParquetFile:
        schema_arrow = object()

        def __init__(self, source):
            self.source = source

        def iter_batches(self, batch_size):
            observed["batch_size"] = batch_size
            for values in ([1, 2], [3, 4], [5, 6]):
                observed["batches_yielded"] += 1
                yield FakeBatch(values)

    fake_pa = types.ModuleType("pyarrow")
    fake_pa.Table = FakeTable
    fake_pq = types.ModuleType("pyarrow.parquet")
    fake_pq.ParquetFile = FakeParquetFile
    fake_pa.parquet = fake_pq
    monkeypatch.setitem(sys.modules, "pyarrow", fake_pa)
    monkeypatch.setitem(sys.modules, "pyarrow.parquet", fake_pq)

    with pytest.raises(DatasetReadError, match="exceeds the configured limit of 2 rows"):
        read_dataset(path, extension="parquet", max_rows=2)

    assert observed["batch_size"] == 3
    assert observed["converted_rows"] == 3
    assert observed["batches_yielded"] == 2


def test_arrow_ipc_uses_bounded_dataset_scanner(tmp_path, monkeypatch):
    """Arrow IPC file scans must request bounded batches before pandas conversion."""
    import sys
    import types

    path = tmp_path / "bounded.arrow"
    path.write_bytes(b"mock arrow marker")
    observed = {"batch_size": None, "converted_rows": 0}

    class FakeBatch:
        def __init__(self, values):
            self.values = list(values)
            self.num_rows = len(self.values)

        def slice(self, offset, length):
            return FakeBatch(self.values[offset : offset + length])

    class FakeTable:
        @staticmethod
        def from_batches(batches, schema=None):
            values = [value for batch in batches for value in batch.values]
            observed["converted_rows"] = len(values)
            return FakeTable(values)

        def __init__(self, values):
            self.values = values

        def to_pandas(self):
            return pd.DataFrame({"value": self.values})

    class FakeScanner:
        def to_batches(self):
            yield FakeBatch([1, 2, 3, 4])
            yield FakeBatch([5, 6])

    class FakeDataset:
        schema = object()

        def scanner(self, batch_size):
            observed["batch_size"] = batch_size
            return FakeScanner()

    fake_pa = types.ModuleType("pyarrow")
    fake_pa.Table = FakeTable
    fake_pa.ArrowInvalid = type("ArrowInvalid", (Exception,), {})
    fake_pa.ArrowTypeError = type("ArrowTypeError", (Exception,), {})
    fake_ds = types.ModuleType("pyarrow.dataset")
    fake_ds.dataset = lambda source, format: FakeDataset()
    fake_ipc = types.ModuleType("pyarrow.ipc")
    fake_pa.dataset = fake_ds
    fake_pa.ipc = fake_ipc
    monkeypatch.setitem(sys.modules, "pyarrow", fake_pa)
    monkeypatch.setitem(sys.modules, "pyarrow.dataset", fake_ds)
    monkeypatch.setitem(sys.modules, "pyarrow.ipc", fake_ipc)

    with pytest.raises(DatasetReadError, match="exceeds the configured limit of 2 rows"):
        read_dataset(path, extension="arrow", max_rows=2)

    assert observed["batch_size"] == 3
    assert observed["converted_rows"] == 3


def test_column_limit_rejects_wide_dataset(tmp_path):
    path = tmp_path / "wide.csv"
    path.write_text("a,b,c\\n1,2,3\\n", encoding="utf-8")
    with pytest.raises(DatasetReadError, match="configured limit of 2 columns"):
        read_dataset(path, max_columns=2)


def test_total_cell_limit_rejects_large_table(tmp_path):
    path = tmp_path / "cells.csv"
    path.write_text("a,b\\n1,2\\n3,4\\n", encoding="utf-8")
    with pytest.raises(DatasetReadError, match="configured limit of 3 cells"):
        read_dataset(path, max_total_cells=3)
