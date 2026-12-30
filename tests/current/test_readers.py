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
    path.write_text("a,b,c\n1,2,3\n", encoding="utf-8")
    with pytest.raises(DatasetReadError, match="configured limit of 2 columns"):
        read_dataset(path, max_columns=2)


def test_total_cell_limit_rejects_large_table(tmp_path):
    path = tmp_path / "cells.csv"
    path.write_text("a,b\n1,2\n3,4\n", encoding="utf-8")
    with pytest.raises(DatasetReadError, match="configured limit of 3 cells"):
        read_dataset(path, max_total_cells=3)


def test_csv_column_preflight_rejects_before_pandas_allocation(tmp_path, monkeypatch):
    path = tmp_path / "wide-preflight.csv"
    path.write_text("a,b,c\n1,2,3\n", encoding="utf-8")

    def pandas_must_not_run(*args, **kwargs):
        raise AssertionError("Pandas must not run before column preflight.")

    monkeypatch.setattr(pd, "read_csv", pandas_must_not_run)
    with pytest.raises(DatasetReadError, match="limit of 2 columns"):
        read_dataset(path, max_columns=2)


def test_csv_field_size_limit_rejects_before_dataframe_parse(tmp_path):
    path = tmp_path / "large-field.csv"
    path.write_text("value\n" + ("x" * 100) + "\n", encoding="utf-8")
    with pytest.raises(DatasetReadError, match="field exceeds the configured size limit"):
        read_dataset(path, max_field_chars=16)


def test_csv_logical_record_byte_limit_is_enforced(tmp_path):
    path = tmp_path / "large-record.csv"
    path.write_text("a,b\n" + ("x" * 60) + ",1\n", encoding="utf-8")
    with pytest.raises(DatasetReadError, match="record exceeds the configured"):
        read_dataset(path, max_record_bytes=24)


def test_csv_total_cell_limit_is_checked_during_preflight(tmp_path, monkeypatch):
    path = tmp_path / "too-many-cells.csv"
    path.write_text("a,b\n1,2\n3,4\n", encoding="utf-8")

    def pandas_must_not_run(*args, **kwargs):
        raise AssertionError("Pandas must not run before cell preflight.")

    monkeypatch.setattr(pd, "read_csv", pandas_must_not_run)
    with pytest.raises(DatasetReadError, match="limit of 3 cells"):
        read_dataset(path, max_total_cells=3)


def test_json_record_size_limit_rejects_before_dataframe_creation(tmp_path):
    path = tmp_path / "oversized-record.json"
    path.write_text('[{"value":"' + ("x" * 200) + '"}]', encoding="utf-8")
    with pytest.raises(DatasetReadError, match="character record limit"):
        read_dataset(path, max_rows=10, max_record_bytes=40)


def test_json_cell_limit_uses_union_of_irregular_record_columns(tmp_path):
    path = tmp_path / "irregular.json"
    path.write_text(
        '[{"a":1,"b":2},{"a":3,"c":4}]',
        encoding="utf-8",
    )
    with pytest.raises(DatasetReadError, match="limit of 5 cells"):
        read_dataset(path, max_rows=10, max_total_cells=5)


def test_jsonl_column_preflight_rejects_before_pandas(tmp_path, monkeypatch):
    path = tmp_path / "wide.jsonl"
    path.write_text('{"a":1,"b":2}\n{"c":3}\n', encoding="utf-8")

    def pandas_must_not_run(*args, **kwargs):
        raise AssertionError("Pandas must not run before JSONL preflight.")

    monkeypatch.setattr(pd, "read_json", pandas_must_not_run)
    with pytest.raises(DatasetReadError, match="limit of 2 columns"):
        read_dataset(path, max_columns=2)


def test_jsonl_record_byte_limit_is_enforced(tmp_path):
    path = tmp_path / "large-line.jsonl"
    path.write_text('{"value":"' + ("x" * 100) + '"}\n', encoding="utf-8")
    with pytest.raises(DatasetReadError, match="record exceeds the configured"):
        read_dataset(path, max_record_bytes=32)


def test_xlsx_zip_expansion_limit_is_checked_before_openpyxl(tmp_path, monkeypatch):
    import zipfile

    path = tmp_path / "expanded.xlsx"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/worksheets/sheet1.xml", "x" * 10_000)

    def pandas_must_not_run(*args, **kwargs):
        raise AssertionError("Pandas must not run before ZIP preflight.")

    monkeypatch.setattr(pd, "read_excel", pandas_must_not_run)
    with pytest.raises(DatasetReadError, match="expands beyond"):
        read_dataset(path, extension="xlsx", max_expanded_bytes=1_000)


def test_xlsx_column_dimensions_reject_before_pandas(tmp_path, monkeypatch):
    from openpyxl import Workbook

    path = tmp_path / "wide.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["a", "b", "c"])
    sheet.append([1, 2, 3])
    workbook.save(path)
    workbook.close()

    def pandas_must_not_run(*args, **kwargs):
        raise AssertionError("Pandas must not run before worksheet dimension checks.")

    monkeypatch.setattr(pd, "read_excel", pandas_must_not_run)
    with pytest.raises(DatasetReadError, match="limit of 2 columns"):
        read_dataset(path, max_columns=2)


