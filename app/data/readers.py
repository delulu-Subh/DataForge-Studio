"""Bounded readers for the tabular formats supported by DataForge."""
from __future__ import annotations

import csv
import json
import numbers
import sqlite3
import struct
import tempfile
import threading
import zipfile
import zlib
from pathlib import Path
from typing import Any, Iterable

import pandas as pd


class DatasetReadError(ValueError):
    """Raised when a dataset cannot be safely parsed or exceeds limits."""


class DatasetSortUnsupported(RuntimeError):
    """Raised when a CSV sort cannot safely preserve the dataset's value semantics."""


class DatasetPageUnsupported(RuntimeError):
    """Raised when a format/container cannot use the bounded page reader safely."""


_CSV_FIELD_LIMIT_LOCK = threading.RLock()


class _BoundedTextLines:
    """Limit the physical-line and logical-record size consumed by csv.reader."""

    def __init__(self, handle, max_record_bytes: int) -> None:
        self._handle = handle
        self._max_record_bytes = int(max_record_bytes)
        self._record_bytes = 0

    def __iter__(self):
        return self

    def __next__(self):
        line = self._handle.readline(self._max_record_bytes + 1)
        if line == "":
            raise StopIteration
        self._record_bytes += len(line.encode("utf-8"))
        if self._record_bytes > self._max_record_bytes:
            raise DatasetReadError(
                f"CSV record exceeds the configured {self._max_record_bytes:,}-byte limit."
            )
        return line

    def begin_record(self) -> None:
        self._record_bytes = 0


def _check_limit(value: int | None, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise DatasetReadError(f"The configured {name} limit must be a positive integer.")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise DatasetReadError(
            f"The configured {name} limit must be a positive integer."
        ) from exc
    if parsed < 1:
        raise DatasetReadError(f"The configured {name} limit must be a positive integer.")
    return parsed


def _preflight_csv(
    path: Path,
    delimiter: str | None,
    max_rows: int | None,
    max_columns: int | None,
    max_total_cells: int | None,
    max_field_chars: int,
    max_record_bytes: int,
) -> tuple[int, list[str], str, str]:
    """Scan CSV structure before Pandas allocates a DataFrame."""
    encodings = ("utf-8-sig", "utf-8", "cp1252", "latin-1")
    last_error: Exception | None = None

    for encoding in encodings:
        try:
            with path.open("r", encoding=encoding, newline="") as handle:
                if delimiter:
                    selected_delimiter = delimiter
                else:
                    sample = handle.read(65_536)
                    handle.seek(0)
                    try:
                        selected_delimiter = csv.Sniffer().sniff(
                            sample, delimiters=",\t;|"
                        ).delimiter
                    except csv.Error:
                        selected_delimiter = ","

                with _CSV_FIELD_LIMIT_LOCK:
                    previous_field_limit = csv.field_size_limit()
                    csv.field_size_limit(max_field_chars)
                    try:
                        lines = _BoundedTextLines(handle, max_record_bytes)
                        reader = csv.reader(lines, delimiter=selected_delimiter)
                        try:
                            header = next(reader)
                        except StopIteration as exc:
                            raise DatasetReadError("The CSV file is empty.") from exc
                        if not header:
                            raise DatasetReadError("The CSV file has no column headers.")
                        if max_columns is not None and len(header) > max_columns:
                            raise DatasetReadError(
                                f"Dataset exceeds the configured limit of {max_columns:,} columns."
                            )

                        rows = 0
                        cells = 0
                        while True:
                            lines.begin_record()
                            try:
                                row = next(reader)
                            except StopIteration:
                                break
                            rows += 1
                            if max_rows is not None and rows > max_rows:
                                raise DatasetReadError(
                                    f"Dataset exceeds the configured limit of {max_rows:,} rows."
                                )
                            if len(row) > len(header):
                                raise DatasetReadError(
                                    "A CSV record contains more fields than the header."
                                )
                            if max_columns is not None and len(row) > max_columns:
                                raise DatasetReadError(
                                    f"Dataset exceeds the configured limit of {max_columns:,} columns."
                                )
                            cells += len(header)
                            if max_total_cells is not None and cells > max_total_cells:
                                raise DatasetReadError(
                                    f"Dataset exceeds the configured limit of {max_total_cells:,} cells."
                                )
                    finally:
                        csv.field_size_limit(previous_field_limit)
            return rows, header, selected_delimiter, encoding
        except UnicodeDecodeError as exc:
            last_error = exc
        except csv.Error as exc:
            raise DatasetReadError(
                f"CSV structure is invalid or a field exceeds the configured size limit: {exc}"
            ) from exc

    raise DatasetReadError(f"Could not decode delimited file during preflight: {last_error}")


def _stream_zip_member_actual_bytes(
    archive_path: Path,
    entry: zipfile.ZipInfo,
    *,
    remaining_expanded_bytes: int,
    max_compression_ratio: float,
) -> int:
    """Decompress a ZIP member from its raw compressed span with a hard output cap.

    zipfile.ZipExtFile limits reads to the central-directory file_size. A crafted
    archive can understate that field while the raw DEFLATE stream expands farther.
    Reading the compressed span directly ensures the output limit is applied to
    bytes actually emitted by the decompressor, independent of that metadata.
    Only the ZIP methods used by ordinary Office files (stored and DEFLATE) are
    accepted; other methods fail closed.
    """
    if remaining_expanded_bytes < 0 or max_compression_ratio <= 0:
        raise DatasetReadError("Workbook archive safety limits are invalid.")
    try:
        archive_size = archive_path.stat().st_size
        with archive_path.open("rb") as handle:
            handle.seek(int(entry.header_offset))
            local_header = handle.read(30)
            if len(local_header) != 30:
                raise DatasetReadError("Workbook archive has a truncated local member header.")
            (
                signature,
                _version,
                flags,
                compression,
                _mod_time,
                _mod_date,
                _crc,
                _compressed_size,
                _uncompressed_size,
                filename_length,
                extra_length,
            ) = struct.unpack("<4s5H3I2H", local_header)
            if signature != b"PK\x03\x04":
                raise DatasetReadError("Workbook archive contains an invalid local member header.")
            if flags & 0x1:
                raise DatasetReadError("Encrypted workbook archive members are not supported.")
            if flags != int(entry.flag_bits) or compression != int(entry.compress_type):
                raise DatasetReadError("Workbook archive local and central member headers disagree.")
            if compression not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}:
                raise DatasetReadError("Workbook archive uses an unsupported compression method.")

            data_offset = (
                int(entry.header_offset) + 30 + int(filename_length) + int(extra_length)
            )
            compressed_size = int(entry.compress_size)
            data_end = data_offset + compressed_size
            if data_offset < 0 or data_end > archive_size:
                raise DatasetReadError("Workbook archive member data extends beyond the archive.")
            handle.seek(data_offset)

            decompressor = (
                zlib.decompressobj(-15)
                if compression == zipfile.ZIP_DEFLATED
                else None
            )
            member_bytes = 0
            crc = 0

            def accept_output(output: bytes) -> None:
                nonlocal member_bytes, crc
                if not output:
                    return
                member_bytes += len(output)
                if member_bytes > remaining_expanded_bytes:
                    raise DatasetReadError(
                        "Workbook expands beyond the configured decompressed-byte safety limit."
                    )
                if member_bytes / max(1, compressed_size) > max_compression_ratio:
                    raise DatasetReadError(
                        "Workbook archive contains an entry with an unsafe compression ratio."
                    )
                crc = zlib.crc32(output, crc)

            remaining_compressed = compressed_size
            while remaining_compressed:
                compressed_chunk = handle.read(min(65_536, remaining_compressed))
                if not compressed_chunk:
                    raise DatasetReadError("Workbook archive member compressed data is truncated.")
                remaining_compressed -= len(compressed_chunk)

                if decompressor is None:
                    accept_output(compressed_chunk)
                    continue

                pending = compressed_chunk
                while pending:
                    previous_length = len(pending)
                    output = decompressor.decompress(
                        pending,
                        max(1, remaining_expanded_bytes - member_bytes + 1),
                    )
                    pending = decompressor.unconsumed_tail
                    accept_output(output)
                    if decompressor.unused_data:
                        raise DatasetReadError(
                            "Workbook archive member has trailing data after its DEFLATE stream."
                        )
                    if pending and len(pending) == previous_length and not output:
                        raise DatasetReadError(
                            "Workbook archive DEFLATE stream could not make progress."
                        )

            if decompressor is not None and (
                not decompressor.eof or decompressor.unused_data
            ):
                raise DatasetReadError("Workbook archive contains an incomplete DEFLATE stream.")

            if member_bytes != int(entry.file_size):
                raise DatasetReadError(
                    "Workbook archive member decompressed length does not match its directory record."
                )
            if (crc & 0xFFFFFFFF) != int(entry.CRC):
                raise DatasetReadError(
                    "Workbook archive member CRC does not match its directory record."
                )
            return member_bytes
    except DatasetReadError:
        raise
    except (OSError, struct.error, zlib.error, ValueError) as exc:
        raise DatasetReadError("Workbook archive member could not be safely decompressed.") from exc


def _preflight_zip_container(
    path: Path,
    *,
    max_archive_entries: int,
    max_expanded_bytes: int,
    max_compression_ratio: float,
) -> None:
    """Reject archive bombs and pathological ZIP containers without extracting."""
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > max_archive_entries:
                raise DatasetReadError(
                    f"Workbook archive exceeds the {max_archive_entries:,}-entry safety limit."
                )
            expanded_bytes = 0
            for entry in entries:
                name = entry.filename.replace("\\", "/")
                parts = Path(name).parts
                if name.startswith("/") or any(part == ".." for part in parts):
                    raise DatasetReadError("Workbook archive contains an unsafe member path.")
                if entry.flag_bits & 0x1:
                    raise DatasetReadError("Encrypted workbook archive members are not supported.")
                if int(entry.file_size) > max_expanded_bytes:
                    raise DatasetReadError(
                        f"Workbook expands beyond the configured {max_expanded_bytes:,}-byte safety limit."
                    )

                # Decompress the raw compressed span. ZipExtFile reads only the
                # central-directory file_size and could hide output beyond an
                # understated size field.
                member_bytes = _stream_zip_member_actual_bytes(
                    path,
                    entry,
                    remaining_expanded_bytes=max_expanded_bytes - expanded_bytes,
                    max_compression_ratio=max_compression_ratio,
                )
                expanded_bytes += member_bytes
    except zipfile.BadZipFile as exc:
        raise DatasetReadError("The workbook is not a valid ZIP-based Excel file.") from exc
    except OSError as exc:
        raise DatasetReadError(f"Unable to inspect workbook archive: {exc}") from exc


def _preflight_excel(
    path: Path,
    extension: str,
    *,
    max_rows: int | None,
    max_columns: int | None,
    max_total_cells: int | None,
    max_archive_entries: int,
    max_expanded_bytes: int,
    max_compression_ratio: float,
) -> None:
    """Inspect worksheet dimensions before Pandas reads cell values."""
    if extension in {"xlsx", "xlsm"}:
        _preflight_zip_container(
            path,
            max_archive_entries=max_archive_entries,
            max_expanded_bytes=max_expanded_bytes,
            max_compression_ratio=max_compression_ratio,
        )
        try:
            from openpyxl import load_workbook
            workbook = load_workbook(
                path,
                read_only=True,
                data_only=True,
                keep_links=False,
            )
            try:
                if not workbook.worksheets:
                    raise DatasetReadError("The workbook contains no worksheets.")
                sheet = workbook.worksheets[0]
                rows = int(sheet.max_row or 0)
                columns = int(sheet.max_column or 0)
                if rows < 1 or columns < 1:
                    raise DatasetReadError("The workbook's first worksheet is empty.")
                if max_rows is not None and rows - 1 > max_rows:
                    raise DatasetReadError(
                        f"Dataset exceeds the configured limit of {max_rows:,} rows."
                    )
                if max_columns is not None and columns > max_columns:
                    raise DatasetReadError(
                        f"Dataset exceeds the configured limit of {max_columns:,} columns."
                    )
                data_rows = max(0, rows - 1)
                cells = data_rows * columns
                if max_total_cells is not None and cells > max_total_cells:
                    raise DatasetReadError(
                        f"Dataset exceeds the configured limit of {max_total_cells:,} cells."
                    )
            finally:
                workbook.close()
        except DatasetReadError:
            raise
        except Exception as exc:
            raise DatasetReadError(f"Unable to preflight Excel workbook: {exc}") from exc
        return

    if extension == "xls":
        try:
            import xlrd
            workbook = xlrd.open_workbook(
                filename=str(path),
                on_demand=True,
                ragged_rows=False,
            )
            try:
                if workbook.nsheets < 1:
                    raise DatasetReadError("The workbook contains no worksheets.")
                sheet = workbook.sheet_by_index(0)
                rows = int(sheet.nrows)
                columns = int(sheet.ncols)
                data_rows = max(0, rows - 1)
                if max_rows is not None and data_rows > max_rows:
                    raise DatasetReadError(
                        f"Dataset exceeds the configured limit of {max_rows:,} rows."
                    )
                if max_columns is not None and columns > max_columns:
                    raise DatasetReadError(
                        f"Dataset exceeds the configured limit of {max_columns:,} columns."
                    )
                if (
                    max_total_cells is not None
                    and data_rows * columns > max_total_cells
                ):
                    raise DatasetReadError(
                        f"Dataset exceeds the configured limit of {max_total_cells:,} cells."
                    )
            finally:
                workbook.release_resources()
        except DatasetReadError:
            raise
        except ImportError as exc:
            raise DatasetReadError("The optional xlrd package is required to inspect XLS files.") from exc
        except Exception as exc:
            raise DatasetReadError(f"Unable to preflight XLS workbook: {exc}") from exc


def _read_csv(path: Path, delimiter: str | None = None, nrows: int | None = None) -> pd.DataFrame:
    encodings = ["utf-8-sig", "utf-8", "cp1252", "latin-1"]
    last_error: Exception | None = None
    for encoding in encodings:
        try:
            if delimiter:
                return pd.read_csv(
                    path,
                    sep=delimiter,
                    encoding=encoding,
                    nrows=nrows,
                    low_memory=False,
                )
            with path.open("r", encoding=encoding, newline="") as handle:
                sample = handle.read(65536)
            try:
                detected = csv.Sniffer().sniff(sample, delimiters=",\t;|").delimiter
            except csv.Error:
                detected = ","
            return pd.read_csv(
                path,
                sep=detected,
                encoding=encoding,
                nrows=nrows,
                low_memory=False,
            )
        except UnicodeDecodeError as exc:
            last_error = exc
        except pd.errors.ParserError as exc:
            last_error = exc
            if delimiter is None:
                try:
                    return pd.read_csv(
                        path,
                        sep=None,
                        engine="python",
                        encoding=encoding,
                        nrows=nrows,
                    )
                except Exception as retry_error:  # keep the most useful parser failure
                    last_error = retry_error
    raise DatasetReadError(f"Could not parse delimited file: {last_error}")


def _normalized_column_names(columns: Iterable[Any]) -> list[str]:
    """Match Pandas' duplicate-header naming, including future-name collisions."""
    original_names = [
        str(column).strip() or f"Unnamed: {index}"
        for index, column in enumerate(columns)
    ]
    reserved = set(original_names)
    seen: set[str] = set()
    output: list[str] = []
    next_suffix: dict[str, int] = {}
    for column in original_names:
        candidate = column
        suffix = next_suffix.get(column, 0)
        while candidate in seen or (
            candidate != column and candidate in reserved
        ):
            suffix += 1
            candidate = f"{column}.{suffix}"
        seen.add(candidate)
        next_suffix[column] = suffix
        output.append(candidate)
    return output


def iter_csv_chunks(
    path: str | Path,
    extension: str,
    *,
    max_rows: int,
    max_columns: int,
    max_total_cells: int,
    max_file_bytes: int,
    max_field_chars: int,
    max_record_bytes: int,
    chunk_size: int = 2_000,
    dtype_map: dict[str, str] | None = None,
):
    """Return a lazy chunk iterator after synchronous CSV preflight validation."""
    path = Path(path)
    if extension.lower() not in {"csv", "tsv", "txt"}:
        raise DatasetReadError("Chunked exports currently support CSV, TSV and TXT.")
    page_size = _check_limit(chunk_size, "chunk-size")
    row_limit = _check_limit(max_rows, "row")
    column_limit = _check_limit(max_columns, "column")
    cell_limit = _check_limit(max_total_cells, "total-cell")
    file_limit = _check_limit(max_file_bytes, "file-size")
    field_limit = _check_limit(max_field_chars, "field-size")
    record_limit = _check_limit(max_record_bytes, "record-size")
    try:
        file_size = path.stat().st_size
    except OSError as exc:
        raise DatasetReadError(f"Unable to inspect uploaded file: {exc}") from exc
    if file_limit is not None and file_size > file_limit:
        raise DatasetReadError(
            f"File exceeds the configured upload limit of {file_limit:,} bytes."
        )

    delimiter = "\t" if extension.lower() == "tsv" else None
    _, header, selected_delimiter, encoding = _preflight_csv(
        path,
        delimiter,
        row_limit,
        column_limit,
        cell_limit,
        field_limit,
        record_limit,
    )
    normalized_header = _normalized_column_names(header)

    def generate():
        reader = pd.read_csv(
            path,
            sep=selected_delimiter,
            encoding=encoding,
            header=0,
            names=normalized_header,
            chunksize=page_size,
            low_memory=False,
            dtype=dtype_map,
        )
        try:
            for chunk in reader:
                chunk.columns = normalized_header
                yield chunk
        except (UnicodeDecodeError, pd.errors.ParserError) as exc:
            raise DatasetReadError(f"Could not stream CSV records: {exc}") from exc
        finally:
            reader.close()

    return generate()



def read_csv_sorted_page(
    path: str | Path,
    extension: str,
    *,
    sort_by: str,
    ascending: bool,
    offset: int,
    limit: int,
    dtype_map: dict[str, str] | None,
    reader_options: dict[str, Any],
    transform=None,
    temp_dir: str | Path | None = None,
    max_spool_bytes: int = 512 * 1024 * 1024,
) -> tuple[pd.DataFrame, int]:
    """Return a stable, globally sorted CSV page using a disk-backed sort index.

    Only explicitly typed integer, floating-point and boolean columns are handled
    here. Object/string columns retain the legacy full-frame path because their
    global inference semantics cannot be guaranteed by independently parsed
    chunks. The temporary SQLite index stores row ordinals and sort keys only;
    the requested page is reread from the source file, keeping row data out of
    the sort workspace and bounding Python memory to the chunk and page sizes.
    """
    if not isinstance(sort_by, str) or not sort_by:
        raise DatasetSortUnsupported("A named sort column is required.")
    if not isinstance(ascending, bool):
        raise DatasetSortUnsupported("Sort direction must be explicit.")
    if isinstance(offset, bool) or int(offset) < 0:
        raise DatasetReadError("Page offset must be a non-negative integer.")
    page_offset = int(offset)
    page_limit = _check_limit(limit, "page-size")
    spool_limit = _check_limit(max_spool_bytes, "sorted-page-spool")
    if spool_limit is None or spool_limit < 1:
        raise DatasetReadError("The sorted-page spool limit must be a positive integer.")

    dtype = str((dtype_map or {}).get(sort_by, ""))
    boolean_dtypes = {"bool", "boolean"}
    integer_dtypes = {
        "int8", "int16", "int32", "int64",
        "Int8", "Int16", "Int32", "Int64",
        "uint8", "uint16", "uint32",
        "UInt8", "UInt16", "UInt32",
    }
    real_dtypes = {
        "float16", "float32", "float64",
        "Float32", "Float64",
    }
    if dtype in boolean_dtypes:
        sort_kind = "boolean"
        sort_column = "sort_integer"
        sort_dtype_map = dtype_map
    elif dtype in integer_dtypes:
        sort_kind = "integer"
        sort_column = "sort_integer"
        sort_dtype_map = dtype_map
    elif dtype in real_dtypes:
        sort_kind = "real"
        sort_column = "sort_real"
        sort_dtype_map = dtype_map
    elif dtype in {"object", "string"}:
        sort_kind = "text"
        sort_column = "sort_text"
        sort_dtype_map = dict(dtype_map or {})
        sort_dtype_map[sort_by] = dtype
    else:
        sort_dtype_map = dtype_map
        raise DatasetSortUnsupported(
            "Global CSV sorting is streamed only for explicitly typed numeric or boolean columns."
        )

    source = Path(path)

    def source_signature() -> tuple[int, int, int, int, int]:
        try:
            metadata = source.stat()
        except OSError as exc:
            raise DatasetReadError(
                "CSV source became unavailable during sorted-page retrieval."
            ) from exc
        return (
            int(metadata.st_dev),
            int(metadata.st_ino),
            int(metadata.st_size),
            int(metadata.st_mtime_ns),
            int(metadata.st_ctime_ns),
        )

    original_source_signature = source_signature()
    selected_sequences: list[int] = []
    schema_columns: list[str] = []
    total_rows = 0
    directory = Path(temp_dir) if temp_dir is not None else None
    if directory is not None:
        directory.mkdir(parents=True, exist_ok=True)

    try:
        with tempfile.TemporaryDirectory(
            prefix="dataforge-sort-",
            dir=str(directory) if directory is not None else None,
        ) as workspace:
            database_path = Path(workspace) / "sort-index.sqlite3"
            connection = sqlite3.connect(str(database_path))
            try:
                connection.execute("PRAGMA journal_mode=OFF")
                connection.execute("PRAGMA synchronous=OFF")
                connection.execute("PRAGMA temp_store=FILE")
                connection.execute("PRAGMA cache_size=-8192")
                page_size = int(connection.execute("PRAGMA page_size").fetchone()[0])
                max_pages = spool_limit // page_size
                current_pages = int(connection.execute("PRAGMA page_count").fetchone()[0])
                if max_pages < 1 or max_pages < current_pages:
                    raise DatasetReadError(
                        "The configured sorted-page spool limit is too small for the temporary SQLite database."
                    )
                connection.execute(f"PRAGMA max_page_count = {max_pages}")
                connection.execute(
                    """
                    CREATE TABLE sort_index (
                        seq INTEGER PRIMARY KEY,
                        is_null INTEGER NOT NULL,
                        sort_integer INTEGER,
                        sort_real REAL,
                        sort_text TEXT
                    )
                    """
                )

                chunks = iter_csv_chunks(
                    source,
                    extension,
                    dtype_map=sort_dtype_map,
                    **reader_options,
                )
                for chunk in chunks:
                    if not schema_columns:
                        schema_columns = [str(column) for column in chunk.columns]
                    if sort_by not in chunk.columns:
                        raise DatasetSortUnsupported(
                            "The requested sort column is unavailable in the normalized CSV schema."
                        )
                    selected = transform(chunk) if transform is not None else chunk
                    if not isinstance(selected, pd.DataFrame):
                        raise DatasetReadError("CSV sort filter did not return a DataFrame.")
                    if selected.empty:
                        continue

                    batch: list[tuple[int, int, int | None, float | None, str | None]] = []
                    for value in selected[sort_by].array:
                        is_null = bool(pd.isna(value))
                        integer_value = None
                        real_value = None
                        text_value = None
                        if not is_null:
                            if sort_kind == "text":
                                if not isinstance(value, str):
                                    raise DatasetSortUnsupported(
                                        "The sort column contains non-string values; global mixed-type sorting uses the full-frame path."
                                    )
                                text_value = value
                            elif sort_kind == "boolean":
                                if not pd.api.types.is_bool(value):
                                    raise DatasetSortUnsupported(
                                        "The sort column contains values incompatible with its declared boolean dtype."
                                    )
                                integer_value = int(value)
                            elif sort_kind == "integer":
                                if not isinstance(value, numbers.Integral):
                                    raise DatasetSortUnsupported(
                                        "The sort column contains values incompatible with its declared integer dtype."
                                    )
                                integer_value = int(value)
                                if not -(2**63) <= integer_value < 2**63:
                                    raise DatasetSortUnsupported(
                                        "Unsigned integer values exceed SQLite's signed 64-bit sort-key range."
                                    )
                            else:
                                if not isinstance(value, numbers.Real):
                                    raise DatasetSortUnsupported(
                                        "The sort column contains values incompatible with its declared floating-point dtype."
                                    )
                                real_value = float(value)
                        batch.append((total_rows, int(is_null), integer_value, real_value, text_value))
                        total_rows += 1

                    connection.executemany(
                        """
                        INSERT INTO sort_index
                            (seq, is_null, sort_integer, sort_real, sort_text)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        batch,
                    )

                if original_source_signature != source_signature():
                    raise DatasetReadError(
                        "Dataset contents changed while the sorted page was being prepared."
                    )

                direction = "ASC" if ascending else "DESC"
                connection.execute(
                    f"CREATE INDEX sort_page_order ON sort_index "
                    f"(is_null ASC, {sort_column} {direction}, seq ASC)"
                )
                selected_sequences = [
                    int(row[0])
                    for row in connection.execute(
                        f"""
                        SELECT seq
                        FROM sort_index
                        ORDER BY is_null ASC, {sort_column} {direction}, seq ASC
                        LIMIT ? OFFSET ?
                        """,
                        (page_limit, page_offset),
                    ).fetchall()
                ]
            finally:
                connection.close()

            if not selected_sequences:
                if original_source_signature != source_signature():
                    raise DatasetReadError(
                        "Dataset contents changed while the sorted page was being prepared."
                    )
                return pd.DataFrame(columns=schema_columns), total_rows

            sequence_to_page = {
                sequence: page_position
                for page_position, sequence in enumerate(selected_sequences)
            }
            page_parts: list[pd.DataFrame | None] = [None] * len(selected_sequences)
            observed_rows = 0

            # Re-read the source and retain only rows requested by the sorted
            # ordinal page. Reapply the same query/filter transform so ordinals
            # are identical to the index-building pass.
            chunks = iter_csv_chunks(
                source,
                extension,
                dtype_map=sort_dtype_map,
                **reader_options,
            )
            for chunk in chunks:
                selected = transform(chunk) if transform is not None else chunk
                if not isinstance(selected, pd.DataFrame):
                    raise DatasetReadError("CSV sort filter did not return a DataFrame.")
                chunk_start = observed_rows
                chunk_end = chunk_start + len(selected)
                for sequence, page_position in sequence_to_page.items():
                    if chunk_start <= sequence < chunk_end:
                        page_parts[page_position] = selected.iloc[
                            [sequence - chunk_start]
                        ].copy()
                observed_rows = chunk_end

            if original_source_signature != source_signature():
                raise DatasetReadError(
                    "Dataset contents changed while the sorted page was being prepared."
                )

            if observed_rows != total_rows or any(part is None for part in page_parts):
                raise DatasetReadError(
                    "Dataset contents changed while the sorted page was being prepared."
                )
            return pd.concat(page_parts, ignore_index=True), total_rows
    except (DatasetReadError, DatasetSortUnsupported):
        raise
    except (OSError, sqlite3.Error, OverflowError) as exc:
        raise DatasetReadError(f"Unable to build a bounded sorted CSV page: {exc}") from exc


def iter_csv_sorted_export(
    path: str | Path,
    extension: str,
    *,
    sort_by: str,
    ascending: bool,
    columns: list[str],
    dtype_map: dict[str, str] | None,
    reader_options: dict[str, Any],
    transform=None,
    temp_dir: str | Path | None = None,
    flush_bytes: int = 65_536,
    max_spool_bytes: int = 512 * 1024 * 1024,
):
    """Stream a globally sorted CSV export using an on-disk SQLite spool.

    The selected, filtered CSV rows are serialized into SQLite while their
    typed sort keys and source ordinals are indexed. Only one Pandas chunk and
    a bounded output buffer are retained in Python memory. The temporary
    database is removed when the response iterator is exhausted or closed.
    """
    if not isinstance(sort_by, str) or not sort_by:
        raise DatasetSortUnsupported("A named sort column is required.")
    if not isinstance(ascending, bool):
        raise DatasetSortUnsupported("Sort direction must be explicit.")
    if not isinstance(columns, list) or not columns or any(
        not isinstance(column, str) or not column for column in columns
    ):
        raise DatasetReadError("At least one valid export column is required.")
    if isinstance(flush_bytes, bool) or int(flush_bytes) < 1:
        raise DatasetReadError("CSV export flush size must be a positive integer.")
    spool_limit = _check_limit(max_spool_bytes, "sorted-export-spool")

    dtype = str((dtype_map or {}).get(sort_by, ""))
    boolean_dtypes = {"bool", "boolean"}
    integer_dtypes = {
        "int8", "int16", "int32", "int64",
        "Int8", "Int16", "Int32", "Int64",
        "uint8", "uint16", "uint32",
        "UInt8", "UInt16", "UInt32",
    }
    real_dtypes = {
        "float16", "float32", "float64",
        "Float32", "Float64",
    }
    if dtype in boolean_dtypes:
        sort_kind, sort_column = "boolean", "sort_integer"
        sort_dtype_map = dtype_map
    elif dtype in integer_dtypes:
        sort_kind, sort_column = "integer", "sort_integer"
        sort_dtype_map = dtype_map
    elif dtype in real_dtypes:
        sort_kind, sort_column = "real", "sort_real"
        sort_dtype_map = dtype_map
    elif dtype in {"object", "string"}:
        sort_kind, sort_column = "text", "sort_text"
        sort_dtype_map = dict(dtype_map or {})
        sort_dtype_map[sort_by] = dtype
    else:
        sort_dtype_map = dtype_map
        raise DatasetSortUnsupported(
            "Streamed global CSV exports require an explicitly typed numeric or boolean sort column."
        )

    source = Path(path)

    def source_signature() -> tuple[int, int, int, int, int]:
        try:
            metadata = source.stat()
        except OSError as exc:
            raise DatasetReadError(
                "CSV source became unavailable during sorted export."
            ) from exc
        return (
            int(metadata.st_dev),
            int(metadata.st_ino),
            int(metadata.st_size),
            int(metadata.st_mtime_ns),
            int(metadata.st_ctime_ns),
        )

    def generate():
        from ..exports import iter_frame_csv, serialize_csv_row

        original_signature = source_signature()
        directory = Path(temp_dir) if temp_dir is not None else None
        if directory is not None:
            directory.mkdir(parents=True, exist_ok=True)

        with tempfile.TemporaryDirectory(
            prefix="dataforge-sort-export-",
            dir=str(directory) if directory is not None else None,
        ) as workspace:
            connection = sqlite3.connect(str(Path(workspace) / "sorted-export.sqlite3"))
            try:
                connection.execute("PRAGMA journal_mode=OFF")
                connection.execute("PRAGMA synchronous=OFF")
                connection.execute("PRAGMA temp_store=FILE")
                connection.execute("PRAGMA cache_size=-8192")
                connection.execute(
                    """
                    CREATE TABLE sorted_rows (
                        seq INTEGER PRIMARY KEY,
                        is_null INTEGER NOT NULL,
                        sort_integer INTEGER,
                        sort_real REAL,
                        sort_text TEXT,
                        csv_row BLOB NOT NULL
                    )
                    """
                )
                page_size = int(connection.execute("PRAGMA page_size").fetchone()[0])
                max_pages = spool_limit // page_size
                current_pages = int(connection.execute("PRAGMA page_count").fetchone()[0])
                if max_pages < current_pages:
                    raise DatasetReadError(
                        "The configured sorted-export spool limit is too small for the temporary SQLite database."
                    )
                connection.execute(f"PRAGMA max_page_count = {max_pages}")

                chunks = iter_csv_chunks(
                    source,
                    extension,
                    dtype_map=sort_dtype_map,
                    **reader_options,
                )
                sequence = 0
                batch: list[tuple[int, int, int | None, float | None, str | None, bytes]] = []
                batch_bytes = 0
                for chunk in chunks:
                    missing = [column for column in columns if column not in chunk.columns]
                    if sort_by not in chunk.columns or missing:
                        raise DatasetSortUnsupported(
                            "The requested sort/export columns are unavailable in the normalized CSV schema."
                        )
                    selected = transform(chunk) if transform is not None else chunk
                    if not isinstance(selected, pd.DataFrame):
                        raise DatasetReadError("CSV sort filter did not return a DataFrame.")
                    if selected.empty:
                        continue

                    sort_values = selected[sort_by].array
                    output_rows = selected[columns].itertuples(index=False, name=None)
                    for value, output_row in zip(sort_values, output_rows):
                        is_null = bool(pd.isna(value))
                        integer_value = None
                        real_value = None
                        text_value = None
                        if not is_null:
                            if sort_kind == "text":
                                if not isinstance(value, str):
                                    raise DatasetSortUnsupported(
                                        "The sort column contains non-string values; global mixed-type sorting uses the full-frame path."
                                    )
                                text_value = value
                            elif sort_kind == "boolean":
                                if not pd.api.types.is_bool(value):
                                    raise DatasetSortUnsupported(
                                        "The sort column contains values incompatible with its declared boolean dtype."
                                    )
                                integer_value = int(value)
                            elif sort_kind == "integer":
                                if not isinstance(value, numbers.Integral):
                                    raise DatasetSortUnsupported(
                                        "The sort column contains values incompatible with its declared integer dtype."
                                    )
                                integer_value = int(value)
                                if not -(2**63) <= integer_value < 2**63:
                                    raise DatasetSortUnsupported(
                                        "Unsigned integer values exceed SQLite's signed 64-bit sort-key range."
                                    )
                            else:
                                if not isinstance(value, numbers.Real):
                                    raise DatasetSortUnsupported(
                                        "The sort column contains values incompatible with its declared floating-point dtype."
                                    )
                                real_value = float(value)

                        csv_row = serialize_csv_row(output_row)
                        batch.append(
                            (sequence, int(is_null), integer_value, real_value, text_value, csv_row)
                        )
                        sequence += 1
                        batch_bytes += len(csv_row) + 64
                        if batch_bytes >= 1_048_576:
                            connection.executemany(
                                """
                                INSERT INTO sorted_rows
                                    (seq, is_null, sort_integer, sort_real, sort_text, csv_row)
                                VALUES (?, ?, ?, ?, ?, ?)
                                """,
                                batch,
                            )
                            batch.clear()
                            batch_bytes = 0

                if batch:
                    connection.executemany(
                        """
                        INSERT INTO sorted_rows
                            (seq, is_null, sort_integer, sort_real, sort_text, csv_row)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        batch,
                    )
                    batch.clear()

                if original_signature != source_signature():
                    raise DatasetReadError(
                        "Dataset contents changed while the sorted export was being prepared."
                    )

                direction = "ASC" if ascending else "DESC"
                connection.execute(
                    f"CREATE INDEX sorted_rows_order ON sorted_rows "
                    f"(is_null ASC, {sort_column} {direction}, seq ASC)"
                )

                yield from iter_frame_csv(
                    pd.DataFrame(columns=columns),
                    include_bom=True,
                    include_header=True,
                )
                cursor = connection.execute(
                    f"""
                    SELECT csv_row
                    FROM sorted_rows
                    ORDER BY is_null ASC, {sort_column} {direction}, seq ASC
                    """
                )
                output_buffer = bytearray()
                for (csv_row,) in cursor:
                    output_buffer.extend(csv_row)
                    if len(output_buffer) >= int(flush_bytes):
                        yield bytes(output_buffer)
                        output_buffer.clear()
                if output_buffer:
                    yield bytes(output_buffer)
            except sqlite3.Error as exc:
                raise DatasetReadError(
                    "Unable to build sorted CSV export within the configured "
                    f"{spool_limit:,}-byte temporary-database limit: {exc}"
                ) from exc
            finally:
                connection.close()

    return generate()