def test_file_size_limit_is_checked_before_format_dispatch(tmp_path, monkeypatch):
    path = tmp_path / "large.csv"
    path.write_text("a\n" + ("x" * 100), encoding="utf-8")

    def pandas_must_not_run(*args, **kwargs):
        raise AssertionError("Pandas must not run after file-size rejection.")

    monkeypatch.setattr(pd, "read_csv", pandas_must_not_run)
    with pytest.raises(DatasetReadError, match="upload limit of 10 bytes"):
        read_dataset(path, max_file_bytes=10)


def test_parquet_metadata_width_rejects_before_batch_reads(tmp_path, monkeypatch):
    import sys
    import types

    path = tmp_path / "wide.parquet"
    path.write_bytes(b"fake parquet")

    class Metadata:
        num_columns = 4
        num_rows = 10
        num_row_groups = 1

        @staticmethod
        def row_group(index):
            return types.SimpleNamespace(total_byte_size=100)

    class FakeParquetFile:
        metadata = Metadata()
        schema_arrow = object()

        def __init__(self, source):
            self.source = source

        def iter_batches(self, batch_size):
            raise AssertionError("Parquet batches must not be read after metadata rejection.")

    fake_pa = types.ModuleType("pyarrow")
    fake_pq = types.ModuleType("pyarrow.parquet")
    fake_pq.ParquetFile = FakeParquetFile
    fake_pa.parquet = fake_pq
    monkeypatch.setitem(sys.modules, "pyarrow", fake_pa)
    monkeypatch.setitem(sys.modules, "pyarrow.parquet", fake_pq)

    with pytest.raises(DatasetReadError, match="limit of 2 columns"):
        read_dataset(path, extension="parquet", max_columns=2)


def test_json_record_spanning_multiple_chunks_is_decoded_correctly(tmp_path):
    path = tmp_path / "chunked-record.json"
    value = "x" * 70_000
    path.write_text(
        '[{"name":"large","payload":"' + value + '"}]',
        encoding="utf-8",
    )
    frame = read_dataset(
        path,
        max_rows=1,
        max_record_bytes=100_000,
        max_total_cells=2,
    )
    assert frame.loc[0, "name"] == "large"
    assert len(frame.loc[0, "payload"]) == 70_000