def read_csv_page(
    path: str | Path,
    extension: str,
    *,
    offset: int,
    limit: int,
    max_rows: int,
    max_columns: int,
    max_total_cells: int,
    max_file_bytes: int,
    max_field_chars: int,
    max_record_bytes: int,
    dtype_map: dict[str, str] | None = None,
) -> tuple[pd.DataFrame, int]:
    """Return one CSV-family page using bounded Pandas chunks after full preflight."""
    path = Path(path)
    if extension.lower() not in {"csv", "tsv", "txt"}:
        raise DatasetReadError("Chunked page reads currently support CSV, TSV and TXT.")
    if isinstance(offset, bool) or int(offset) < 0:
        raise DatasetReadError("Page offset must be a non-negative integer.")
    page_offset = int(offset)
    page_limit = _check_limit(limit, "page-size")
    row_limit = _check_limit(max_rows, "row")
    column_limit = _check_limit(max_columns, "column")
    cell_limit = _check_limit(max_total_cells, "total-cell")
    file_limit = _check_limit(max_file_bytes, "file-size")
    field_limit = _check_limit(max_field_chars, "field-size")
    record_limit = _check_limit(max_record_bytes, "record-size")

    try:
        file_size = path.stat().st_size
    except OSError as exc:
        raise DatasetReadError(f"Unable to inspect uploaded file: {exc}") from exc
    if file_limit is not None and file_size > file_limit:
        raise DatasetReadError(
            f"File exceeds the configured upload limit of {file_limit:,} bytes."
        )

    delimiter = "\t" if extension.lower() == "tsv" else None
    total_rows, header, selected_delimiter, encoding = _preflight_csv(
        path,
        delimiter,
        row_limit,
        column_limit,
        cell_limit,
        field_limit,
        record_limit,
    )
    normalized_header = _normalized_column_names(header)

    parts: list[pd.DataFrame] = []
    position = 0
    batch_size = min(1_024, page_limit)
    reader = pd.read_csv(
        path,
        sep=selected_delimiter,
        encoding=encoding,
        header=0,
        names=normalized_header,
        chunksize=batch_size,
        low_memory=False,
        dtype=dtype_map,
    )
    try:
        for batch in reader:
            batch_start = position
            position += len(batch)
            batch_end = position
            requested_end = page_offset + page_limit
            if batch_end <= page_offset:
                continue
            if batch_start >= requested_end:
                break
            start_in_batch = max(0, page_offset - batch_start)
            end_in_batch = min(len(batch), requested_end - batch_start)
            if end_in_batch > start_in_batch:
                parts.append(batch.iloc[start_in_batch:end_in_batch])
            if position >= requested_end:
                break
    except (UnicodeDecodeError, pd.errors.ParserError) as exc:
        raise DatasetReadError(f"Could not read CSV page: {exc}") from exc
    finally:
        reader.close()

    if parts:
        page = pd.concat(parts, ignore_index=True)
        page.columns = normalized_header
    else:
        page = pd.DataFrame(columns=normalized_header)
    return page, total_rows


def _json_record_dimensions(record: Any) -> tuple[set[str], int]:
    """Return flattened object columns and a conservative materialized-cell count."""
    columns: set[str] = set()
    cells = 0
    stack: list[tuple[Any, str, int]] = [(record, "", 0)]
    while stack:
        value, prefix, depth = stack.pop()
        if depth > 64:
            raise DatasetReadError("JSON nesting exceeds the maximum supported depth of 64.")
        if isinstance(value, dict):
            if not value:
                columns.add(prefix or "value")
                cells += 1
            for key, child in value.items():
                name = str(key)
                column = f"{prefix}.{name}" if prefix else name
                if isinstance(child, dict):
                    stack.append((child, column, depth + 1))
                else:
                    columns.add(column)
                    cells += 1
        elif isinstance(value, list):
            if not prefix:
                for index, child in enumerate(value):
                    column = str(index)
                    if isinstance(child, dict):
                        stack.append((child, column, depth + 1))
                    else:
                        columns.add(column)
                        cells += 1
            else:
                columns.add(prefix)
                cells += 1
        else:
            columns.add(prefix or "value")
            cells += 1
    return columns, cells


class _JSONStreamReader:
    """Incrementally decode a top-level JSON array without loading the file.

    This supports a JSON list of records and objects whose ``data`` property is
    a record array. Other document shapes are rejected when a row cap is active
    rather than falling back to an unbounded ``json.load``.
    """

    def __init__(
        self, path: Path, chunk_size: int = 65_536, max_record_chars: int = 8_388_608
    ) -> None:
        self._handle = path.open("r", encoding="utf-8-sig")
        self._decoder = json.JSONDecoder()
        self._chunk_size = chunk_size
        self._max_record_chars = int(max_record_chars)
        self._buffer = ""
        self._position = 0
        self._eof = False

    def close(self) -> None:
        self._handle.close()

    def _fill(self) -> None:
        if self._position:
            self._buffer = self._buffer[self._position:]
            self._position = 0
        chunk = self._handle.read(self._chunk_size)
        if chunk:
            self._buffer += chunk
        else:
            self._eof = True

    def _ensure(self) -> bool:
        while self._position >= len(self._buffer) and not self._eof:
            self._fill()
        return self._position < len(self._buffer)

    def skip_whitespace(self) -> None:
        while True:
            while self._position < len(self._buffer) and self._buffer[self._position].isspace():
                self._position += 1
            if self._position < len(self._buffer) or self._eof:
                return
            self._fill()

    def peek(self) -> str:
        self.skip_whitespace()
        if not self._ensure():
            return ""
        return self._buffer[self._position]

    def consume(self, expected: str) -> None:
        self.skip_whitespace()
        if not self._ensure() or self._buffer[self._position] != expected:
            raise DatasetReadError(f"Invalid JSON structure: expected {expected!r}.")
        self._position += 1

    def decode_value(self) -> Any:
        self.skip_whitespace()
        if not self._ensure():
            raise DatasetReadError("Unexpected end of JSON document.")
        start = self._position
        while True:
            try:
                value, end = self._decoder.raw_decode(self._buffer, start)
                if end - start > self._max_record_chars:
                    raise DatasetReadError(
                        f"JSON value exceeds the configured {self._max_record_chars:,}-character record limit."
                    )
                self._position = end
                return value
            except json.JSONDecodeError as exc:
                if len(self._buffer) - start > self._max_record_chars:
                    raise DatasetReadError(
                        f"JSON value exceeds the configured {self._max_record_chars:,}-character record limit."
                    ) from exc
                if self._eof:
                    raise DatasetReadError(f"Invalid JSON document: {exc.msg}.") from exc
                self._fill()
                # _fill compacts consumed content and resets the buffer position.
                start = 0

    def read_array(
        self,
        max_rows: int,
        max_columns: int | None,
        max_total_cells: int | None,
    ) -> list[Any]:
        self.consume("[")
        records: list[Any] = []
        seen_columns: set[str] = set()
        total_cells = 0
        if self.peek() == "]":
            self.consume("]")
            return records
        while True:
            record = self.decode_value()
            record_columns, record_cells = _json_record_dimensions(record)
            seen_columns.update(record_columns)
            total_cells += record_cells
            if max_columns is not None and len(seen_columns) > max_columns:
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {max_columns:,} columns."
                )
            if max_total_cells is not None and total_cells > max_total_cells:
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {max_total_cells:,} cells."
                )
            records.append(record)
            if max_total_cells is not None and len(records) * len(seen_columns) > max_total_cells:
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {max_total_cells:,} cells."
                )
            if len(records) > max_rows:
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {max_rows:,} rows."
                )
            separator = self.peek()
            if separator == ",":
                self.consume(",")
                continue
            if separator == "]":
                self.consume("]")
                return records
            raise DatasetReadError("Invalid JSON array: expected ',' or ']' after a record.")

    def iter_page_records(
        self,
        max_rows: int | None,
        max_columns: int | None,
        max_total_cells: int | None,
        seen_columns: set[str],
    ):
        """Yield records from a top-level array or object data array with limits."""
        first = self.peek()
        if first == "[":
            yield from self._iter_page_array(
                max_rows, max_columns, max_total_cells, seen_columns
            )
            if self.peek():
                raise DatasetReadError("Unexpected content after the JSON document.")
            return
        if first != "{":
            raise DatasetReadError(
                "Row-limited JSON must be a top-level array or an object containing a 'data' array."
            )

        self.consume("{")
        data_seen = False
        while self.peek() != "}":
            key = self.decode_value()
            if not isinstance(key, str):
                raise DatasetReadError("Invalid JSON object: property names must be strings.")
            self.consume(":")
            if key == "data" and self.peek() == "[":
                if data_seen:
                    raise DatasetPageUnsupported(
                        "Duplicate top-level JSON 'data' arrays require the legacy reader."
                    )
                data_seen = True
                yield from self._iter_page_array(
                    max_rows, max_columns, max_total_cells, seen_columns
                )
            else:
                self.decode_value()
            separator = self.peek()
            if separator == ",":
                self.consume(",")
                continue
            if separator == "}":
                break
            raise DatasetReadError("Invalid JSON object: expected ',' or '}'.")
        self.consume("}")
        if not data_seen:
            raise DatasetReadError(
                "Row-limited JSON objects must contain a top-level 'data' array. "
                "Convert this document to JSON Lines or a record array."
            )
        if self.peek():
            raise DatasetReadError("Unexpected content after the JSON document.")

    def _iter_page_array(
        self,
        max_rows: int | None,
        max_columns: int | None,
        max_total_cells: int | None,
        seen_columns: set[str],
    ):
        self.consume("[")
        rows = 0
        total_cells = 0
        if self.peek() == "]":
            self.consume("]")
            return
        while True:
            record = self.decode_value()
            record_columns, record_cells = _json_record_dimensions(record)
            seen_columns.update(record_columns)
            total_cells += record_cells
            rows += 1
            if max_columns is not None and len(seen_columns) > max_columns:
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {max_columns:,} columns."
                )
            if max_total_cells is not None and total_cells > max_total_cells:
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {max_total_cells:,} cells."
                )
            if max_total_cells is not None and rows * len(seen_columns) > max_total_cells:
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {max_total_cells:,} cells."
                )
            if max_rows is not None and rows > max_rows:
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {max_rows:,} rows."
                )
            yield record
            separator = self.peek()
            if separator == ",":
                self.consume(",")
                continue
            if separator == "]":
                self.consume("]")
                return
            raise DatasetReadError("Invalid JSON array: expected ',' or ']' after a record.")

    def read_records(
        self, max_rows: int, max_columns: int | None, max_total_cells: int | None
    ) -> list[Any]:
        first = self.peek()
        if first == "[":
            records = self.read_array(max_rows, max_columns, max_total_cells)
            if self.peek():
                raise DatasetReadError("Unexpected content after the JSON document.")
            return records
        if first != "{":
            raise DatasetReadError(
                "Row-limited JSON must be a top-level array or an object containing a 'data' array."
            )

        self.consume("{")
        records: list[Any] | None = None
        while self.peek() != "}":
            key = self.decode_value()
            if not isinstance(key, str):
                raise DatasetReadError("Invalid JSON object: property names must be strings.")
            self.consume(":")
            if key == "data" and self.peek() == "[":
                records = self.read_array(max_rows, max_columns, max_total_cells)
            else:
                # Metadata and non-row properties are decoded one value at a
                # time. The potentially large record array is always bounded.
                self.decode_value()
            separator = self.peek()
            if separator == ",":
                self.consume(",")
                continue
            if separator == "}":
                break
            raise DatasetReadError("Invalid JSON object: expected ',' or '}'.")
        self.consume("}")
        if records is None:
            raise DatasetReadError(
                "Row-limited JSON objects must contain a top-level 'data' array. "
                "Convert this document to JSON Lines or a record array."
            )
        if self.peek():
            raise DatasetReadError("Unexpected content after the JSON document.")
        return records


def _read_json_bounded(
    path: Path,
    max_rows: int,
    max_columns: int | None = None,
    max_total_cells: int | None = None,
    max_record_bytes: int = 8_388_608,
) -> pd.DataFrame:
    reader = _JSONStreamReader(
        path,
        chunk_size=min(65_536, max_record_bytes + 1),
        max_record_chars=max_record_bytes,
    )
    try:
        records = reader.read_records(max_rows, max_columns, max_total_cells)
    finally:
        reader.close()
    if not records:
        raise DatasetReadError("The file does not contain any data records.")
    frame = pd.json_normalize(records)
    if max_columns is not None and len(frame.columns) > max_columns:
        raise DatasetReadError(
            f"Dataset exceeds the configured limit of {max_columns:,} columns."
        )
    if max_total_cells is not None and len(frame) * len(frame.columns) > max_total_cells:
        raise DatasetReadError(
            f"Dataset exceeds the configured limit of {max_total_cells:,} cells."
        )
    return frame





def read_excel_page(
    path: str | Path,
    extension: str,
    *,
    offset: int,
    limit: int,
    max_rows: int | None,
    max_columns: int | None,
    max_total_cells: int | None,
    max_file_bytes: int | None,
    max_archive_entries: int,
    max_expanded_bytes: int,
    max_compression_ratio: float,
    columns: list[str],
    dtype_map: dict[str, str] | None = None,
    datetime_dtypes: dict[str, str] | None = None,
    transform=None,
) -> tuple[pd.DataFrame, int]:
    """Read an XLSX/XLSM page using openpyxl read-only row iteration.

    The existing ZIP and worksheet-dimension preflight is reused. Only rows in
    the requested page are retained; a final pass count trims trailing blank
    worksheet rows in the same way Pandas read_excel does. XLS is declined to
    the legacy engine path because its date/type semantics differ.
    """
    if extension.lower() not in {"xlsx", "xlsm"}:
        raise DatasetPageUnsupported(
            "Bounded Excel pages currently support XLSX and XLSM workbooks."
        )
    if isinstance(offset, bool) or int(offset) < 0:
        raise DatasetReadError("Page offset must be a non-negative integer.")
    page_offset = int(offset)
    page_limit = _check_limit(limit, "page-size")
    row_limit = _check_limit(max_rows, "row")
    column_limit = _check_limit(max_columns, "column")
    cell_limit = _check_limit(max_total_cells, "total-cell")
    file_limit = _check_limit(max_file_bytes, "file-size")
    source = Path(path)

    try:
        before = source.stat()
    except OSError as exc:
        raise DatasetReadError(f"Unable to inspect Excel workbook: {exc}") from exc
    if file_limit is not None and before.st_size > file_limit:
        raise DatasetReadError(
            f"File exceeds the configured upload limit of {file_limit:,} bytes."
        )
    original_signature = (
        int(before.st_dev), int(before.st_ino), int(before.st_size),
        int(before.st_mtime_ns), int(before.st_ctime_ns),
    )

    _preflight_excel(
        source,
        extension.lower(),
        max_rows=row_limit,
        max_columns=column_limit,
        max_total_cells=cell_limit,
        max_archive_entries=max_archive_entries,
        max_expanded_bytes=max_expanded_bytes,
        max_compression_ratio=max_compression_ratio,
    )

    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise DatasetReadError(
            "The optional openpyxl package is required for bounded Excel pages."
        ) from exc

    workbook = None
    page_rows: list[tuple[int, tuple[Any, ...]]] = []
    selected_parts: list[pd.DataFrame] = []
    row_batch: list[tuple[Any, ...]] = []
    matched_rows = 0
    header_values: tuple[Any, ...] | None = None
    last_nonempty_row = 0
    last_nonempty_column = 0
    physical_data_rows = 0
    page_end = page_offset + page_limit
    # Pandas' default Excel parser treats these tokens as missing values.
    na_tokens = {
        "", "#N/A", "#N/A N/A", "#NA", "-1.#IND", "-1.#QNAN",
        "-NaN", "-nan", "1.#IND", "1.#QNAN", "N/A", "NA",
        "NULL", "NaN", "None", "n/a", "nan", "null",
    }

    def is_missing(value: Any) -> bool:
        return value is None or (
            isinstance(value, str) and value in na_tokens
        )

    def clean_cell(value: Any) -> Any:
        return None if is_missing(value) else value

    def process_excel_batch(rows: list[tuple[Any, ...]]) -> None:
        nonlocal matched_rows
        if not rows:
            return
        normalized_rows = []
        for row in rows:
            values = [clean_cell(value) for value in row[:len(columns)]]
            values.extend([None] * (len(columns) - len(values)))
            normalized_rows.append(values)
        frame = pd.DataFrame(normalized_rows, columns=columns)
        for column, dtype in (dtype_map or {}).items():
            if column not in frame.columns:
                continue
            try:
                frame[column] = frame[column].astype(dtype)
            except (TypeError, ValueError) as exc:
                raise DatasetPageUnsupported(
                    f"Could not preserve the upload-time dtype for Excel column '{column}'."
                ) from exc
        for column, dtype in (datetime_dtypes or {}).items():
            if column not in frame.columns:
                continue
            try:
                if dtype.startswith("datetime64[ns, ") and dtype.endswith("]"):
                    timezone = dtype[len("datetime64[ns, "):-1]
                    values = pd.to_datetime(frame[column], errors="coerce", utc=True)
                    frame[column] = values.dt.tz_convert(timezone)
                else:
                    frame[column] = pd.to_datetime(frame[column], errors="coerce")
            except (TypeError, ValueError) as exc:
                raise DatasetPageUnsupported(
                    f"Could not preserve the upload-time datetime dtype for Excel column '{column}'."
                ) from exc
        filtered = transform(frame)
        if not isinstance(filtered, pd.DataFrame):
            raise DatasetReadError("Data Explorer Excel filter did not return a DataFrame.")
        filtered_end = matched_rows + len(filtered)
        if filtered_end > page_offset and matched_rows < page_end:
            slice_start = max(0, page_offset - matched_rows)
            slice_end = min(len(filtered), page_end - matched_rows)
            if slice_end > slice_start:
                selected_parts.append(filtered.iloc[slice_start:slice_end].copy())
        matched_rows = filtered_end

    try:
        workbook = load_workbook(
            source,
            read_only=True,
            data_only=True,
            keep_links=False,
        )
        if not workbook.worksheets:
            raise DatasetReadError("The workbook contains no worksheets.")
        worksheet = workbook.worksheets[0]
        rows = worksheet.iter_rows(values_only=True)
        header_values = next(rows, None)
        if header_values is None:
            raise DatasetReadError("The workbook's first worksheet is empty.")

        for raw_row in rows:
            physical_data_rows += 1
            row_values = tuple(raw_row)
            nonempty_positions = [
                index for index, value in enumerate(row_values)
                if not is_missing(value)
            ]
            if nonempty_positions:
                last_nonempty_row = physical_data_rows
                last_nonempty_column = max(
                    last_nonempty_column,
                    max(nonempty_positions) + 1,
                )
            if (
                row_limit is not None
                and physical_data_rows > row_limit
            ):
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {row_limit:,} rows."
                )
            if (
                cell_limit is not None
                and physical_data_rows * max(1, int(worksheet.max_column or 0)) > cell_limit
            ):
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {cell_limit:,} cells."
                )
            if transform is None:
                if page_offset <= physical_data_rows - 1 < page_end:
                    page_rows.append((physical_data_rows - 1, row_values))
            elif nonempty_positions:
                row_batch.append(row_values)
                if len(row_batch) >= 2_000:
                    process_excel_batch(row_batch)
                    row_batch.clear()
            # Fully blank worksheet rows are skipped, matching pandas' default
            # blank-row handling and avoiding an unbounded pending-blank buffer.
    except DatasetReadError:
        raise
    except Exception as exc:
        raise DatasetReadError(f"Unable to read a bounded Excel page: {exc}") from exc
    finally:
        if workbook is not None:
            workbook.close()

    if header_values is None:
        raise DatasetReadError("The workbook's first worksheet is empty.")
    used_columns = max(
        last_nonempty_column,
        max(
            (index + 1 for index, value in enumerate(header_values) if not is_missing(value)),
            default=0,
        ),
    )
    if used_columns < 1:
        raise DatasetReadError("The workbook's first worksheet is empty.")
    if column_limit is not None and used_columns > column_limit:
        raise DatasetReadError(
            f"Dataset exceeds the configured limit of {column_limit:,} columns."
        )
    actual_columns = _normalized_column_names(header_values[:used_columns])
    if actual_columns != columns:
        raise DatasetPageUnsupported(
            "The Excel worksheet header differs from the upload-time dataset profile."
        )

    if transform is not None and row_batch:
        process_excel_batch(row_batch)
        row_batch.clear()

    if transform is None:
        selected_rows = [
            [clean_cell(value) for value in row[:used_columns]]
            for ordinal, row in page_rows
            if ordinal < last_nonempty_row
        ]
        frame = pd.DataFrame(selected_rows, columns=actual_columns)
    else:
        frame = (
            pd.concat(selected_parts, ignore_index=True)
            if selected_parts else pd.DataFrame(columns=columns)
        )
    if len(frame.columns) > len(columns):
        raise DatasetPageUnsupported(
            "The Excel page contains more columns than the upload-time profile."
        )
    frame = frame.reindex(columns=columns)

    for column, dtype in (dtype_map or {}).items():
        if column not in frame.columns:
            continue
        try:
            frame[column] = frame[column].astype(dtype)
        except (TypeError, ValueError) as exc:
            raise DatasetPageUnsupported(
                f"Could not preserve the upload-time dtype for Excel column '{column}'."
            ) from exc
    for column, dtype in (datetime_dtypes or {}).items():
        if column not in frame.columns:
            continue
        try:
            if dtype.startswith("datetime64[ns, ") and dtype.endswith("]"):
                timezone = dtype[len("datetime64[ns, "):-1]
                values = pd.to_datetime(frame[column], errors="coerce", utc=True)
                frame[column] = values.dt.tz_convert(timezone)
            else:
                frame[column] = pd.to_datetime(frame[column], errors="coerce")
        except (TypeError, ValueError) as exc:
            raise DatasetPageUnsupported(
                f"Could not preserve the upload-time datetime dtype for Excel column '{column}'."
            ) from exc

    after = source.stat()
    current_signature = (
        int(after.st_dev), int(after.st_ino), int(after.st_size),
        int(after.st_mtime_ns), int(after.st_ctime_ns),
    )
    if current_signature != original_signature:
        raise DatasetReadError(
            "Dataset contents changed while the Excel page was being prepared."
        )
    return frame, (matched_rows if transform is not None else last_nonempty_row)