def test_csv_page_reader_returns_requested_slice_using_chunks(tmp_path, monkeypatch):
    from app.data.readers import read_csv_page

    path = tmp_path / "paged.csv"
    path.write_text(
        "id,value\n" + "".join(f"{index},v{index}\n" for index in range(100)),
        encoding="utf-8",
    )
    calls = []
    original = pd.read_csv

    def tracked_read_csv(*args, **kwargs):
        calls.append(dict(kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(pd, "read_csv", tracked_read_csv)
    frame, total_rows = read_csv_page(
        path,
        "csv",
        offset=37,
        limit=8,
        max_rows=100,
        max_columns=2,
        max_total_cells=200,
        max_file_bytes=10_000,
        max_field_chars=100,
        max_record_bytes=1_000,
    )
    assert total_rows == 100
    assert frame["id"].tolist() == list(range(37, 45))
    assert frame["value"].tolist() == [f"v{index}" for index in range(37, 45)]
    assert len(calls) == 1
    assert calls[0]["chunksize"] == 8
    assert "nrows" not in calls[0]


def test_csv_page_reader_preserves_duplicate_header_normalization(tmp_path):
    from app.data.readers import read_csv_page

    path = tmp_path / "duplicate-header.csv"
    path.write_text("name,value,value\nA,1,10\nB,2,20\n", encoding="utf-8")
    frame, total_rows = read_csv_page(
        path,
        "csv",
        offset=0,
        limit=1,
        max_rows=10,
        max_columns=3,
        max_total_cells=30,
        max_file_bytes=1_000,
        max_field_chars=100,
        max_record_bytes=1_000,
    )
    assert total_rows == 2
    assert list(frame.columns) == ["name", "value", "value.1"]
    assert frame.iloc[0].to_dict() == {"name": "A", "value": 1, "value.1": 10}


def test_csv_page_reader_returns_empty_page_with_schema_past_end(tmp_path):
    from app.data.readers import read_csv_page

    path = tmp_path / "past-end.csv"
    path.write_text("a,b\n1,2\n", encoding="utf-8")
    frame, total_rows = read_csv_page(
        path,
        "csv",
        offset=10,
        limit=5,
        max_rows=10,
        max_columns=2,
        max_total_cells=20,
        max_file_bytes=1_000,
        max_field_chars=100,
        max_record_bytes=1_000,
    )
    assert total_rows == 1
    assert frame.empty
    assert list(frame.columns) == ["a", "b"]


def test_csv_chunked_header_mangling_matches_pandas_when_names_collide(tmp_path):
    from app.data.readers import read_csv_page

    path = tmp_path / "colliding-header.csv"
    path.write_text("a,a,a.1\n1,2,3\n", encoding="utf-8")
    frame, total_rows = read_csv_page(
        path,
        "csv",
        offset=0,
        limit=5,
        max_rows=10,
        max_columns=3,
        max_total_cells=30,
        max_file_bytes=1_000,
        max_field_chars=100,
        max_record_bytes=1_000,
    )
    assert total_rows == 1
    assert list(frame.columns) == ["a", "a.2", "a.1"]


def test_csv_chunked_page_preserves_global_object_dtype_for_mixed_column(tmp_path):
    from app.data.readers import read_csv_page

    path = tmp_path / "mixed-values.csv"
    path.write_text("mixed,amount\n1,10\n2,20\ntext,30\n", encoding="utf-8")
    full = read_dataset(path, max_rows=10)
    assert str(full["mixed"].dtype) == "object"

    page, _ = read_csv_page(
        path,
        "csv",
        offset=0,
        limit=2,
        max_rows=10,
        max_columns=2,
        max_total_cells=20,
        max_file_bytes=1_000,
        max_field_chars=100,
        max_record_bytes=1_000,
        dtype_map={"mixed": "object", "amount": "int64"},
    )
    assert page["mixed"].tolist() == full.iloc[:2]["mixed"].tolist()
    assert [type(value) for value in page["mixed"]] == [
        type(value) for value in full.iloc[:2]["mixed"]
    ]



def test_xlsx_archive_compression_ratio_is_checked_from_actual_member_stream(tmp_path):
    import zipfile
    from app.data.readers import _preflight_zip_container, DatasetReadError

    path = tmp_path / "high-ratio.xlsx"
    payload = b"0" * (4 * 1024 * 1024)
    with zipfile.ZipFile(
        path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9
    ) as archive:
        archive.writestr("xl/worksheets/sheet1.xml", payload)

    with pytest.raises(DatasetReadError, match="unsafe compression ratio"):
        _preflight_zip_container(
            path,
            max_archive_entries=100,
            max_expanded_bytes=8 * 1024 * 1024,
            max_compression_ratio=10,
        )


def test_xlsx_actual_decompressed_size_is_bounded_before_openpyxl(tmp_path):
    import zipfile
    from app.data.readers import _preflight_zip_container, DatasetReadError

    path = tmp_path / "expanded-stream.xlsx"
    payload = b"data-row," * (256 * 1024)
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/worksheets/sheet1.xml", payload)

    with pytest.raises(DatasetReadError, match="expands beyond"):
        _preflight_zip_container(
            path,
            max_archive_entries=100,
            max_expanded_bytes=1024,
            max_compression_ratio=10_000,
        )



def test_xlsx_preflight_catches_understated_central_directory_expansion(tmp_path):
    import struct
    import zipfile
    from app.data.readers import _preflight_zip_container, DatasetReadError

    path = tmp_path / "understated-size.xlsx"
    payload = b"X" * (2 * 1024 * 1024)
    with zipfile.ZipFile(
        path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9
    ) as archive:
        archive.writestr("xl/worksheets/sheet1.xml", payload)

    raw = bytearray(path.read_bytes())
    central_header = raw.rfind(b"PK\x01\x02")
    assert central_header >= 0
    # Understate only the central-directory uncompressed-size field while
    # preserving the actual local header and DEFLATE stream.
    struct.pack_into("<I", raw, central_header + 24, 1)
    path.write_bytes(raw)

    with pytest.raises(DatasetReadError, match="decompressed-byte safety limit"):
        _preflight_zip_container(
            path,
            max_archive_entries=100,
            max_expanded_bytes=1024,
            max_compression_ratio=100_000,
        )



def test_parquet_page_materializes_only_the_requested_batch_slice(tmp_path, monkeypatch):
    import sys
    import types
    from app.data.readers import read_parquet_page

    path = tmp_path / "paged.parquet"
    path.write_bytes(b"mock parquet marker")
    observed = {"batch_size": None, "batches_yielded": 0, "converted_rows": 0}

    class FakeBatch:
        def __init__(self, values):
            self.values = list(values)
            self.num_rows = len(self.values)

        def slice(self, offset, length):
            return FakeBatch(self.values[offset:offset + length])

    class FakeMetadata:
        num_columns = 1
        num_rows = 8
        num_row_groups = 1

        def row_group(self, index):
            return types.SimpleNamespace(total_byte_size=64)

    class FakeSchema:
        num_fields = 1

    class FakeParquetFile:
        metadata = FakeMetadata()
        schema_arrow = FakeSchema()

        def __init__(self, source):
            self.source = source

        def iter_batches(self, batch_size):
            observed["batch_size"] = batch_size
            for values in ([1, 2, 3], [4, 5, 6], [7, 8]):
                observed["batches_yielded"] += 1
                yield FakeBatch(values)

    class FakeTable:
        def __init__(self, values):
            self.values = values

        @staticmethod
        def from_batches(batches, schema=None):
            values = [value for batch in batches for value in batch.values]
            observed["converted_rows"] = len(values)
            return FakeTable(values)

        def to_pandas(self):
            return pd.DataFrame({"value": self.values})

    fake_pa = types.ModuleType("pyarrow")
    fake_pa.Table = FakeTable
    fake_pq = types.ModuleType("pyarrow.parquet")
    fake_pq.ParquetFile = FakeParquetFile
    fake_pa.parquet = fake_pq
    monkeypatch.setitem(sys.modules, "pyarrow", fake_pa)
    monkeypatch.setitem(sys.modules, "pyarrow.parquet", fake_pq)

    frame, total_rows = read_parquet_page(
        path,
        offset=3,
        limit=2,
        max_rows=10,
        max_columns=2,
        max_total_cells=20,
        max_file_bytes=1_000,
        max_expanded_bytes=1_000,
    )
    assert total_rows == 8
    assert frame["value"].tolist() == [4, 5]
    assert observed["batch_size"] == 2_000
    assert observed["batches_yielded"] == 2
    assert observed["converted_rows"] == 2


def test_parquet_page_enforces_metadata_limits_before_batch_reads(tmp_path, monkeypatch):
    import sys
    import types
    from app.data.readers import read_parquet_page

    path = tmp_path / "wide.parquet"
    path.write_bytes(b"mock parquet marker")
    observed = {"batches": 0}

    class FakeMetadata:
        num_columns = 3
        num_rows = 10
        num_row_groups = 1

        def row_group(self, index):
            return types.SimpleNamespace(total_byte_size=64)

    class FakeParquetFile:
        metadata = FakeMetadata()
        schema_arrow = types.SimpleNamespace(num_fields=3)

        def __init__(self, source):
            self.source = source

        def iter_batches(self, batch_size):
            observed["batches"] += 1
            yield None

    fake_pa = types.ModuleType("pyarrow")
    fake_pq = types.ModuleType("pyarrow.parquet")
    fake_pq.ParquetFile = FakeParquetFile
    fake_pa.parquet = fake_pq
    monkeypatch.setitem(sys.modules, "pyarrow", fake_pa)
    monkeypatch.setitem(sys.modules, "pyarrow.parquet", fake_pq)

    with pytest.raises(DatasetReadError, match="configured limit of 2 columns"):
        read_parquet_page(
            path,
            offset=0,
            limit=5,
            max_rows=20,
            max_columns=2,
            max_total_cells=100,
            max_file_bytes=1_000,
            max_expanded_bytes=1_000,
        )
    assert observed["batches"] == 0



def test_ipc_page_materializes_only_requested_batch_slice(tmp_path, monkeypatch):
    import sys
    import types
    from app.data.readers import read_ipc_page

    path = tmp_path / "paged.arrow"
    path.write_bytes(b"mock arrow file")
    observed = {"batch_size": None, "batches": 0, "converted_rows": 0}

    class FakeSchema:
        num_fields = 1

    class FakeBatch:
        def __init__(self, values):
            self.values = list(values)
            self.num_rows = len(self.values)

        def slice(self, offset, length):
            return FakeBatch(self.values[offset:offset + length])

    class FakeScanner:
        def to_batches(self):
            for values in ([1, 2, 3], [4, 5, 6], [7, 8]):
                observed["batches"] += 1
                yield FakeBatch(values)

    class FakeDataset:
        schema = FakeSchema()

        def scanner(self, batch_size):
            observed["batch_size"] = batch_size
            return FakeScanner()

    class FakeTable:
        def __init__(self, values):
            self.values = values

        @staticmethod
        def from_batches(batches, schema=None):
            values = [value for batch in batches for value in batch.values]
            observed["converted_rows"] = len(values)
            return FakeTable(values)

        def to_pandas(self):
            return pd.DataFrame({"value": self.values})

    fake_pa = types.ModuleType("pyarrow")
    fake_pa.Table = FakeTable
    fake_pa.ArrowInvalid = type("ArrowInvalid", (Exception,), {})
    fake_pa.ArrowTypeError = type("ArrowTypeError", (Exception,), {})
    fake_ds = types.ModuleType("pyarrow.dataset")
    fake_ds.dataset = lambda source, format: FakeDataset()
    fake_pa.dataset = fake_ds
    monkeypatch.setitem(sys.modules, "pyarrow", fake_pa)
    monkeypatch.setitem(sys.modules, "pyarrow.dataset", fake_ds)

    frame, total_rows = read_ipc_page(
        path,
        offset=3,
        limit=2,
        max_rows=20,
        max_columns=2,
        max_total_cells=40,
        max_file_bytes=1_000,
    )
    assert total_rows == 8
    assert frame["value"].tolist() == [4, 5]
    # The scanner batch is reduced to one row beyond the configured row cap.
    assert observed["batch_size"] == 21
    # The scanner continues past the page to obtain an exact total row count,
    # but only the two overlapping rows are materialized for Pandas.
    assert observed["batches"] == 3
    assert observed["converted_rows"] == 2


def test_ipc_page_rejects_width_before_scanning(tmp_path, monkeypatch):
    import sys
    import types
    from app.data.readers import read_ipc_page

    path = tmp_path / "wide.arrow"
    path.write_bytes(b"mock arrow file")
    observed = {"scanner_calls": 0}

    class FakeDataset:
        schema = types.SimpleNamespace(num_fields=3)

        def scanner(self, batch_size):
            observed["scanner_calls"] += 1
            raise AssertionError("Width limit should reject before scanning.")

    fake_pa = types.ModuleType("pyarrow")
    fake_pa.ArrowInvalid = type("ArrowInvalid", (Exception,), {})
    fake_pa.ArrowTypeError = type("ArrowTypeError", (Exception,), {})
    fake_ds = types.ModuleType("pyarrow.dataset")
    fake_ds.dataset = lambda source, format: FakeDataset()
    monkeypatch.setitem(sys.modules, "pyarrow", fake_pa)
    monkeypatch.setitem(sys.modules, "pyarrow.dataset", fake_ds)

    with pytest.raises(DatasetReadError, match="configured limit of 2 columns"):
        read_ipc_page(
            path,
            offset=0,
            limit=5,
            max_rows=20,
            max_columns=2,
            max_total_cells=100,
            max_file_bytes=1_000,
        )
    assert observed["scanner_calls"] == 0



def test_jsonl_page_returns_requested_rows_and_uses_profile_dtypes(tmp_path):
    from app.data.readers import read_jsonl_page

    path = tmp_path / "paged.jsonl"
    path.write_text(
        '{"label":"10","amount":10}\n'
        '{"label":"2","amount":2}\n'
        '{"label":"1","amount":1}\n'
        '{"label":"20","amount":20}\n',
        encoding="utf-8",
    )
    frame, total_rows = read_jsonl_page(
        path,
        offset=1,
        limit=2,
        max_rows=10,
        max_columns=5,
        max_total_cells=50,
        max_file_bytes=10_000,
        max_record_bytes=1_000,
        columns=["label", "amount"],
        dtype_map={"label": "object", "amount": "int64"},
    )
    assert total_rows == 4
    assert frame["label"].tolist() == ["2", "1"]
    assert frame["amount"].tolist() == [2, 1]
    assert str(frame["label"].dtype) == "object"


def test_jsonl_page_preflights_row_limits_before_pandas_chunks(tmp_path, monkeypatch):
    from app.data.readers import read_jsonl_page

    path = tmp_path / "too-many.jsonl"
    path.write_text(
        '{"value":1}\n{"value":2}\n{"value":3}\n',
        encoding="utf-8",
    )

    def pandas_must_not_run(*args, **kwargs):
        raise AssertionError("JSONL preflight must reject before Pandas opens chunks.")

    monkeypatch.setattr(pd, "read_json", pandas_must_not_run)
    with pytest.raises(DatasetReadError, match="configured limit of 2 rows"):
        read_jsonl_page(
            path,
            offset=0,
            limit=1,
            max_rows=2,
            max_columns=5,
            max_total_cells=50,
            max_file_bytes=10_000,
            max_record_bytes=1_000,
            columns=["value"],
        )



def test_jsonl_page_restores_object_dtype_when_page_rows_omit_a_global_field(tmp_path):
    from app.data.readers import read_jsonl_page

    path = tmp_path / "sparse-field.jsonl"
    path.write_text(
        '{"label":"alpha","amount":1}\n'
        '{"label":2,"amount":2}\n'
        '{"amount":3}\n',
        encoding="utf-8",
    )
    frame, total_rows = read_jsonl_page(
        path,
        offset=2,
        limit=1,
        max_rows=10,
        max_columns=5,
        max_total_cells=50,
        max_file_bytes=10_000,
        max_record_bytes=1_000,
        columns=["label", "amount"],
        dtype_map={"label": "object", "amount": "int64"},
    )
    assert total_rows == 3
    assert pd.isna(frame.iloc[0]["label"])
    assert str(frame["label"].dtype) == "object"
    assert frame["amount"].tolist() == [3]



def test_json_array_page_returns_requested_nested_records_and_exact_total(tmp_path):
    from app.data.readers import read_json_page

    path = tmp_path / "records.json"
    path.write_text(
        '[{"customer":{"name":"A"},"amount":10},'
        '{"customer":{"name":"B"},"amount":20},'
        '{"customer":{"name":"C"},"amount":30},'
        '{"customer":{"name":"D"},"amount":40}]',
        encoding="utf-8",
    )
    frame, total_rows = read_json_page(
        path,
        offset=1,
        limit=2,
        max_rows=10,
        max_columns=5,
        max_total_cells=50,
        max_file_bytes=10_000,
        max_record_bytes=2_000,
        columns=["customer.name", "amount"],
        dtype_map={"customer.name": "object", "amount": "int64"},
    )
    assert total_rows == 4
    assert frame["customer.name"].tolist() == ["B", "C"]
    assert frame["amount"].tolist() == [20, 30]


def test_json_data_array_page_preserves_metadata_and_requested_records(tmp_path):
    from app.data.readers import read_json_page

    path = tmp_path / "wrapped-records.json"
    path.write_text(
        '{"metadata":{"source":"demo"},"data":['
        '{"name":"A","value":1},{"name":"B","value":2},'
        '{"name":"C","value":3}]}',
        encoding="utf-8",
    )
    frame, total_rows = read_json_page(
        path,
        offset=2,
        limit=5,
        max_rows=10,
        max_columns=5,
        max_total_cells=50,
        max_file_bytes=10_000,
        max_record_bytes=2_000,
        columns=["name", "value"],
        dtype_map={"name": "object", "value": "int64"},
    )
    assert total_rows == 3
    assert frame.to_dict(orient="records") == [{"name": "C", "value": 3}]


def test_json_page_declines_duplicate_data_arrays_to_legacy_reader(tmp_path):
    from app.data.readers import DatasetPageUnsupported, read_json_page

    path = tmp_path / "duplicate-data.json"
    path.write_text(
        '{"data":[{"value":1}],"data":[{"value":2}]}',
        encoding="utf-8",
    )
    with pytest.raises(DatasetPageUnsupported, match="Duplicate top-level JSON"):
        read_json_page(
            path,
            offset=0,
            limit=1,
            max_rows=10,
            max_columns=5,
            max_total_cells=50,
            max_file_bytes=10_000,
            max_record_bytes=2_000,
            columns=["value"],
            dtype_map={"value": "int64"},
        )



def test_excel_page_reads_requested_xlsx_rows_with_saved_dtypes(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    from openpyxl import Workbook
    from app.data.readers import read_excel_page

    path = tmp_path / "page.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["customer", "amount", "when"])
    sheet.append(["A", 10, None])
    sheet.append(["B", 20, None])
    sheet.append(["C", 30, None])
    sheet.append([None, None, None])
    workbook.save(path)
    workbook.close()

    frame, total_rows = read_excel_page(
        path,
        "xlsx",
        offset=1,
        limit=1,
        max_rows=100,
        max_columns=10,
        max_total_cells=1_000,
        max_file_bytes=100_000,
        max_archive_entries=100,
        max_expanded_bytes=1_000_000,
        max_compression_ratio=1_000,
        columns=["customer", "amount", "when"],
        dtype_map={"customer": "object", "amount": "int64"},
    )
    assert total_rows == 3
    assert frame.to_dict(orient="records") == [
        {"customer": "B", "amount": 20, "when": None}
    ]
    assert str(frame["customer"].dtype) == "object"
    assert str(frame["amount"].dtype) == "int64"


def test_excel_page_declines_xls_and_rejects_profile_header_mismatch(tmp_path):
    from openpyxl import Workbook
    from app.data.readers import DatasetPageUnsupported, read_excel_page

    path = tmp_path / "page.xlsx"
    workbook = Workbook()
    workbook.active.append(["actual", "header"])
    workbook.active.append([1, 2])
    workbook.save(path)
    workbook.close()

    with pytest.raises(DatasetPageUnsupported, match="Bounded Excel pages"):
        read_excel_page(
            path.with_suffix(".xls"),
            "xls",
            offset=0,
            limit=1,
            max_rows=10,
            max_columns=10,
            max_total_cells=100,
            max_file_bytes=100_000,
            max_archive_entries=100,
            max_expanded_bytes=1_000_000,
            max_compression_ratio=1_000,
            columns=["actual", "header"],
        )

    with pytest.raises(DatasetPageUnsupported, match="header differs"):
        read_excel_page(
            path,
            "xlsx",
            offset=0,
            limit=1,
            max_rows=10,
            max_columns=10,
            max_total_cells=100,
            max_file_bytes=100_000,
            max_archive_entries=100,
            max_expanded_bytes=1_000_000,
            max_compression_ratio=1_000,
            columns=["wrong", "header"],
        )



def test_parquet_filtered_page_applies_transform_per_batch_and_counts_matches(
    tmp_path, monkeypatch
):
    import sys
    import types
    from app.data.readers import read_parquet_page

    path = tmp_path / "filtered.parquet"
    path.write_bytes(b"mock parquet marker")
    observed = {"batches": 0, "conversions": 0}

    class FakeBatch:
        def __init__(self, rows):
            self.rows = rows
            self.num_rows = len(rows)

        def to_pandas(self):
            observed["conversions"] += 1
            return pd.DataFrame(self.rows, columns=["Region", "Amount"])

    class FakeMetadata:
        num_columns = 2
        num_rows = 6
        num_row_groups = 1

        def row_group(self, index):
            return types.SimpleNamespace(total_byte_size=128)

    class FakeSchema:
        num_fields = 2
        names = ["Region", "Amount"]

    class FakeParquetFile:
        metadata = FakeMetadata()
        schema_arrow = FakeSchema()

        def __init__(self, source):
            self.source = source

        def iter_batches(self, batch_size):
            for rows in (
                [("East", 5), ("West", 20)],
                [("East", 30), ("East", 40)],
                [("North", 50), ("East", 60)],
            ):
                observed["batches"] += 1
                yield FakeBatch(rows)

    fake_pa = types.ModuleType("pyarrow")
    fake_pq = types.ModuleType("pyarrow.parquet")
    fake_pq.ParquetFile = FakeParquetFile
    fake_pa.parquet = fake_pq
    monkeypatch.setitem(sys.modules, "pyarrow", fake_pa)
    monkeypatch.setitem(sys.modules, "pyarrow.parquet", fake_pq)

    frame, total_rows = read_parquet_page(
        path,
        offset=1,
        limit=2,
        max_rows=10,
        max_columns=5,
        max_total_cells=50,
        max_file_bytes=10_000,
        max_expanded_bytes=10_000,
        transform=lambda chunk: chunk.loc[
            (chunk["Region"] == "East") & (chunk["Amount"] > 10)
        ],
    )

    assert total_rows == 3
    assert frame.to_dict(orient="records") == [
        {"Region": "East", "Amount": 40},
        {"Region": "East", "Amount": 60},
    ]
    assert observed == {"batches": 3, "conversions": 3}


def test_ipc_filtered_page_applies_transform_per_batch_and_counts_matches(
    tmp_path, monkeypatch
):
    import sys
    import types
    from app.data.readers import read_ipc_page

    path = tmp_path / "filtered.arrow"
    path.write_bytes(b"mock arrow file")
    observed = {"batch_size": None, "batches": 0, "conversions": 0}

    class FakeSchema:
        num_fields = 2
        names = ["Region", "Amount"]

    class FakeBatch:
        def __init__(self, rows):
            self.rows = rows
            self.num_rows = len(rows)

        def to_pandas(self):
            observed["conversions"] += 1
            return pd.DataFrame(self.rows, columns=["Region", "Amount"])

        def slice(self, offset, length):
            return FakeBatch(self.rows[offset:offset + length])

    class FakeScanner:
        def to_batches(self):
            for rows in (
                [("East", 5), ("West", 20)],
                [("East", 30), ("East", 40)],
                [("North", 50), ("East", 60)],
            ):
                observed["batches"] += 1
                yield FakeBatch(rows)

    class FakeDataset:
        schema = FakeSchema()

        def scanner(self, batch_size):
            observed["batch_size"] = batch_size
            return FakeScanner()

    fake_pa = types.ModuleType("pyarrow")
    fake_pa.ArrowInvalid = type("ArrowInvalid", (Exception,), {})
    fake_pa.ArrowTypeError = type("ArrowTypeError", (Exception,), {})
    fake_ds = types.ModuleType("pyarrow.dataset")
    fake_ds.dataset = lambda source, format: FakeDataset()
    fake_pa.dataset = fake_ds
    monkeypatch.setitem(sys.modules, "pyarrow", fake_pa)
    monkeypatch.setitem(sys.modules, "pyarrow.dataset", fake_ds)

    frame, total_rows = read_ipc_page(
        path,
        offset=1,
        limit=2,
        max_rows=10,
        max_columns=5,
        max_total_cells=50,
        max_file_bytes=10_000,
        transform=lambda chunk: chunk.loc[
            (chunk["Region"] == "East") & (chunk["Amount"] > 10)
        ],
    )

    assert total_rows == 3
    assert frame.to_dict(orient="records") == [
        {"Region": "East", "Amount": 40},
        {"Region": "East", "Amount": 60},
    ]
    assert observed["batches"] == 3
    assert observed["conversions"] == 3
    # The scanner batch is capped to the configured row limit plus one.
    assert observed["batch_size"] == 11



def test_jsonl_filtered_page_uses_matching_row_offset_and_counts_all_matches(tmp_path):
    from app.data.readers import read_jsonl_page

    path = tmp_path / "filtered-page.jsonl"
    path.write_text(
        '{"region":"East","amount":10}\n'
        '{"region":"East","amount":20}\n'
        '{"region":"East","amount":30}\n'
        '{"region":"West","amount":40}\n'
        '{"region":"East","amount":50}\n',
        encoding="utf-8",
    )
    frame, total_rows = read_jsonl_page(
        path,
        offset=1,
        limit=2,
        max_rows=20,
        max_columns=5,
        max_total_cells=100,
        max_file_bytes=20_000,
        max_record_bytes=2_000,
        columns=["region", "amount"],
        dtype_map={"region": "object", "amount": "int64"},
        transform=lambda chunk: chunk.loc[
            (chunk["region"] == "East") & (chunk["amount"] > 10)
        ],
    )
    assert total_rows == 3
    assert frame["amount"].tolist() == [30, 50]


def test_json_filtered_page_uses_matching_row_offset_and_counts_all_matches(tmp_path):
    from app.data.readers import read_json_page

    path = tmp_path / "filtered-page.json"
    path.write_text(
        '[{"region":"East","amount":10},'
        '{"region":"East","amount":20},'
        '{"region":"East","amount":30},'
        '{"region":"West","amount":40},'
        '{"region":"East","amount":50}]',
        encoding="utf-8",
    )
    frame, total_rows = read_json_page(
        path,
        offset=1,
        limit=2,
        max_rows=20,
        max_columns=5,
        max_total_cells=100,
        max_file_bytes=20_000,
        max_record_bytes=2_000,
        columns=["region", "amount"],
        dtype_map={"region": "object", "amount": "int64"},
        transform=lambda chunk: chunk.loc[
            (chunk["region"] == "East") & (chunk["amount"] > 10)
        ],
    )
    assert total_rows == 3
    assert frame["amount"].tolist() == [30, 50]

def test_iter_excel_frames_reads_bounded_batches_and_restores_profile_types(tmp_path):
    from openpyxl import Workbook
    from app.data.readers import iter_excel_frames

    path = tmp_path / "bounded.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["customer", "amount", "when"])
    sheet.append(["A", 10, "2026-12-01"])
    sheet.append(["B", 20, "2026-12-02"])
    sheet.append(["C", 30, "2026-12-03"])
    workbook.save(path)
    workbook.close()

    batches = list(iter_excel_frames(
        path,
        "xlsx",
        max_rows=10,
        max_columns=3,
        max_total_cells=30,
        max_file_bytes=1_000_000,
        max_archive_entries=1_000,
        max_expanded_bytes=10_000_000,
        max_compression_ratio=1_000,
        columns=["customer", "amount", "when"],
        dtype_map={"amount": "int64"},
        datetime_dtypes={"when": "datetime64[ns]"},
        chunk_size=2,
    ))
    assert [len(batch) for batch in batches] == [2, 1]
    frame = pd.concat(batches, ignore_index=True)
    assert frame["customer"].tolist() == ["A", "B", "C"]
    assert frame["amount"].tolist() == [10, 20, 30]
    assert str(frame["amount"].dtype) == "int64"
    assert str(frame["when"].dtype) == "datetime64[ns]"
    assert frame["when"].dt.strftime("%Y-%m-%d").tolist() == [
        "2026-12-01", "2026-12-02", "2026-12-03"
    ]

def test_iter_columnar_frames_caps_arrow_batches_before_pandas_conversion(
    tmp_path, monkeypatch
):
    import sys
    import types
    from app.data.readers import DatasetReadError, iter_columnar_frames

    path = tmp_path / "bounded.arrow"
    path.write_bytes(b"fake arrow")
    observed = {"batch_size": None, "converted_rows": 0}

    class FakeBatch:
        def __init__(self, rows):
            self.rows = rows
            self.num_rows = len(rows)

        def to_pandas(self):
            observed["converted_rows"] += self.num_rows
            return pd.DataFrame(self.rows, columns=["id", "amount"])

    class FakeScanner:
        def to_batches(self):
            yield FakeBatch([[1, 10], [2, 20]])
            yield FakeBatch([[3, 30], [4, 40]])

    class FakeDataset:
        schema = types.SimpleNamespace(
            num_fields=2,
            names=["id", "amount"],
        )

        def scanner(self, batch_size):
            observed["batch_size"] = batch_size
            return FakeScanner()

    fake_pa = types.ModuleType("pyarrow")
    fake_pa.ArrowInvalid = type("ArrowInvalid", (Exception,), {})
    fake_pa.ArrowTypeError = type("ArrowTypeError", (Exception,), {})
    fake_ds = types.ModuleType("pyarrow.dataset")
    fake_ds.dataset = lambda source, format: FakeDataset()
    fake_pa.dataset = fake_ds
    monkeypatch.setitem(sys.modules, "pyarrow", fake_pa)
    monkeypatch.setitem(sys.modules, "pyarrow.dataset", fake_ds)

    with pytest.raises(DatasetReadError, match="exceeds the configured limit of 2 rows"):
        list(iter_columnar_frames(
            path,
            "arrow",
            max_rows=2,
            max_columns=2,
            max_total_cells=4,
            max_file_bytes=1_000_000,
            max_expanded_bytes=10_000_000,
            columns=["id", "amount"],
            chunk_size=2_000,
        ))
    assert observed["batch_size"] == 3
    assert observed["converted_rows"] == 2

def test_disk_backed_sorted_page_respects_sqlite_spool_limit(tmp_path):
    from app.data.readers import read_csv_sorted_page

    path = tmp_path / "large-sort.csv"
    pd.DataFrame({
        "amount": list(range(5_000)),
        "region": ["East"] * 5_000,
    }).to_csv(path, index=False)

    with pytest.raises(DatasetReadError, match="Unable to build a bounded sorted CSV page"):
        read_csv_sorted_page(
            path,
            "csv",
            sort_by="amount",
            ascending=True,
            offset=0,
            limit=10,
            dtype_map={"amount": "int64"},
            reader_options={
                "max_rows": 10_000,
                "max_columns": 2,
                "max_total_cells": 20_000,
                "max_file_bytes": 10_000_000,
                "max_field_chars": 1_048_576,
                "max_record_bytes": 8_388_608,
            },
            temp_dir=tmp_path,
            max_spool_bytes=4_096,
        )
    assert list(tmp_path.glob("dataforge-sort-*")) == []