def iter_excel_frames(
    path: str | Path,
    extension: str,
    *,
    max_rows: int | None,
    max_columns: int | None,
    max_total_cells: int | None,
    max_file_bytes: int | None,
    max_archive_entries: int,
    max_expanded_bytes: int,
    max_compression_ratio: float,
    columns: list[str],
    dtype_map: dict[str, str] | None = None,
    datetime_dtypes: dict[str, str] | None = None,
    chunk_size: int = 2_000,
):
    """Yield bounded XLSX/XLSM DataFrames with upload-time schema metadata.

    A first read-only pass finds the last non-empty row and validates dimensions;
    a second read-only pass emits fixed-size batches. This avoids retaining the
    worksheet or an unbounded trailing-blank buffer in memory.
    """
    ext = str(extension).lower()
    if ext not in {"xlsx", "xlsm"}:
        raise DatasetPageUnsupported(
            "Bounded Excel chunks currently support XLSX and XLSM workbooks."
        )
    if not isinstance(columns, list) or any(not isinstance(name, str) for name in columns):
        raise DatasetReadError("Excel profile columns must be a list of names.")
    batch_limit = _check_limit(chunk_size, "chunk-size")
    row_limit = _check_limit(max_rows, "row")
    column_limit = _check_limit(max_columns, "column")
    cell_limit = _check_limit(max_total_cells, "total-cell")
    file_limit = _check_limit(max_file_bytes, "file-size")
    source = Path(path)
    try:
        before = source.stat()
    except OSError as exc:
        raise DatasetReadError(f"Unable to inspect Excel workbook: {exc}") from exc
    if file_limit is not None and before.st_size > file_limit:
        raise DatasetReadError(
            f"File exceeds the configured upload limit of {file_limit:,} bytes."
        )
    signature = (
        int(before.st_dev), int(before.st_ino), int(before.st_size),
        int(before.st_mtime_ns), int(before.st_ctime_ns),
    )
    _preflight_excel(
        source,
        ext,
        max_rows=row_limit,
        max_columns=column_limit,
        max_total_cells=cell_limit,
        max_archive_entries=max_archive_entries,
        max_expanded_bytes=max_expanded_bytes,
        max_compression_ratio=max_compression_ratio,
    )
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise DatasetReadError(
            "The optional openpyxl package is required for bounded Excel chunks."
        ) from exc

    na_tokens = {
        "", "#N/A", "#N/A N/A", "#NA", "-1.#IND", "-1.#QNAN",
        "-NaN", "-nan", "1.#IND", "1.#QNAN", "N/A", "NA",
        "NULL", "NaN", "None", "n/a", "nan", "null",
    }

    def is_missing(value: Any) -> bool:
        return value is None or (
            isinstance(value, str) and value in na_tokens
        )

    def clean_cell(value: Any) -> Any:
        return None if is_missing(value) else value

    workbook = None
    header_values = None
    last_nonempty_row = 0
    last_nonempty_column = 0
    physical_data_rows = 0
    try:
        workbook = load_workbook(
            source, read_only=True, data_only=True, keep_links=False
        )
        if not workbook.worksheets:
            raise DatasetReadError("The workbook contains no worksheets.")
        worksheet = workbook.worksheets[0]
        rows = worksheet.iter_rows(values_only=True)
        header_values = next(rows, None)
        if header_values is None:
            raise DatasetReadError("The workbook's first worksheet is empty.")
        for raw_row in rows:
            physical_data_rows += 1
            nonempty = [
                index for index, value in enumerate(raw_row)
                if not is_missing(value)
            ]
            if nonempty:
                last_nonempty_row = physical_data_rows
                last_nonempty_column = max(
                    last_nonempty_column, max(nonempty) + 1
                )
            if row_limit is not None and physical_data_rows > row_limit:
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {row_limit:,} rows."
                )
            if (
                cell_limit is not None
                and physical_data_rows * max(1, int(worksheet.max_column or 0))
                > cell_limit
            ):
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {cell_limit:,} cells."
                )
    except (DatasetReadError, DatasetPageUnsupported):
        raise
    except Exception as exc:
        raise DatasetReadError(f"Unable to inspect bounded Excel rows: {exc}") from exc
    finally:
        if workbook is not None:
            workbook.close()

    header_width = max(
        (index + 1 for index, value in enumerate(header_values) if not is_missing(value)),
        default=0,
    )
    used_columns = max(last_nonempty_column, header_width)
    if used_columns < 1:
        raise DatasetReadError("The workbook's first worksheet is empty.")
    if column_limit is not None and used_columns > column_limit:
        raise DatasetReadError(
            f"Dataset exceeds the configured limit of {column_limit:,} columns."
        )
    actual_columns = _normalized_column_names(header_values[:used_columns])
    if actual_columns != columns:
        raise DatasetPageUnsupported(
            "The Excel worksheet header differs from the upload-time dataset profile."
        )
    if last_nonempty_row < 1:
        raise DatasetReadError("The workbook does not contain any data records.")

    workbook = None
    batch: list[list[Any]] = []

    def restore_types(frame: pd.DataFrame) -> pd.DataFrame:
        for column, dtype in (dtype_map or {}).items():
            if column not in frame.columns:
                continue
            try:
                frame[column] = frame[column].astype(dtype)
            except (TypeError, ValueError) as exc:
                raise DatasetPageUnsupported(
                    f"Could not preserve the upload-time dtype for Excel column '{column}'."
                ) from exc
        for column, dtype in (datetime_dtypes or {}).items():
            if column not in frame.columns:
                continue
            try:
                if dtype.startswith("datetime64[ns, ") and dtype.endswith("]"):
                    timezone = dtype[len("datetime64[ns, "):-1]
                    values = pd.to_datetime(frame[column], errors="coerce", utc=True)
                    frame[column] = values.dt.tz_convert(timezone)
                else:
                    frame[column] = pd.to_datetime(frame[column], errors="coerce")
            except (TypeError, ValueError) as exc:
                raise DatasetPageUnsupported(
                    f"Could not preserve the upload-time datetime dtype for Excel column '{column}'."
                ) from exc
        return frame

    try:
        workbook = load_workbook(
            source, read_only=True, data_only=True, keep_links=False
        )
        worksheet = workbook.worksheets[0]
        rows = worksheet.iter_rows(values_only=True)
        next(rows, None)
        for ordinal, raw_row in enumerate(rows, start=1):
            if ordinal > last_nonempty_row:
                break
            values = [clean_cell(value) for value in tuple(raw_row)[:used_columns]]
            values.extend([None] * (used_columns - len(values)))
            batch.append(values)
            if len(batch) >= batch_limit:
                frame = pd.DataFrame(batch, columns=actual_columns)
                yield restore_types(frame)
                batch.clear()
        if batch:
            frame = pd.DataFrame(batch, columns=actual_columns)
            yield restore_types(frame)
            batch.clear()
    except (DatasetReadError, DatasetPageUnsupported):
        raise
    except Exception as exc:
        raise DatasetReadError(f"Unable to stream bounded Excel rows: {exc}") from exc
    finally:
        if workbook is not None:
            workbook.close()

    after = source.stat()
    current_signature = (
        int(after.st_dev), int(after.st_ino), int(after.st_size),
        int(after.st_mtime_ns), int(after.st_ctime_ns),
    )
    if current_signature != signature:
        raise DatasetReadError(
            "Dataset contents changed while Excel chunks were being prepared."
        )


def read_json_page(
    path: str | Path,
    *,
    offset: int,
    limit: int,
    max_rows: int | None,
    max_columns: int | None,
    max_total_cells: int | None,
    max_file_bytes: int | None,
    max_record_bytes: int,
    columns: list[str],
    dtype_map: dict[str, str] | None = None,
    datetime_dtypes: dict[str, str] | None = None,
    transform=None,
) -> tuple[pd.DataFrame, int]:
    """Read a page from a JSON record array or top-level data array."""
    if isinstance(offset, bool) or int(offset) < 0:
        raise DatasetReadError("Page offset must be a non-negative integer.")
    page_offset = int(offset)
    page_limit = _check_limit(limit, "page-size")
    row_limit = _check_limit(max_rows, "row")
    column_limit = _check_limit(max_columns, "column")
    cell_limit = _check_limit(max_total_cells, "total-cell")
    file_limit = _check_limit(max_file_bytes, "file-size")
    record_limit = _check_limit(max_record_bytes, "record-size")
    if not isinstance(columns, list) or any(not isinstance(name, str) for name in columns):
        raise DatasetReadError("JSON page columns must be a list of names.")

    source = Path(path)
    try:
        before = source.stat()
    except OSError as exc:
        raise DatasetReadError(f"Unable to inspect JSON file: {exc}") from exc
    if file_limit is not None and before.st_size > file_limit:
        raise DatasetReadError(
            f"File exceeds the configured upload limit of {file_limit:,} bytes."
        )
    original_signature = (
        int(before.st_dev), int(before.st_ino), int(before.st_size),
        int(before.st_mtime_ns), int(before.st_ctime_ns),
    )

    def restore_types(frame: pd.DataFrame) -> pd.DataFrame:
        selected = frame.reindex(columns=columns).copy()
        for column, dtype in (dtype_map or {}).items():
            if column not in selected.columns:
                continue
            try:
                selected[column] = selected[column].astype(dtype)
            except (TypeError, ValueError) as exc:
                raise DatasetPageUnsupported(
                    f"Could not preserve the upload-time dtype for JSON column '{column}'."
                ) from exc
        for column, dtype in (datetime_dtypes or {}).items():
            if column not in selected.columns:
                continue
            try:
                if dtype.startswith("datetime64[ns, ") and dtype.endswith("]"):
                    timezone = dtype[len("datetime64[ns, "):-1]
                    values = pd.to_datetime(selected[column], errors="coerce", utc=True)
                    selected[column] = values.dt.tz_convert(timezone)
                else:
                    selected[column] = pd.to_datetime(selected[column], errors="coerce")
            except (TypeError, ValueError) as exc:
                raise DatasetPageUnsupported(
                    f"Could not preserve the upload-time datetime dtype for JSON column '{column}'."
                ) from exc
        return selected

    reader = _JSONStreamReader(
        source,
        chunk_size=min(65_536, (record_limit or 8_388_608) + 1),
        max_record_chars=record_limit or 8_388_608,
    )
    seen_columns: set[str] = set()
    page_records: list[Any] = []
    record_batch: list[Any] = []
    selected_parts: list[pd.DataFrame] = []
    total_rows = 0
    matched_rows = 0
    page_end = page_offset + page_limit

    def process_batch(records: list[Any]) -> None:
        nonlocal matched_rows
        if not records:
            return
        try:
            normalized = pd.json_normalize(records)
            if len(normalized.columns) > len(columns):
                raise DatasetPageUnsupported(
                    "The JSON page normalized to more columns than the upload-time profile."
                )
            normalized = restore_types(normalized)
            filtered = transform(normalized)
            if not isinstance(filtered, pd.DataFrame):
                raise DatasetReadError("Data Explorer JSON filter did not return a DataFrame.")
            filtered_end = matched_rows + len(filtered)
            if filtered_end > page_offset and matched_rows < page_end:
                slice_start = max(0, page_offset - matched_rows)
                slice_end = min(len(filtered), page_end - matched_rows)
                if slice_end > slice_start:
                    selected_parts.append(filtered.iloc[slice_start:slice_end].copy())
            matched_rows = filtered_end
        except DatasetPageUnsupported:
            raise
        except (ValueError, TypeError) as exc:
            if exc.__class__.__name__ == "AnalysisError":
                raise
            raise DatasetReadError(f"Could not normalize a bounded JSON filter batch: {exc}") from exc

    try:
        for record in reader.iter_page_records(
            row_limit, column_limit, cell_limit, seen_columns
        ):
            if transform is None:
                if page_offset <= total_rows < page_end:
                    page_records.append(record)
            else:
                record_batch.append(record)
                if len(record_batch) >= 2_000:
                    process_batch(record_batch)
                    record_batch.clear()
            total_rows += 1

        if transform is not None and record_batch:
            process_batch(record_batch)
            record_batch.clear()
    finally:
        reader.close()

    if total_rows == 0:
        raise DatasetReadError("The file does not contain any data records.")
    if seen_columns and not seen_columns.issubset(set(columns)):
        raise DatasetPageUnsupported(
            "The JSON document contains columns that differ from the upload-time profile."
        )

    if transform is None:
        try:
            frame = pd.json_normalize(page_records)
            if len(frame.columns) > len(columns):
                raise DatasetPageUnsupported(
                    "The JSON page normalized to more columns than the upload-time profile."
                )
            frame = restore_types(frame)
        except DatasetPageUnsupported:
            raise
        except (ValueError, TypeError) as exc:
            if exc.__class__.__name__ == "AnalysisError":
                raise
            raise DatasetReadError(f"Could not normalize a bounded JSON page: {exc}") from exc
        result_rows = total_rows
    else:
        frame = (
            pd.concat(selected_parts, ignore_index=True)
            if selected_parts
            else pd.DataFrame(columns=columns)
        )
        result_rows = matched_rows

    after = source.stat()
    current_signature = (
        int(after.st_dev), int(after.st_ino), int(after.st_size),
        int(after.st_mtime_ns), int(after.st_ctime_ns),
    )
    if current_signature != original_signature:
        raise DatasetReadError(
            "Dataset contents changed while the JSON page was being prepared."
        )
    return frame, result_rows
def _bounded_arrow_table_to_frame(
    pa: Any,
    schema: Any,
    batches: Iterable[Any],
    max_rows: int | None,
    max_columns: int | None = None,
    max_total_cells: int | None = None,
) -> pd.DataFrame:
    """Convert Arrow batches only after enforcing row, width and cell limits."""
    schema_columns = getattr(schema, "num_fields", None)
    if schema_columns is not None and max_columns is not None:
        if int(schema_columns) > max_columns:
            raise DatasetReadError(
                f"Dataset exceeds the configured limit of {max_columns:,} columns."
            )

    selected: list[Any] = []
    row_count = 0
    row_cap = max_rows + 1 if max_rows is not None else None

    for batch in batches:
        if row_cap is not None:
            remaining = row_cap - row_count
            if remaining <= 0:
                break
            if batch.num_rows > remaining:
                batch = batch.slice(0, remaining)
        next_row_count = row_count + int(batch.num_rows)
        if (
            max_total_cells is not None
            and schema_columns is not None
            and next_row_count * int(schema_columns) > max_total_cells
        ):
            raise DatasetReadError(
                f"Dataset exceeds the configured limit of {max_total_cells:,} cells."
            )
        if batch.num_rows:
            selected.append(batch)
            row_count = next_row_count
        if row_cap is not None and row_count >= row_cap:
            break

    table = pa.Table.from_batches(selected, schema=schema)
    return table.to_pandas()


def _preflight_jsonl(
    path: Path,
    *,
    max_rows: int | None,
    max_columns: int | None,
    max_total_cells: int | None,
    max_record_bytes: int,
) -> int:
    """Validate JSON Lines one record at a time before Pandas reads the file."""
    rows = 0
    cells = 0
    columns: set[str] = set()
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            while True:
                line = handle.readline(max_record_bytes + 1)
                if line == "":
                    break
                if len(line.encode("utf-8")) > max_record_bytes:
                    raise DatasetReadError(
                        f"JSON Lines record exceeds the configured {max_record_bytes:,}-byte limit."
                    )
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise DatasetReadError(
                        f"Invalid JSON Lines record {rows + 1}: {exc.msg}."
                    ) from exc
                record_columns, record_cells = _json_record_dimensions(record)
                columns.update(record_columns)
                cells += record_cells
                rows += 1
                if max_total_cells is not None and rows * len(columns) > max_total_cells:
                    raise DatasetReadError(
                        f"Dataset exceeds the configured limit of {max_total_cells:,} cells."
                    )
                if max_rows is not None and rows > max_rows:
                    raise DatasetReadError(
                        f"Dataset exceeds the configured limit of {max_rows:,} rows."
                    )
                if max_columns is not None and len(columns) > max_columns:
                    raise DatasetReadError(
                        f"Dataset exceeds the configured limit of {max_columns:,} columns."
                    )
                if max_total_cells is not None and cells > max_total_cells:
                    raise DatasetReadError(
                        f"Dataset exceeds the configured limit of {max_total_cells:,} cells."
                    )
    except DatasetReadError:
        raise
    except UnicodeDecodeError as exc:
        raise DatasetReadError("JSON Lines file must be valid UTF-8.") from exc
    except OSError as exc:
        raise DatasetReadError(f"Unable to preflight JSON Lines file: {exc}") from exc
    return rows


def read_jsonl_page(
    path: str | Path,
    *,
    offset: int,
    limit: int,
    max_rows: int | None,
    max_columns: int | None,
    max_total_cells: int | None,
    max_file_bytes: int | None,
    max_record_bytes: int,
    columns: list[str],
    dtype_map: dict[str, str] | None = None,
    datetime_dtypes: dict[str, str] | None = None,
    transform=None,
) -> tuple[pd.DataFrame, int]:
    """Return a bounded JSON Lines page after complete record/size preflight."""
    if isinstance(offset, bool) or int(offset) < 0:
        raise DatasetReadError("Page offset must be a non-negative integer.")
    page_offset = int(offset)
    page_limit = _check_limit(limit, "page-size")
    row_limit = _check_limit(max_rows, "row")
    column_limit = _check_limit(max_columns, "column")
    cell_limit = _check_limit(max_total_cells, "total-cell")
    file_limit = _check_limit(max_file_bytes, "file-size")
    record_limit = _check_limit(max_record_bytes, "record-size")
    if not isinstance(columns, list) or any(not isinstance(name, str) for name in columns):
        raise DatasetReadError("JSON Lines page columns must be a list of names.")

    source = Path(path)
    try:
        before = source.stat()
    except OSError as exc:
        raise DatasetReadError(f"Unable to inspect JSON Lines file: {exc}") from exc
    if file_limit is not None and before.st_size > file_limit:
        raise DatasetReadError(
            f"File exceeds the configured upload limit of {file_limit:,} bytes."
        )
    original_signature = (
        int(before.st_dev), int(before.st_ino), int(before.st_size),
        int(before.st_mtime_ns), int(before.st_ctime_ns),
    )

    total_rows = _preflight_jsonl(
        source,
        max_rows=row_limit,
        max_columns=column_limit,
        max_total_cells=cell_limit,
        max_record_bytes=record_limit or 8_388_608,
    )
    if total_rows == 0:
        raise DatasetReadError("Dataset contains no data rows.")

    def restore_types(frame: pd.DataFrame) -> pd.DataFrame:
        selected = frame.reindex(columns=columns).copy()
        for column, dtype in (dtype_map or {}).items():
            if column not in selected.columns:
                continue
            try:
                selected[column] = selected[column].astype(dtype)
            except (TypeError, ValueError) as exc:
                raise DatasetPageUnsupported(
                    f"Could not preserve the upload-time dtype for JSON Lines column '{column}'."
                ) from exc
        for column, dtype in (datetime_dtypes or {}).items():
            if column not in selected.columns:
                continue
            try:
                if dtype.startswith("datetime64[ns, ") and dtype.endswith("]"):
                    timezone = dtype[len("datetime64[ns, "):-1]
                    values = pd.to_datetime(selected[column], errors="coerce", utc=True)
                    selected[column] = values.dt.tz_convert(timezone)
                else:
                    selected[column] = pd.to_datetime(selected[column], errors="coerce")
            except (TypeError, ValueError) as exc:
                raise DatasetPageUnsupported(
                    f"Could not preserve the upload-time datetime dtype for JSON Lines column '{column}'."
                ) from exc
        return selected

    reader = None
    try:
        reader = pd.read_json(
            source,
            lines=True,
            chunksize=2_000,
            dtype=dtype_map or True,
            convert_dates=False,
            encoding="utf-8-sig",
        )
        row_cursor = 0
        matched_rows = 0
        page_end = page_offset + page_limit
        selected_parts: list[pd.DataFrame] = []
        for chunk in reader:
            chunk_rows = len(chunk)
            chunk_end = row_cursor + chunk_rows
            if transform is None:
                if chunk_end > page_offset and row_cursor < page_end:
                    slice_start = max(0, page_offset - row_cursor)
                    slice_end = min(chunk_rows, page_end - row_cursor)
                    if slice_end > slice_start:
                        selected_parts.append(
                            restore_types(chunk.iloc[slice_start:slice_end])
                        )
            else:
                normalized = restore_types(chunk)
                filtered = transform(normalized)
                if not isinstance(filtered, pd.DataFrame):
                    raise DatasetReadError("Data Explorer JSONL filter did not return a DataFrame.")
                filtered_end = matched_rows + len(filtered)
                if filtered_end > page_offset and matched_rows < page_end:
                    slice_start = max(0, page_offset - matched_rows)
                    slice_end = min(len(filtered), page_end - matched_rows)
                    if slice_end > slice_start:
                        selected_parts.append(filtered.iloc[slice_start:slice_end].copy())
                matched_rows = filtered_end
            row_cursor = chunk_end
            if transform is None and row_cursor >= page_end:
                break

        page_frame = (
            pd.concat(selected_parts, ignore_index=True)
            if selected_parts
            else pd.DataFrame(columns=columns)
        )
    except DatasetPageUnsupported:
        raise
    except (ValueError, TypeError, UnicodeDecodeError, pd.errors.ParserError) as exc:
        if exc.__class__.__name__ == "AnalysisError":
            raise
        raise DatasetReadError(f"Could not read a bounded JSON Lines page: {exc}") from exc
    finally:
        if reader is not None and hasattr(reader, "close"):
            reader.close()

    after = source.stat()
    current_signature = (
        int(after.st_dev), int(after.st_ino), int(after.st_size),
        int(after.st_mtime_ns), int(after.st_ctime_ns),
    )
    if current_signature != original_signature:
        raise DatasetReadError(
            "Dataset contents changed while the JSON Lines page was being prepared."
        )
    return page_frame, (total_rows if transform is None else matched_rows)


def iter_json_frames(
    path: str | Path,
    extension: str,
    *,
    max_rows: int | None,
    max_columns: int | None,
    max_total_cells: int | None,
    max_file_bytes: int | None,
    max_record_bytes: int,
    columns: list[str],
    dtype_map: dict[str, str] | None = None,
    datetime_dtypes: dict[str, str] | None = None,
    chunk_size: int = 2_000,
):
    """Yield bounded, upload-schema-normalized JSON/JSONL DataFrames.

    The iterator is intended for disk-backed Data Explorer operations which
    must scan the complete input without materializing a full DataFrame.
    Complete parser preflight and a source-identity check are preserved.
    """
    ext = str(extension).lower()
    if ext not in {"json", "jsonl", "ndjson"}:
        raise DatasetReadError("Incremental JSON frames support JSON and JSON Lines only.")
    if not isinstance(columns, list) or any(not isinstance(name, str) for name in columns):
        raise DatasetReadError("JSON page columns must be a list of names.")
    batch_limit = _check_limit(chunk_size, "chunk-size")
    row_limit = _check_limit(max_rows, "row")
    column_limit = _check_limit(max_columns, "column")
    cell_limit = _check_limit(max_total_cells, "total-cell")
    file_limit = _check_limit(max_file_bytes, "file-size")
    record_limit = _check_limit(max_record_bytes, "record-size")
    source = Path(path)
    try:
        before = source.stat()
    except OSError as exc:
        raise DatasetReadError(f"Unable to inspect JSON source: {exc}") from exc
    if file_limit is not None and before.st_size > file_limit:
        raise DatasetReadError(
            f"File exceeds the configured upload limit of {file_limit:,} bytes."
        )
    original_signature = (
        int(before.st_dev), int(before.st_ino), int(before.st_size),
        int(before.st_mtime_ns), int(before.st_ctime_ns),
    )

    def restore_types(frame: pd.DataFrame) -> pd.DataFrame:
        if len(frame.columns) > len(columns):
            raise DatasetPageUnsupported(
                "The JSON batch contains more columns than the upload-time profile."
            )
        selected = frame.reindex(columns=columns).copy()
        for column, dtype in (dtype_map or {}).items():
            if column not in selected.columns:
                continue
            try:
                selected[column] = selected[column].astype(dtype)
            except (TypeError, ValueError) as exc:
                raise DatasetPageUnsupported(
                    f"Could not preserve the upload-time dtype for JSON column '{column}'."
                ) from exc
        for column, dtype in (datetime_dtypes or {}).items():
            if column not in selected.columns:
                continue
            try:
                if dtype.startswith("datetime64[ns, ") and dtype.endswith("]"):
                    timezone = dtype[len("datetime64[ns, "):-1]
                    values = pd.to_datetime(selected[column], errors="coerce", utc=True)
                    selected[column] = values.dt.tz_convert(timezone)
                else:
                    selected[column] = pd.to_datetime(selected[column], errors="coerce")
            except (TypeError, ValueError) as exc:
                raise DatasetPageUnsupported(
                    f"Could not preserve the upload-time datetime dtype for JSON column '{column}'."
                ) from exc
        return selected

    if ext == "json":
        reader = _JSONStreamReader(
            source,
            chunk_size=min(65_536, (record_limit or 8_388_608) + 1),
            max_record_chars=record_limit or 8_388_608,
        )
        seen_columns: set[str] = set()
        batch: list[Any] = []
        rows_seen = 0
        try:
            for record in reader.iter_page_records(
                row_limit, column_limit, cell_limit, seen_columns
            ):
                batch.append(record)
                rows_seen += 1
                if len(batch) >= batch_limit:
                    normalized = pd.json_normalize(batch)
                    yield restore_types(normalized)
                    batch.clear()
            if batch:
                normalized = pd.json_normalize(batch)
                yield restore_types(normalized)
                batch.clear()
        except DatasetReadError:
            raise
        except (ValueError, TypeError, UnicodeDecodeError) as exc:
            raise DatasetReadError(f"Could not stream bounded JSON records: {exc}") from exc
        finally:
            reader.close()
        if rows_seen == 0:
            raise DatasetReadError("The file does not contain any data records.")
        if seen_columns and not seen_columns.issubset(set(columns)):
            raise DatasetPageUnsupported(
                "The JSON document contains columns that differ from the upload-time profile."
            )
    else:
        rows_seen = _preflight_jsonl(
            source,
            max_rows=row_limit,
            max_columns=column_limit,
            max_total_cells=cell_limit,
            max_record_bytes=record_limit or 8_388_608,
        )
        if rows_seen == 0:
            raise DatasetReadError("Dataset contains no data rows.")
        reader = None
        actual_rows = 0
        try:
            reader = pd.read_json(
                source,
                lines=True,
                chunksize=batch_limit,
                dtype=dtype_map or True,
                convert_dates=False,
                encoding="utf-8-sig",
            )
            for chunk in reader:
                actual_rows += len(chunk)
                yield restore_types(chunk)
        except DatasetPageUnsupported:
            raise
        except (ValueError, TypeError, UnicodeDecodeError, pd.errors.ParserError) as exc:
            raise DatasetReadError(f"Could not stream bounded JSON Lines records: {exc}") from exc
        finally:
            if reader is not None and hasattr(reader, "close"):
                reader.close()
        if actual_rows != rows_seen:
            raise DatasetReadError(
                "JSON Lines row count changed between preflight and chunked parsing."
            )

    after = source.stat()
    current_signature = (
        int(after.st_dev), int(after.st_ino), int(after.st_size),
        int(after.st_mtime_ns), int(after.st_ctime_ns),
    )
    if current_signature != original_signature:
        raise DatasetReadError(
            "Dataset contents changed while JSON/JSON Lines chunks were being prepared."
        )


def iter_columnar_frames(
    path: str | Path,
    extension: str,
    *,
    max_rows: int | None,
    max_columns: int | None,
    max_total_cells: int | None,
    max_file_bytes: int | None,
    max_expanded_bytes: int,
    columns: list[str],
    chunk_size: int = 2_000,
):
    """Yield bounded Pandas chunks from Parquet or Arrow IPC/Feather V2."""
    ext = str(extension).lower()
    if ext not in {"parquet", "arrow", "feather"}:
        raise DatasetReadError("Bounded columnar chunks support Parquet and Arrow IPC/Feather V2.")
    if not isinstance(columns, list) or any(not isinstance(name, str) for name in columns):
        raise DatasetReadError("Columnar profile columns must be a list of names.")
    batch_size = _check_limit(chunk_size, "chunk-size")
    row_limit = _check_limit(max_rows, "row")
    column_limit = _check_limit(max_columns, "column")
    cell_limit = _check_limit(max_total_cells, "total-cell")
    file_limit = _check_limit(max_file_bytes, "file-size")
    expanded_limit = _check_limit(max_expanded_bytes, "expanded-size")
    scan_batch_size = batch_size
    if row_limit is not None:
        scan_batch_size = min(scan_batch_size, row_limit + 1)
    if cell_limit is not None:
        rows_by_cells = max(1, cell_limit // max(1, len(columns)))
        scan_batch_size = min(scan_batch_size, rows_by_cells + 1)
    source = Path(path)
    try:
        before = source.stat()
    except OSError as exc:
        raise DatasetReadError(f"Unable to inspect columnar source: {exc}") from exc
    if file_limit is not None and before.st_size > file_limit:
        raise DatasetReadError(
            f"File exceeds the configured upload limit of {file_limit:,} bytes."
        )
    signature = (
        int(before.st_dev), int(before.st_ino), int(before.st_size),
        int(before.st_mtime_ns), int(before.st_ctime_ns),
    )

    try:
        import pyarrow as pa
        if ext == "parquet":
            import pyarrow.parquet as pq
            parquet_file = pq.ParquetFile(source)
            metadata = getattr(parquet_file, "metadata", None)
            schema = getattr(parquet_file, "schema_arrow", None)
            if metadata is None or schema is None:
                raise DatasetPageUnsupported(
                    "Parquet metadata is unavailable for bounded Data Explorer sorting."
                )
            total_rows = int(metadata.num_rows)
            schema_columns = int(metadata.num_columns)
            if column_limit is not None and schema_columns > column_limit:
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {column_limit:,} columns."
                )
            if row_limit is not None and total_rows > row_limit:
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {row_limit:,} rows."
                )
            if cell_limit is not None and total_rows * schema_columns > cell_limit:
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {cell_limit:,} cells."
                )
            expanded_bytes = sum(
                int(metadata.row_group(index).total_byte_size)
                for index in range(int(metadata.num_row_groups))
            )
            if expanded_limit is not None and expanded_bytes > expanded_limit:
                raise DatasetReadError(
                    f"Parquet data expands beyond the configured {expanded_limit:,}-byte safety limit."
                )
            expected_names = list(schema.names)
            if expected_names != columns:
                raise DatasetPageUnsupported(
                    "The Parquet schema differs from the upload-time dataset profile."
                )
            batches = parquet_file.iter_batches(batch_size=scan_batch_size)
        else:
            import pyarrow.dataset as ds
            try:
                arrow_dataset = ds.dataset(str(source), format="ipc")
            except (pa.ArrowInvalid, pa.ArrowTypeError, OSError, ValueError) as exc:
                raise DatasetPageUnsupported(
                    "Bounded Arrow sorting requires an Arrow IPC file or Feather V2 container."
                ) from exc
            schema = arrow_dataset.schema
            schema_columns = int(getattr(schema, "num_fields", 0))
            if column_limit is not None and schema_columns > column_limit:
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {column_limit:,} columns."
                )
            if list(schema.names) != columns:
                raise DatasetPageUnsupported(
                    "The Arrow IPC schema differs from the upload-time dataset profile."
                )
            scanner = arrow_dataset.scanner(batch_size=scan_batch_size)
            batches = scanner.to_batches()
    except (DatasetReadError, DatasetPageUnsupported):
        raise
    except ImportError as exc:
        raise DatasetReadError(
            "Columnar bounded sorting requires the optional pyarrow package."
        ) from exc
    except Exception as exc:
        raise DatasetReadError(f"Unable to initialize a bounded columnar scan: {exc}") from exc

    rows_seen = 0
    try:
        for batch in batches:
            next_rows = rows_seen + int(batch.num_rows)
            if row_limit is not None and next_rows > row_limit:
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {row_limit:,} rows."
                )
            if cell_limit is not None and next_rows * schema_columns > cell_limit:
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {cell_limit:,} cells."
                )
            frame = batch.to_pandas()
            if not isinstance(frame, pd.DataFrame):
                raise DatasetReadError("Columnar batch conversion did not return a DataFrame.")
            if list(frame.columns) != columns:
                raise DatasetPageUnsupported(
                    "A columnar batch differs from the upload-time dataset profile."
                )
            rows_seen = next_rows
            yield frame
    except (DatasetReadError, DatasetPageUnsupported):
        raise
    except Exception as exc:
        raise DatasetReadError(f"Unable to read bounded columnar chunks: {exc}") from exc

    if rows_seen == 0:
        raise DatasetReadError("The columnar dataset does not contain any data rows.")
    if ext == "parquet" and rows_seen != total_rows:
        raise DatasetReadError(
            "Parquet row count changed between metadata inspection and batch scanning."
        )
    after = source.stat()
    current_signature = (
        int(after.st_dev), int(after.st_ino), int(after.st_size),
        int(after.st_mtime_ns), int(after.st_ctime_ns),
    )
    if current_signature != signature:
        raise DatasetReadError(
            "Dataset contents changed while columnar batches were being prepared."
        )


def _read_parquet(
    path: Path,
    max_rows: int | None,
    max_columns: int | None = None,
    max_total_cells: int | None = None,
    max_expanded_bytes: int = 268_435_456,
) -> pd.DataFrame:
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise DatasetReadError(
            "Parquet reading with safety limits requires the optional pyarrow package."
        ) from exc

    parquet_file = pq.ParquetFile(path)
    metadata = getattr(parquet_file, "metadata", None)
    if metadata is not None:
        columns = int(metadata.num_columns)
        rows = int(metadata.num_rows)
        if max_columns is not None and columns > max_columns:
            raise DatasetReadError(
                f"Dataset exceeds the configured limit of {max_columns:,} columns."
            )
        rows_to_read = min(rows, max_rows + 1) if max_rows is not None else rows
        if max_total_cells is not None and rows_to_read * columns > max_total_cells:
            raise DatasetReadError(
                f"Dataset exceeds the configured limit of {max_total_cells:,} cells."
            )
        uncompressed_bytes = sum(
            int(metadata.row_group(index).total_byte_size)
            for index in range(metadata.num_row_groups)
        )
        if uncompressed_bytes > max_expanded_bytes:
            raise DatasetReadError(
                f"Parquet data expands beyond the configured {max_expanded_bytes:,}-byte safety limit."
            )
        if max_rows is not None and rows > max_rows:
            raise DatasetReadError(
                f"Dataset exceeds the configured limit of {max_rows:,} rows."
            )

    batch_size = min(65_536, max_rows + 1) if max_rows is not None else 65_536
    batches = parquet_file.iter_batches(batch_size=batch_size)
    return _bounded_arrow_table_to_frame(
        pa, parquet_file.schema_arrow, batches, max_rows,
        max_columns=max_columns, max_total_cells=max_total_cells,
    )



def read_parquet_page(
    path: str | Path,
    *,
    offset: int,
    limit: int,
    max_rows: int | None,
    max_columns: int | None,
    max_total_cells: int | None,
    max_file_bytes: int | None,
    max_expanded_bytes: int,
    transform=None,
) -> tuple[pd.DataFrame, int]:
    """Read a Parquet preview or filtered page from bounded Arrow batches after metadata preflight."""
    if isinstance(offset, bool) or int(offset) < 0:
        raise DatasetReadError("Page offset must be a non-negative integer.")
    page_offset = int(offset)
    page_limit = _check_limit(limit, "page-size")
    row_limit = _check_limit(max_rows, "row")
    column_limit = _check_limit(max_columns, "column")
    cell_limit = _check_limit(max_total_cells, "total-cell")
    file_limit = _check_limit(max_file_bytes, "file-size")
    expanded_limit = _check_limit(max_expanded_bytes, "expanded-size")
    source = Path(path)

    try:
        metadata_stat = source.stat()
    except OSError as exc:
        raise DatasetReadError(f"Unable to inspect Parquet file: {exc}") from exc
    if file_limit is not None and metadata_stat.st_size > file_limit:
        raise DatasetReadError(
            f"File exceeds the configured upload limit of {file_limit:,} bytes."
        )
    original_signature = (
        int(metadata_stat.st_dev),
        int(metadata_stat.st_ino),
        int(metadata_stat.st_size),
        int(metadata_stat.st_mtime_ns),
        int(metadata_stat.st_ctime_ns),
    )

    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise DatasetReadError(
            "Parquet reading with safety limits requires the optional pyarrow package."
        ) from exc

    try:
        parquet_file = pq.ParquetFile(source)
        metadata = getattr(parquet_file, "metadata", None)
        schema = getattr(parquet_file, "schema_arrow", None)
        if metadata is None or schema is None:
            raise DatasetReadError("Parquet metadata is unavailable; bounded pagination is not supported.")

        columns = int(metadata.num_columns)
        total_rows = int(metadata.num_rows)
        if column_limit is not None and columns > column_limit:
            raise DatasetReadError(
                f"Dataset exceeds the configured limit of {column_limit:,} columns."
            )
        if row_limit is not None and total_rows > row_limit:
            raise DatasetReadError(
                f"Dataset exceeds the configured limit of {row_limit:,} rows."
            )
        if cell_limit is not None and total_rows * columns > cell_limit:
            raise DatasetReadError(
                f"Dataset exceeds the configured limit of {cell_limit:,} cells."
            )

        expanded_bytes = sum(
            int(metadata.row_group(index).total_byte_size)
            for index in range(int(metadata.num_row_groups))
        )
        if expanded_limit is not None and expanded_bytes > expanded_limit:
            raise DatasetReadError(
                f"Parquet data expands beyond the configured {expanded_limit:,}-byte safety limit."
            )

        batch_size = 2_000
        page_end = page_offset + page_limit
        if transform is None:
            row_cursor = 0
            selected_batches: list[Any] = []
            for batch in parquet_file.iter_batches(batch_size=batch_size):
                batch_rows = int(batch.num_rows)
                batch_end = row_cursor + batch_rows
                if batch_end > page_offset and row_cursor < page_end:
                    slice_start = max(0, page_offset - row_cursor)
                    slice_end = min(batch_rows, page_end - row_cursor)
                    if slice_end > slice_start:
                        selected_batches.append(
                            batch.slice(slice_start, slice_end - slice_start)
                        )
                row_cursor = batch_end
                if row_cursor >= page_end:
                    break
            table = pa.Table.from_batches(selected_batches, schema=schema)
            frame = table.to_pandas()
            result_rows = total_rows
        else:
            matched_rows = 0
            selected_parts: list[pd.DataFrame] = []
            for batch in parquet_file.iter_batches(batch_size=batch_size):
                chunk = batch.to_pandas()
                filtered = transform(chunk)
                if not isinstance(filtered, pd.DataFrame):
                    raise DatasetReadError("Data Explorer filter did not return a DataFrame.")
                filtered_end = matched_rows + len(filtered)
                if filtered_end > page_offset and matched_rows < page_end:
                    slice_start = max(0, page_offset - matched_rows)
                    slice_end = min(len(filtered), page_end - matched_rows)
                    if slice_end > slice_start:
                        selected_parts.append(
                            filtered.iloc[slice_start:slice_end].copy()
                        )
                matched_rows = filtered_end
            frame = (
                pd.concat(selected_parts, ignore_index=True)
                if selected_parts
                else pd.DataFrame(columns=schema.names)
            )
            result_rows = matched_rows

        current_stat = source.stat()
        current_signature = (
            int(current_stat.st_dev),
            int(current_stat.st_ino),
            int(current_stat.st_size),
            int(current_stat.st_mtime_ns),
            int(current_stat.st_ctime_ns),
        )
        if current_signature != original_signature:
            raise DatasetReadError(
                "Dataset contents changed while the Parquet page was being prepared."
            )
        return frame, result_rows
    except DatasetReadError:
        raise
    except Exception as exc:
        if exc.__class__.__name__ == "AnalysisError":
            raise
        raise DatasetReadError(f"Could not read a bounded Parquet page: {exc}") from exc



def read_ipc_page(
    path: str | Path,
    *,
    offset: int,
    limit: int,
    max_rows: int | None,
    max_columns: int | None,
    max_total_cells: int | None,
    max_file_bytes: int | None,
    transform=None,
) -> tuple[pd.DataFrame, int]:
    """Read an Arrow IPC file/Feather V2 page from bounded scanner batches.

    IPC streams and containers unsupported by the Arrow dataset scanner raise
    DatasetPageUnsupported so the caller can preserve the existing reader
    fallback. Only rows overlapping the requested page are retained and
    converted to Pandas; the complete scan still validates global row/cell
    limits and computes an accurate total row count.
    """
    if isinstance(offset, bool) or int(offset) < 0:
        raise DatasetReadError("Page offset must be a non-negative integer.")
    page_offset = int(offset)
    page_limit = _check_limit(limit, "page-size")
    row_limit = _check_limit(max_rows, "row")
    column_limit = _check_limit(max_columns, "column")
    cell_limit = _check_limit(max_total_cells, "total-cell")
    file_limit = _check_limit(max_file_bytes, "file-size")
    source = Path(path)

    try:
        before = source.stat()
    except OSError as exc:
        raise DatasetReadError(f"Unable to inspect Arrow IPC file: {exc}") from exc
    if file_limit is not None and before.st_size > file_limit:
        raise DatasetReadError(
            f"File exceeds the configured upload limit of {file_limit:,} bytes."
        )
    original_signature = (
        int(before.st_dev),
        int(before.st_ino),
        int(before.st_size),
        int(before.st_mtime_ns),
        int(before.st_ctime_ns),
    )

    try:
        import pyarrow as pa
        import pyarrow.dataset as ds
    except ImportError as exc:
        raise DatasetReadError(
            "Arrow/Feather reading requires the optional pyarrow package."
        ) from exc

    try:
        dataset = ds.dataset(str(source), format="ipc")
    except (pa.ArrowInvalid, pa.ArrowTypeError, OSError, ValueError) as exc:
        raise DatasetPageUnsupported(
            "Bounded Arrow IPC pagination requires an Arrow IPC file or Feather V2 container."
        ) from exc

    schema = dataset.schema
    schema_columns = getattr(schema, "num_fields", None)
    if schema_columns is None:
        raise DatasetPageUnsupported(
            "The Arrow IPC schema does not expose a bounded field count."
        )
    schema_columns = int(schema_columns)
    if column_limit is not None and schema_columns > column_limit:
        raise DatasetReadError(
            f"Dataset exceeds the configured limit of {column_limit:,} columns."
        )

    scan_batch_size = 2_000
    if row_limit is not None:
        scan_batch_size = min(scan_batch_size, row_limit + 1)
    if cell_limit is not None:
        max_rows_by_cells = cell_limit // max(1, schema_columns)
        scan_batch_size = min(scan_batch_size, max(1, max_rows_by_cells + 1))

    try:
        scanner = dataset.scanner(batch_size=scan_batch_size)
        batches = scanner.to_batches()
    except (pa.ArrowInvalid, pa.ArrowTypeError, OSError, ValueError) as exc:
        raise DatasetPageUnsupported(
            "This Arrow IPC container does not support bounded scanner pagination."
        ) from exc

    row_cursor = 0
    page_end = page_offset + page_limit
    selected_batches: list[Any] = []
    selected_parts: list[pd.DataFrame] = []
    matched_rows = 0
    try:
        for batch in batches:
            batch_rows = int(batch.num_rows)
            batch_end = row_cursor + batch_rows
            if row_limit is not None and batch_end > row_limit:
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {row_limit:,} rows."
                )
            if cell_limit is not None and batch_end * schema_columns > cell_limit:
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {cell_limit:,} cells."
                )

            if transform is None:
                if batch_end > page_offset and row_cursor < page_end:
                    slice_start = max(0, page_offset - row_cursor)
                    slice_end = min(batch_rows, page_end - row_cursor)
                    if slice_end > slice_start:
                        selected_batches.append(
                            batch.slice(slice_start, slice_end - slice_start)
                        )
            else:
                chunk = batch.to_pandas()
                filtered = transform(chunk)
                if not isinstance(filtered, pd.DataFrame):
                    raise DatasetReadError("Data Explorer filter did not return a DataFrame.")
                filtered_end = matched_rows + len(filtered)
                if filtered_end > page_offset and matched_rows < page_end:
                    slice_start = max(0, page_offset - matched_rows)
                    slice_end = min(len(filtered), page_end - matched_rows)
                    if slice_end > slice_start:
                        selected_parts.append(
                            filtered.iloc[slice_start:slice_end].copy()
                        )
                matched_rows = filtered_end

            row_cursor = batch_end

        if transform is None:
            table = pa.Table.from_batches(selected_batches, schema=schema)
            frame = table.to_pandas()
            result_rows = row_cursor
        else:
            frame = (
                pd.concat(selected_parts, ignore_index=True)
                if selected_parts
                else pd.DataFrame(columns=schema.names)
            )
            result_rows = matched_rows
        after = source.stat()
        current_signature = (
            int(after.st_dev),
            int(after.st_ino),
            int(after.st_size),
            int(after.st_mtime_ns),
            int(after.st_ctime_ns),
        )
        if current_signature != original_signature:
            raise DatasetReadError(
                "Dataset contents changed while the Arrow IPC page was being prepared."
            )
        return frame, result_rows
    except DatasetReadError:
        raise
    except Exception as exc:
        if exc.__class__.__name__ == "AnalysisError":
            raise
        raise DatasetReadError(f"Could not read a bounded Arrow IPC page: {exc}") from exc

def _read_ipc(
    path: Path,
    max_rows: int | None,
    max_columns: int | None = None,
    max_total_cells: int | None = None,
) -> pd.DataFrame:
    try:
        import pyarrow as pa
        import pyarrow.dataset as ds
        import pyarrow.ipc as ipc
    except ImportError as exc:
        raise DatasetReadError(
            "Arrow/Feather reading requires the optional pyarrow package."
        ) from exc

    batch_size = min(65_536, max_rows + 1) if max_rows is not None else 65_536
    try:
        # The dataset scanner re-chunks IPC record batches before conversion.
        dataset = ds.dataset(str(path), format="ipc")
        schema_columns = getattr(dataset.schema, "num_fields", None)
        if (
            max_columns is not None
            and schema_columns is not None
            and int(schema_columns) > max_columns
        ):
            raise DatasetReadError(
                f"Dataset exceeds the configured limit of {max_columns:,} columns."
            )
        scanner = dataset.scanner(batch_size=batch_size)
        return _bounded_arrow_table_to_frame(
            pa, dataset.schema, scanner.to_batches(), max_rows,
            max_columns=max_columns, max_total_cells=max_total_cells,
        )
    except DatasetReadError:
        raise
    except (pa.ArrowInvalid, pa.ArrowTypeError, OSError, ValueError):
        # IPC streams are not always exposed as datasets. Fall back to the
        # format-specific reader while retaining dimension checks.
        pass

    with path.open("rb") as source:
        try:
            reader = ipc.open_file(source)
            schema_columns = getattr(reader.schema, "num_fields", None)
            if (
                max_columns is not None
                and schema_columns is not None
                and int(schema_columns) > max_columns
            ):
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {max_columns:,} columns."
                )
            batches = (
                reader.get_batch(index)
                for index in range(reader.num_record_batches)
            )
            return _bounded_arrow_table_to_frame(
                pa, reader.schema, batches, max_rows,
                max_columns=max_columns, max_total_cells=max_total_cells,
            )
        except DatasetReadError:
            raise
        except (pa.ArrowInvalid, pa.ArrowTypeError, ValueError):
            source.seek(0)
            try:
                reader = ipc.open_stream(source)
            except (pa.ArrowInvalid, pa.ArrowTypeError, ValueError) as exc:
                raise DatasetReadError(
                    "The Arrow file is not a valid IPC file or stream."
                ) from exc

            schema_columns = getattr(reader.schema, "num_fields", None)
            if (
                max_columns is not None
                and schema_columns is not None
                and int(schema_columns) > max_columns
            ):
                raise DatasetReadError(
                    f"Dataset exceeds the configured limit of {max_columns:,} columns."
                )

            def stream_batches():
                while True:
                    try:
                        yield reader.read_next_batch()
                    except StopIteration:
                        return

            return _bounded_arrow_table_to_frame(
                pa, reader.schema, stream_batches(), max_rows,
                max_columns=max_columns, max_total_cells=max_total_cells,
            )

def _read_feather(
    path: Path,
    max_rows: int | None,
    max_columns: int | None = None,
    max_total_cells: int | None = None,
) -> pd.DataFrame:
    # Feather V2 is Arrow IPC file format and supports bounded batch reads.
    try:
        return _read_ipc(path, max_rows, max_columns, max_total_cells)
    except DatasetReadError as ipc_error:
        if "requires the optional pyarrow package" in str(ipc_error):
            raise
        # Feather V1 has no portable bounded reader across supported PyArrow
        # versions. Fail closed instead of loading the complete table.
        raise DatasetReadError(
            "This Feather file does not support bounded Arrow IPC reads. "
            "Convert it to Feather V2 or Parquet before uploading."
        ) from ipc_error

def _read_arrow(
    path: Path,
    max_rows: int | None,
    max_columns: int | None = None,
    max_total_cells: int | None = None,
) -> pd.DataFrame:
    return _read_ipc(path, max_rows, max_columns, max_total_cells)

def read_dataset(
    path: str | Path,
    extension: str | None = None,
    max_rows: int | None = None,
    delimiter: str | None = None,
    max_columns: int | None = 500,
    max_total_cells: int | None = 5_000_000,
    max_file_bytes: int | None = 262_144_000,
    max_field_chars: int = 1_048_576,
    max_record_bytes: int = 8_388_608,
    max_archive_entries: int = 10_000,
    max_expanded_bytes: int = 268_435_456,
    max_compression_ratio: float = 1_000.0,
) -> pd.DataFrame:
    path = Path(path)
    ext = (extension or path.suffix.lstrip(".")).lower()
    max_rows = _check_limit(max_rows, "row") if max_rows is not None else None
    max_columns = _check_limit(max_columns, "column") if max_columns is not None else None
    max_total_cells = (
        _check_limit(max_total_cells, "total-cell")
        if max_total_cells is not None else None
    )
    max_file_bytes = _check_limit(max_file_bytes, "file-size") if max_file_bytes is not None else None
    max_field_chars = _check_limit(max_field_chars, "field-size") or 1_048_576
    max_record_bytes = _check_limit(max_record_bytes, "record-size") or 8_388_608
    max_archive_entries = _check_limit(max_archive_entries, "archive-entry") or 10_000
    max_expanded_bytes = _check_limit(max_expanded_bytes, "expanded-size") or 268_435_456
    try:
        compression_ratio = float(max_compression_ratio)
    except (TypeError, ValueError) as exc:
        raise DatasetReadError("The configured archive compression ratio must be positive.") from exc
    if compression_ratio <= 0:
        raise DatasetReadError("The configured archive compression ratio must be positive.")

    try:
        file_size = path.stat().st_size
    except OSError as exc:
        raise DatasetReadError(f"Unable to inspect uploaded file: {exc}") from exc
    if max_file_bytes is not None and file_size > max_file_bytes:
        raise DatasetReadError(
            f"File exceeds the configured upload limit of {max_file_bytes:,} bytes."
        )

    try:
        if ext in {"csv", "tsv", "txt"}:
            selected_delimiter = delimiter or ("\t" if ext == "tsv" else None)
            _preflight_csv(
                path,
                selected_delimiter,
                max_rows,
                max_columns,
                max_total_cells,
                max_field_chars,
                max_record_bytes,
            )
            frame = _read_csv(
                path,
                selected_delimiter,
                max_rows + 1 if max_rows is not None else None,
            )
        elif ext in {"jsonl", "ndjson"}:
            _preflight_jsonl(
                path,
                max_rows=max_rows,
                max_columns=max_columns,
                max_total_cells=max_total_cells,
                max_record_bytes=max_record_bytes,
            )
            frame = pd.read_json(
                path,
                lines=True,
                nrows=max_rows + 1 if max_rows is not None else None,
            )
        elif ext == "json":
            if max_rows is not None:
                frame = _read_json_bounded(
                    path,
                    max_rows,
                    max_columns=max_columns,
                    max_total_cells=max_total_cells,
                    max_record_bytes=max_record_bytes,
                )
            else:
                try:
                    frame = pd.read_json(path)
                except ValueError:
                    with path.open("r", encoding="utf-8-sig") as handle:
                        raw = json.load(handle)
                    if isinstance(raw, dict):
                        raw = raw.get("data", raw)
                    frame = pd.json_normalize(raw)
        elif ext in {"xlsx", "xlsm", "xls"}:
            _preflight_excel(
                path,
                ext,
                max_rows=max_rows,
                max_columns=max_columns,
                max_total_cells=max_total_cells,
                max_archive_entries=max_archive_entries,
                max_expanded_bytes=max_expanded_bytes,
                max_compression_ratio=compression_ratio,
            )
            frame = pd.read_excel(
                path,
                nrows=max_rows + 1 if max_rows is not None else None,
            )
        elif ext == "parquet":
            frame = _read_parquet(
                path,
                max_rows,
                max_columns=max_columns,
                max_total_cells=max_total_cells,
                max_expanded_bytes=max_expanded_bytes,
            )
        elif ext == "feather":
            frame = _read_feather(
                path, max_rows, max_columns=max_columns,
                max_total_cells=max_total_cells,
            )
        elif ext == "arrow":
            frame = _read_arrow(
                path, max_rows, max_columns=max_columns,
                max_total_cells=max_total_cells,
            )
        else:
            raise DatasetReadError(f"Unsupported file format: {ext}")
    except ImportError as exc:
        raise DatasetReadError(f"A reader dependency is missing: {exc}") from exc
    except DatasetReadError:
        raise
    except Exception as exc:
        raise DatasetReadError(f"Unable to read {path.name}: {exc}") from exc

    if frame is None or len(frame.columns) == 0:
        raise DatasetReadError("The file does not contain a readable table.")
    if max_columns is not None and len(frame.columns) > max_columns:
        raise DatasetReadError(
            f"Dataset exceeds the configured limit of {max_columns:,} columns."
        )
    if max_total_cells is not None and len(frame) * len(frame.columns) > max_total_cells:
        raise DatasetReadError(
            f"Dataset exceeds the configured limit of {max_total_cells:,} cells."
        )
    if frame.empty:
        raise DatasetReadError("The dataset contains column headers but no data rows.")
    if max_rows is not None and len(frame) > max_rows:
        raise DatasetReadError(f"Dataset exceeds the configured limit of {max_rows:,} rows.")

    frame.columns = _normalized_column_names(frame.columns)
    return frame
