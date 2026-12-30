import json
import pandas as pd
import uuid
import re
import shutil
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
import hashlib
from flask import Blueprint, current_app, g, session, jsonify, request, render_template, redirect, url_for, send_file, abort, Response, flash
from werkzeug.security import check_password_hash
from .repositories import ActiveJobLimitReached, Repository, WorkspaceQuotaExceeded
from .jobs import JobDispatchError
from .database import connect
from .security import _csp_nonce
from .data.readers import (
    read_dataset,
    read_csv_page,
    read_csv_sorted_page,
    read_parquet_page,
    read_ipc_page,
    read_jsonl_page,
    read_json_page,
    iter_json_frames,
    iter_columnar_frames,
    iter_excel_frames,
    read_excel_page,
    iter_csv_sorted_export,
    iter_csv_chunks,
    DatasetReadError,
    DatasetSortUnsupported,
    DatasetPageUnsupported,
)
from .data.profiling import build_profile
from .analysis.validators import default_config, AnalysisValidationError
from .utils import safe_filename, sha256_file

pages=Blueprint("pages",__name__)
api=Blueprint("api",__name__,url_prefix="/api/v1")


@api.before_request
def protect_state_changing_requests():
    """Reject browser-originated cross-site state changes to the local API."""
    if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return None
    origin = request.headers.get("Origin")
    if not origin:
        return None  # Non-browser local clients may not send Origin.
    from urllib.parse import urlsplit
    parsed = urlsplit(origin)
    request_host = urlsplit(request.host_url)
    if parsed.scheme != request_host.scheme or parsed.netloc != request_host.netloc:
        return jsonify({"error": "cross_origin_request", "message": "Cross-origin state-changing requests are not accepted."}), 403
    return None


def repo():
    """Return the request-scoped repository for the authenticated principal."""
    return Repository(
        current_app.config["DATABASE_PATH"],
        owner_id=getattr(g, "dataforge_user_id", None),
    )


def _dataset_csv_dtype_map(dataset):
    """Reuse upload-time Pandas dtypes so chunked pages match full-read values."""
    allowed = {
        "object", "bool", "boolean", "string",
        "int8", "int16", "int32", "int64",
        "uint8", "uint16", "uint32", "uint64",
        "float16", "float32", "float64",
        "Int8", "Int16", "Int32", "Int64",
        "UInt8", "UInt16", "UInt32", "UInt64",
        "Float32", "Float64",
    }
    columns = dataset.get("profile", {}).get("columns", [])
    dtype_map = {
        str(column["name"]): str(column["dtype"])
        for column in columns
        if column.get("name") is not None
        and str(column.get("dtype")) in allowed
    }
    return dtype_map or None


def _read_dataset_parquet_page(dataset, *, offset, limit, transform=None):
    return read_parquet_page(
        Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"],
        offset=offset,
        limit=limit,
        max_rows=current_app.config["MAX_ROWS"],
        max_columns=current_app.config.get("MAX_COLUMNS", 500),
        max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
        max_file_bytes=current_app.config.get("MAX_CONTENT_LENGTH", 250 * 1024 * 1024),
        max_expanded_bytes=current_app.config.get("MAX_EXPANDED_BYTES", 268_435_456),
        transform=transform,
    )



def _dataset_jsonl_dtypes(dataset):
    """Return upload-time JSONL dtypes, keeping date conversion explicit."""
    allowed = {
        "object", "bool", "boolean", "string",
        "int8", "int16", "int32", "int64",
        "uint8", "uint16", "uint32", "uint64",
        "float16", "float32", "float64",
        "Int8", "Int16", "Int32", "Int64",
        "UInt8", "UInt16", "UInt32", "UInt64",
        "Float32", "Float64",
    }
    columns = dataset.get("profile", {}).get("columns", [])
    dtype_map = {
        str(column["name"]): str(column["dtype"])
        for column in columns
        if column.get("name") is not None
        and str(column.get("dtype")) in allowed
    }
    datetime_dtypes = {
        str(column["name"]): str(column["dtype"])
        for column in columns
        if column.get("name") is not None
        and str(column.get("dtype", "")).startswith("datetime64[ns")
    }
    column_names = [
        str(column["name"])
        for column in columns
        if column.get("name") is not None
    ]
    return column_names, (dtype_map or None), datetime_dtypes




def _dataset_excel_dtypes(dataset):
    allowed = {
        "object", "bool", "boolean", "string",
        "int8", "int16", "int32", "int64",
        "uint8", "uint16", "uint32", "uint64",
        "float16", "float32", "float64",
        "Int8", "Int16", "Int32", "Int64",
        "UInt8", "UInt16", "UInt32", "UInt64",
        "Float32", "Float64",
    }
    columns = dataset.get("profile", {}).get("columns", [])
    dtype_map = {
        str(column["name"]): str(column["dtype"])
        for column in columns
        if column.get("name") is not None
        and str(column.get("dtype")) in allowed
    }
    datetime_dtypes = {
        str(column["name"]): str(column["dtype"])
        for column in columns
        if column.get("name") is not None
        and str(column.get("dtype", "")).startswith("datetime64[ns")
    }
    column_names = [
        str(column["name"])
        for column in columns
        if column.get("name") is not None
    ]
    return column_names, (dtype_map or None), datetime_dtypes


def _read_dataset_excel_page(dataset, *, offset, limit, transform=None):
    columns, dtype_map, datetime_dtypes = _dataset_excel_dtypes(dataset)
    return read_excel_page(
        Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"],
        dataset["extension"],
        offset=offset,
        limit=limit,
        max_rows=current_app.config["MAX_ROWS"],
        max_columns=current_app.config.get("MAX_COLUMNS", 500),
        max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
        max_file_bytes=current_app.config.get("MAX_CONTENT_LENGTH", 250 * 1024 * 1024),
        max_archive_entries=current_app.config.get("MAX_ARCHIVE_ENTRIES", 10_000),
        max_expanded_bytes=current_app.config.get("MAX_EXPANDED_BYTES", 268_435_456),
        max_compression_ratio=current_app.config.get("MAX_COMPRESSION_RATIO", 1_000),
        columns=columns,
        dtype_map=dtype_map,
        datetime_dtypes=datetime_dtypes,
        transform=transform,
    )

def _dataset_json_dtypes(dataset):
    """Return upload-time JSON column dtypes, including explicit datetimes."""
    allowed = {
        "object", "bool", "boolean", "string",
        "int8", "int16", "int32", "int64",
        "uint8", "uint16", "uint32", "uint64",
        "float16", "float32", "float64",
        "Int8", "Int16", "Int32", "Int64",
        "UInt8", "UInt16", "UInt32", "UInt64",
        "Float32", "Float64",
    }
    columns = dataset.get("profile", {}).get("columns", [])
    dtype_map = {
        str(column["name"]): str(column["dtype"])
        for column in columns
        if column.get("name") is not None
        and str(column.get("dtype")) in allowed
    }
    datetime_dtypes = {
        str(column["name"]): str(column["dtype"])
        for column in columns
        if column.get("name") is not None
        and str(column.get("dtype", "")).startswith("datetime64[ns")
    }
    column_names = [
        str(column["name"])
        for column in columns
        if column.get("name") is not None
    ]
    return column_names, (dtype_map or None), datetime_dtypes


def _read_dataset_json_page(dataset, *, offset, limit, transform=None):
    columns, dtype_map, datetime_dtypes = _dataset_json_dtypes(dataset)
    return read_json_page(
        Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"],
        offset=offset,
        limit=limit,
        max_rows=current_app.config["MAX_ROWS"],
        max_columns=current_app.config.get("MAX_COLUMNS", 500),
        max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
        max_file_bytes=current_app.config.get("MAX_CONTENT_LENGTH", 250 * 1024 * 1024),
        max_record_bytes=current_app.config.get("MAX_RECORD_BYTES", 8_388_608),
        columns=columns,
        dtype_map=dtype_map,
        datetime_dtypes=datetime_dtypes,
        transform=transform,
    )

def _read_dataset_json_sorted_page(
    dataset,
    *,
    extension,
    sort_by,
    ascending,
    offset,
    limit,
    transform=None,
):
    """Sort JSON/JSONL pages through a bounded temporary CSV and SQLite index.

    The normalized intermediate is disk-backed and capped independently of the
    original JSON upload. The existing CSV sort index provides stable global
    ordering without retaining the complete JSON DataFrame in process memory.
    """
    columns, dtype_map, datetime_dtypes = _dataset_json_dtypes(dataset)
    temp_root = Path(current_app.config.get("TEMP_FOLDER", current_app.instance_path))
    temp_root.mkdir(parents=True, exist_ok=True)
    max_spool_bytes = current_app.config.get(
        "MAX_SORTED_EXPORT_SPOOL_BYTES", 512 * 1024 * 1024
    )
    try:
        max_spool_bytes = int(max_spool_bytes)
    except (TypeError, ValueError) as exc:
        raise DatasetReadError("The sorted JSON intermediate limit must be an integer.") from exc
    if max_spool_bytes < 1:
        raise DatasetReadError("The sorted JSON intermediate limit must be positive.")

    with tempfile.TemporaryDirectory(
        prefix="dataforge-json-sort-",
        dir=str(temp_root),
    ) as workspace:
        intermediate = Path(workspace) / "normalized.csv"
        wrote_header = False
        current_size = 0
        source = Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"]
        with intermediate.open("w", encoding="utf-8", newline="") as output:
            for chunk in iter_json_frames(
                source,
                extension,
                max_rows=current_app.config["MAX_ROWS"],
                max_columns=current_app.config.get("MAX_COLUMNS", 500),
                max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                max_file_bytes=current_app.config.get(
                    "MAX_CONTENT_LENGTH", 250 * 1024 * 1024
                ),
                max_record_bytes=current_app.config.get("MAX_RECORD_BYTES", 8_388_608),
                columns=columns,
                dtype_map=dtype_map,
                datetime_dtypes=datetime_dtypes,
            ):
                if any(
                    isinstance(value, (dict, list, tuple, set))
                    for row in chunk.itertuples(index=False, name=None)
                    for value in row
                ):
                    raise DatasetSortUnsupported(
                        "Nested JSON values cannot be round-tripped through the scalar sort index."
                    )
                current_size = _write_bounded_frame_csv(
                    output,
                    chunk,
                    include_header=not wrote_header,
                    current_size=current_size,
                    max_bytes=max_spool_bytes,
                    label="The normalized JSON sort file",
                )
                wrote_header = True

        if not wrote_header:
            raise DatasetReadError("The JSON dataset does not contain any data records.")

        page_frame, total_rows = read_csv_sorted_page(
            intermediate,
            "csv",
            sort_by=sort_by,
            ascending=ascending,
            offset=offset,
            limit=limit,
            dtype_map=dtype_map,
            reader_options={
                "max_rows": current_app.config["MAX_ROWS"],
                "max_columns": current_app.config.get("MAX_COLUMNS", 500),
                "max_total_cells": current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                "max_file_bytes": max_spool_bytes,
                "max_field_chars": current_app.config.get("MAX_FIELD_CHARS", 1_048_576),
                "max_record_bytes": current_app.config.get("MAX_RECORD_BYTES", 8_388_608),
            },
            transform=transform,
            temp_dir=temp_root,
            max_spool_bytes=max_spool_bytes,
        )

        for column, dtype in datetime_dtypes.items():
            if column not in page_frame.columns:
                continue
            try:
                if dtype.startswith("datetime64[ns, ") and dtype.endswith("]"):
                    timezone = dtype[len("datetime64[ns, "):-1]
                    values = pd.to_datetime(page_frame[column], errors="coerce", utc=True)
                    page_frame[column] = values.dt.tz_convert(timezone)
                else:
                    page_frame[column] = pd.to_datetime(
                        page_frame[column], errors="coerce"
                    )
            except (TypeError, ValueError) as exc:
                raise DatasetPageUnsupported(
                    f"Could not preserve the upload-time datetime dtype for JSON column '{column}'."
                ) from exc
        return page_frame, total_rows


def _iter_dataset_json_sorted_export(
    dataset,
    *,
    extension,
    sort_by,
    ascending,
    columns,
    transform=None,
):
    """Stream a JSON/JSONL sorted CSV through a capped disk-backed intermediate."""
    def generate():
        column_names, dtype_map, datetime_dtypes = _dataset_json_dtypes(dataset)
        temp_root = Path(
            current_app.config.get("TEMP_FOLDER", current_app.instance_path)
        )
        temp_root.mkdir(parents=True, exist_ok=True)
        max_spool_bytes = int(
            current_app.config.get(
                "MAX_SORTED_EXPORT_SPOOL_BYTES", 512 * 1024 * 1024
            )
        )
        if max_spool_bytes < 1:
            raise DatasetReadError(
                "The sorted JSON export spool limit must be positive."
            )
        workspace_context = tempfile.TemporaryDirectory(
            prefix="dataforge-json-export-",
            dir=str(temp_root),
        )
        with workspace_context as workspace:
            intermediate = Path(workspace) / "normalized.csv"
            wrote_header = False
            current_size = 0
            source = Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"]
            with intermediate.open("w", encoding="utf-8", newline="") as output:
                for chunk in iter_json_frames(
                    source,
                    extension,
                    max_rows=current_app.config["MAX_ROWS"],
                    max_columns=current_app.config.get("MAX_COLUMNS", 500),
                    max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                    max_file_bytes=current_app.config.get(
                        "MAX_CONTENT_LENGTH", 250 * 1024 * 1024
                    ),
                    max_record_bytes=current_app.config.get(
                        "MAX_RECORD_BYTES", 8_388_608
                    ),
                    columns=column_names,
                    dtype_map=dtype_map,
                    datetime_dtypes=datetime_dtypes,
                ):
                    if any(
                        isinstance(value, (dict, list, tuple, set))
                        for row in chunk.itertuples(index=False, name=None)
                        for value in row
                    ):
                        raise DatasetSortUnsupported(
                            "Nested JSON values cannot be streamed through the scalar sort index."
                        )
                    current_size = _write_bounded_frame_csv(
                        output,
                        chunk,
                        include_header=not wrote_header,
                        current_size=current_size,
                        max_bytes=max_spool_bytes,
                        label="The normalized JSON export",
                    )
                    wrote_header = True
            if not wrote_header:
                raise DatasetReadError(
                    "The JSON dataset does not contain any data records."
                )

            chunks = iter_csv_sorted_export(
                intermediate,
                "csv",
                sort_by=sort_by,
                ascending=ascending,
                columns=columns,
                dtype_map=dtype_map,
                reader_options={
                    "max_rows": current_app.config["MAX_ROWS"],
                    "max_columns": current_app.config.get("MAX_COLUMNS", 500),
                    "max_total_cells": current_app.config.get(
                        "MAX_TOTAL_CELLS", 5_000_000
                    ),
                    "max_file_bytes": max_spool_bytes,
                    "max_field_chars": current_app.config.get(
                        "MAX_FIELD_CHARS", 1_048_576
                    ),
                    "max_record_bytes": current_app.config.get(
                        "MAX_RECORD_BYTES", 8_388_608
                    ),
                },
                transform=transform,
                temp_dir=temp_root,
                max_spool_bytes=max_spool_bytes,
            )
            yield from chunks

    return generate()


def _read_dataset_columnar_sorted_page(
    dataset,
    *,
    extension,
    sort_by,
    ascending,
    offset,
    limit,
    transform=None,
):
    """Sort a Parquet/IPC page with bounded Arrow batches and a disk sort index."""
    columns, dtype_map, datetime_dtypes = _dataset_json_dtypes(dataset)
    temp_root = Path(current_app.config.get("TEMP_FOLDER", current_app.instance_path))
    temp_root.mkdir(parents=True, exist_ok=True)
    max_spool_bytes = int(current_app.config.get(
        "MAX_SORTED_EXPORT_SPOOL_BYTES", 512 * 1024 * 1024
    ))
    if max_spool_bytes < 1:
        raise DatasetReadError("The columnar sort intermediate limit must be positive.")

    with tempfile.TemporaryDirectory(
        prefix="dataforge-columnar-sort-",
        dir=str(temp_root),
    ) as workspace:
        intermediate = Path(workspace) / "normalized.csv"
        wrote_header = False
        current_size = 0
        source = Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"]
        with intermediate.open("w", encoding="utf-8", newline="") as output:
            for chunk in iter_columnar_frames(
                source,
                extension,
                max_rows=current_app.config["MAX_ROWS"],
                max_columns=current_app.config.get("MAX_COLUMNS", 500),
                max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                max_file_bytes=current_app.config.get(
                    "MAX_CONTENT_LENGTH", 250 * 1024 * 1024
                ),
                max_expanded_bytes=current_app.config.get(
                    "MAX_EXPANDED_BYTES", 268_435_456
                ),
                columns=columns,
            ):
                normalized = chunk.reindex(columns=columns).copy()
                for column, dtype in (dtype_map or {}).items():
                    if column in normalized.columns:
                        try:
                            normalized[column] = normalized[column].astype(dtype)
                        except (TypeError, ValueError) as exc:
                            raise DatasetPageUnsupported(
                                f"Could not preserve the upload-time dtype for column '{column}'."
                            ) from exc
                for column, dtype in datetime_dtypes.items():
                    if column not in normalized.columns:
                        continue
                    try:
                        if dtype.startswith("datetime64[ns, ") and dtype.endswith("]"):
                            timezone = dtype[len("datetime64[ns, "):-1]
                            values = pd.to_datetime(
                                normalized[column], errors="coerce", utc=True
                            )
                            normalized[column] = values.dt.tz_convert(timezone)
                        else:
                            normalized[column] = pd.to_datetime(
                                normalized[column], errors="coerce"
                            )
                    except (TypeError, ValueError) as exc:
                        raise DatasetPageUnsupported(
                            f"Could not preserve the upload-time datetime dtype for column '{column}'."
                        ) from exc
                if any(
                    isinstance(value, (dict, list, tuple, set))
                    for row in normalized.itertuples(index=False, name=None)
                    for value in row
                ):
                    raise DatasetSortUnsupported(
                        "Nested columnar values cannot be round-tripped through the scalar sort index."
                    )
                current_size = _write_bounded_frame_csv(
                    output,
                    normalized,
                    include_header=not wrote_header,
                    current_size=current_size,
                    max_bytes=max_spool_bytes,
                    label="The normalized columnar sort file",
                )
                wrote_header = True
        if not wrote_header:
            raise DatasetReadError("The columnar dataset does not contain any data rows.")

        page_frame, total_rows = read_csv_sorted_page(
            intermediate,
            "csv",
            sort_by=sort_by,
            ascending=ascending,
            offset=offset,
            limit=limit,
            dtype_map=dtype_map,
            reader_options={
                "max_rows": current_app.config["MAX_ROWS"],
                "max_columns": current_app.config.get("MAX_COLUMNS", 500),
                "max_total_cells": current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                "max_file_bytes": max_spool_bytes,
                "max_field_chars": current_app.config.get("MAX_FIELD_CHARS", 1_048_576),
                "max_record_bytes": current_app.config.get("MAX_RECORD_BYTES", 8_388_608),
            },
            transform=transform,
            temp_dir=temp_root,
            max_spool_bytes=max_spool_bytes,
        )
        for column, dtype in datetime_dtypes.items():
            if column not in page_frame.columns:
                continue
            try:
                if dtype.startswith("datetime64[ns, ") and dtype.endswith("]"):
                    timezone = dtype[len("datetime64[ns, "):-1]
                    values = pd.to_datetime(page_frame[column], errors="coerce", utc=True)
                    page_frame[column] = values.dt.tz_convert(timezone)
                else:
                    page_frame[column] = pd.to_datetime(
                        page_frame[column], errors="coerce"
                    )
            except (TypeError, ValueError) as exc:
                raise DatasetPageUnsupported(
                    f"Could not preserve the upload-time datetime dtype for column '{column}'."
                ) from exc
        return page_frame, total_rows


def _iter_dataset_columnar_sorted_export(
    dataset,
    *,
    extension,
    sort_by,
    ascending,
    columns,
    transform=None,
):
    """Stream a sorted columnar CSV through capped intermediate and SQLite spools."""
    def generate():
        column_names, dtype_map, datetime_dtypes = _dataset_json_dtypes(dataset)
        temp_root = Path(
            current_app.config.get("TEMP_FOLDER", current_app.instance_path)
        )
        temp_root.mkdir(parents=True, exist_ok=True)
        max_spool_bytes = int(
            current_app.config.get(
                "MAX_SORTED_EXPORT_SPOOL_BYTES", 512 * 1024 * 1024
            )
        )
        if max_spool_bytes < 1:
            raise DatasetReadError(
                "The columnar export spool limit must be positive."
            )
        with tempfile.TemporaryDirectory(
            prefix="dataforge-columnar-export-",
            dir=str(temp_root),
        ) as workspace:
            intermediate = Path(workspace) / "normalized.csv"
            wrote_header = False
            current_size = 0
            source = Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"]
            with intermediate.open("w", encoding="utf-8", newline="") as output:
                for chunk in iter_columnar_frames(
                    source,
                    extension,
                    max_rows=current_app.config["MAX_ROWS"],
                    max_columns=current_app.config.get("MAX_COLUMNS", 500),
                    max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                    max_file_bytes=current_app.config.get(
                        "MAX_CONTENT_LENGTH", 250 * 1024 * 1024
                    ),
                    max_expanded_bytes=current_app.config.get(
                        "MAX_EXPANDED_BYTES", 268_435_456
                    ),
                    columns=column_names,
                ):
                    normalized = chunk.reindex(columns=column_names).copy()
                    for column, dtype in (dtype_map or {}).items():
                        if column in normalized.columns:
                            try:
                                normalized[column] = normalized[column].astype(dtype)
                            except (TypeError, ValueError) as exc:
                                raise DatasetPageUnsupported(
                                    f"Could not preserve the upload-time dtype for column '{column}'."
                                ) from exc
                    for column, dtype in datetime_dtypes.items():
                        if column not in normalized.columns:
                            continue
                        try:
                            if dtype.startswith("datetime64[ns, ") and dtype.endswith("]"):
                                timezone = dtype[len("datetime64[ns, "):-1]
                                values = pd.to_datetime(
                                    normalized[column], errors="coerce", utc=True
                                )
                                normalized[column] = values.dt.tz_convert(timezone)
                            else:
                                normalized[column] = pd.to_datetime(
                                    normalized[column], errors="coerce"
                                )
                        except (TypeError, ValueError) as exc:
                            raise DatasetPageUnsupported(
                                f"Could not preserve the upload-time datetime dtype for column '{column}'."
                            ) from exc
                    if any(
                        isinstance(value, (dict, list, tuple, set))
                        for row in normalized.itertuples(index=False, name=None)
                        for value in row
                    ):
                        raise DatasetSortUnsupported(
                            "Nested columnar values cannot be streamed through the scalar sort index."
                        )
                    current_size = _write_bounded_frame_csv(
                        output,
                        normalized,
                        include_header=not wrote_header,
                        current_size=current_size,
                        max_bytes=max_spool_bytes,
                        label="The normalized columnar export",
                    )
                    wrote_header = True
            if not wrote_header:
                raise DatasetReadError(
                    "The columnar dataset does not contain any data rows."
                )
            sorted_chunks = iter_csv_sorted_export(
                intermediate,
                "csv",
                sort_by=sort_by,
                ascending=ascending,
                columns=columns,
                dtype_map=dtype_map,
                reader_options={
                    "max_rows": current_app.config["MAX_ROWS"],
                    "max_columns": current_app.config.get("MAX_COLUMNS", 500),
                    "max_total_cells": current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                    "max_file_bytes": max_spool_bytes,
                    "max_field_chars": current_app.config.get(
                        "MAX_FIELD_CHARS", 1_048_576
                    ),
                    "max_record_bytes": current_app.config.get(
                        "MAX_RECORD_BYTES", 8_388_608
                    ),
                },
                transform=transform,
                temp_dir=temp_root,
                max_spool_bytes=max_spool_bytes,
            )
            yield from sorted_chunks

    return generate()


def _write_bounded_frame_csv(
    output,
    frame,
    *,
    include_header,
    current_size,
    max_bytes,
    label,
):
    """Serialize one bounded DataFrame chunk without crossing a disk-spool cap."""
    serialized = frame.to_csv(index=False, header=include_header)
    serialized_size = len(serialized.encode("utf-8"))
    next_size = current_size + serialized_size
    if next_size > max_bytes:
        raise DatasetReadError(
            f"{label} would exceed the configured {max_bytes:,}-byte temporary limit."
        )
    output.write(serialized)
    return next_size


def _bounded_frame_csv_response(dataset, frames, columns, query, requested_filters):
    """Materialize filtered CSV output only on a capped temporary disk spool."""
    from .exports import iter_frame_csv

    temp_root = Path(current_app.config.get("TEMP_FOLDER", current_app.instance_path))
    temp_root.mkdir(parents=True, exist_ok=True)
    max_spool_bytes = int(current_app.config.get(
        "MAX_SORTED_EXPORT_SPOOL_BYTES", 512 * 1024 * 1024
    ))
    if max_spool_bytes < 1:
        raise DatasetReadError("The temporary export spool limit must be positive.")
    temporary = tempfile.TemporaryDirectory(
        prefix="dataforge-bounded-export-",
        dir=str(temp_root),
    )
    spool_path = Path(temporary.name) / "export.csv"
    header_written = False
    spool_size = 0
    try:
        with spool_path.open("wb") as output:
            def write_spool_chunk(chunk):
                nonlocal spool_size
                next_size = spool_size + len(chunk)
                if next_size > max_spool_bytes:
                    raise DatasetReadError(
                        "The streamed export would exceed the configured "
                        f"{max_spool_bytes:,}-byte temporary limit."
                    )
                output.write(chunk)
                spool_size = next_size

            for frame in frames:
                filtered = _filter_explorer_chunk(frame, query, requested_filters)
                if not isinstance(filtered, pd.DataFrame):
                    raise DatasetReadError(
                        "The bounded Data Explorer filter did not return a DataFrame."
                    )
                if filtered.empty:
                    continue
                for chunk in iter_frame_csv(
                    filtered.reindex(columns=columns),
                    include_bom=not header_written,
                    include_header=not header_written,
                ):
                    write_spool_chunk(chunk)
                header_written = True
            if not header_written:
                for chunk in iter_frame_csv(
                    pd.DataFrame(columns=columns),
                    include_bom=True,
                    include_header=True,
                ):
                    write_spool_chunk(chunk)
    except Exception:
        temporary.cleanup()
        raise

    def stream_spooled_csv():
        try:
            with spool_path.open("rb") as source:
                while True:
                    chunk = source.read(65_536)
                    if not chunk:
                        break
                    yield chunk
        finally:
            temporary.cleanup()

    response = Response(
        stream_spooled_csv(),
        mimetype="text/csv",
        headers={
            "Content-Disposition": (
                f"attachment; filename={dataset['id'][:8]}-dataforge-export.csv"
            )
        },
    )
    # Also clean up when a client disconnects before consuming the first byte;
    # an unstarted generator does not execute its own finally block on close.
    response.call_on_close(temporary.cleanup)
    return response


def _read_dataset_excel_sorted_page(
    dataset,
    *,
    extension,
    sort_by,
    ascending,
    offset,
    limit,
    transform=None,
):
    """Sort an XLSX/XLSM page via bounded row batches and the SQLite sort index."""
    columns, dtype_map, datetime_dtypes = _dataset_json_dtypes(dataset)
    temp_root = Path(current_app.config.get("TEMP_FOLDER", current_app.instance_path))
    temp_root.mkdir(parents=True, exist_ok=True)
    max_spool_bytes = int(current_app.config.get(
        "MAX_SORTED_EXPORT_SPOOL_BYTES", 512 * 1024 * 1024
    ))
    if max_spool_bytes < 1:
        raise DatasetReadError("The Excel sort intermediate limit must be positive.")
    with tempfile.TemporaryDirectory(
        prefix="dataforge-excel-sort-",
        dir=str(temp_root),
    ) as workspace:
        intermediate = Path(workspace) / "normalized.csv"
        wrote_header = False
        current_size = 0
        source = Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"]
        with intermediate.open("w", encoding="utf-8", newline="") as output:
            for chunk in iter_excel_frames(
                source,
                extension,
                max_rows=current_app.config["MAX_ROWS"],
                max_columns=current_app.config.get("MAX_COLUMNS", 500),
                max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                max_file_bytes=current_app.config.get("MAX_CONTENT_LENGTH", 250 * 1024 * 1024),
                max_archive_entries=current_app.config.get("MAX_ARCHIVE_ENTRIES", 10_000),
                max_expanded_bytes=current_app.config.get("MAX_EXPANDED_BYTES", 268_435_456),
                max_compression_ratio=current_app.config.get("MAX_COMPRESSION_RATIO", 1_000),
                columns=columns,
                dtype_map=dtype_map,
                datetime_dtypes=datetime_dtypes,
            ):
                if any(
                    isinstance(value, (dict, list, tuple, set))
                    for row in chunk.itertuples(index=False, name=None)
                    for value in row
                ):
                    raise DatasetSortUnsupported(
                        "Nested worksheet values cannot be round-tripped through the scalar sort index."
                    )
                current_size = _write_bounded_frame_csv(
                    output,
                    chunk,
                    include_header=not wrote_header,
                    current_size=current_size,
                    max_bytes=max_spool_bytes,
                    label="The normalized Excel sort file",
                )
                wrote_header = True
        if not wrote_header:
            raise DatasetReadError("The Excel worksheet does not contain any data records.")
        page_frame, total_rows = read_csv_sorted_page(
            intermediate,
            "csv",
            sort_by=sort_by,
            ascending=ascending,
            offset=offset,
            limit=limit,
            dtype_map=dtype_map,
            reader_options={
                "max_rows": current_app.config["MAX_ROWS"],
                "max_columns": current_app.config.get("MAX_COLUMNS", 500),
                "max_total_cells": current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                "max_file_bytes": max_spool_bytes,
                "max_field_chars": current_app.config.get("MAX_FIELD_CHARS", 1_048_576),
                "max_record_bytes": current_app.config.get("MAX_RECORD_BYTES", 8_388_608),
            },
            transform=transform,
            temp_dir=temp_root,
            max_spool_bytes=max_spool_bytes,
        )
        for column, dtype in datetime_dtypes.items():
            if column not in page_frame.columns:
                continue
            try:
                if dtype.startswith("datetime64[ns, ") and dtype.endswith("]"):
                    timezone = dtype[len("datetime64[ns, "):-1]
                    values = pd.to_datetime(page_frame[column], errors="coerce", utc=True)
                    page_frame[column] = values.dt.tz_convert(timezone)
                else:
                    page_frame[column] = pd.to_datetime(
                        page_frame[column], errors="coerce"
                    )
            except (TypeError, ValueError) as exc:
                raise DatasetPageUnsupported(
                    f"Could not preserve the upload-time datetime dtype for Excel column '{column}'."
                ) from exc
        return page_frame, total_rows


def _iter_dataset_excel_sorted_export(
    dataset,
    *,
    extension,
    sort_by,
    ascending,
    columns,
    transform=None,
):
    """Stream a sorted XLSX/XLSM CSV through bounded worksheet and SQLite spools."""
    def generate():
        column_names, dtype_map, datetime_dtypes = _dataset_json_dtypes(dataset)
        temp_root = Path(
            current_app.config.get("TEMP_FOLDER", current_app.instance_path)
        )
        temp_root.mkdir(parents=True, exist_ok=True)
        max_spool_bytes = int(
            current_app.config.get(
                "MAX_SORTED_EXPORT_SPOOL_BYTES", 512 * 1024 * 1024
            )
        )
        if max_spool_bytes < 1:
            raise DatasetReadError("The Excel export spool limit must be positive.")
        with tempfile.TemporaryDirectory(
            prefix="dataforge-excel-export-",
            dir=str(temp_root),
        ) as workspace:
            intermediate = Path(workspace) / "normalized.csv"
            wrote_header = False
            current_size = 0
            source = Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"]
            with intermediate.open("w", encoding="utf-8", newline="") as output:
                for chunk in iter_excel_frames(
                    source,
                    extension,
                    max_rows=current_app.config["MAX_ROWS"],
                    max_columns=current_app.config.get("MAX_COLUMNS", 500),
                    max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                    max_file_bytes=current_app.config.get(
                        "MAX_CONTENT_LENGTH", 250 * 1024 * 1024
                    ),
                    max_archive_entries=current_app.config.get("MAX_ARCHIVE_ENTRIES", 10_000),
                    max_expanded_bytes=current_app.config.get(
                        "MAX_EXPANDED_BYTES", 268_435_456
                    ),
                    max_compression_ratio=current_app.config.get(
                        "MAX_COMPRESSION_RATIO", 1_000
                    ),
                    columns=column_names,
                    dtype_map=dtype_map,
                    datetime_dtypes=datetime_dtypes,
                ):
                    if any(
                        isinstance(value, (dict, list, tuple, set))
                        for row in chunk.itertuples(index=False, name=None)
                        for value in row
                    ):
                        raise DatasetSortUnsupported(
                            "Nested worksheet values cannot be streamed through the scalar sort index."
                        )
                    current_size = _write_bounded_frame_csv(
                        output,
                        chunk,
                        include_header=not wrote_header,
                        current_size=current_size,
                        max_bytes=max_spool_bytes,
                        label="The normalized Excel export",
                    )
                    wrote_header = True
            if not wrote_header:
                raise DatasetReadError(
                    "The Excel worksheet does not contain any data records."
                )
            sorted_chunks = iter_csv_sorted_export(
                intermediate,
                "csv",
                sort_by=sort_by,
                ascending=ascending,
                columns=columns,
                dtype_map=dtype_map,
                reader_options={
                    "max_rows": current_app.config["MAX_ROWS"],
                    "max_columns": current_app.config.get("MAX_COLUMNS", 500),
                    "max_total_cells": current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                    "max_file_bytes": max_spool_bytes,
                    "max_field_chars": current_app.config.get("MAX_FIELD_CHARS", 1_048_576),
                    "max_record_bytes": current_app.config.get("MAX_RECORD_BYTES", 8_388_608),
                },
                transform=transform,
                temp_dir=temp_root,
                max_spool_bytes=max_spool_bytes,
            )
            yield from sorted_chunks

    return generate()


def _excel_sorted_records_response(dataset, extension, query, requested_filters):
    """Handle a bounded sorted page query for XLSX/XLSM."""
    sort_by = request.args.get("sort_by")
    if not sort_by or not _can_stream_explorer_filters(dataset, requested_filters):
        return None
    schema_columns = [
        str(column.get("name"))
        for column in dataset.get("profile", {}).get("columns", [])
        if column.get("name") is not None
    ]
    if sort_by not in schema_columns:
        return jsonify({"error":"invalid_sort","message":"Unknown sort column."}),400
    sort_dir = request.args.get("sort_dir", "asc")
    if sort_dir not in {"asc", "desc"}:
        return jsonify({"error":"invalid_sort","message":"sort_dir must be asc or desc."}),400
    try:
        offset = max(0, int(request.args.get("offset", 0)))
    except (TypeError, ValueError):
        offset = 0
    try:
        limit = min(200, max(1, int(request.args.get("limit", 50))))
    except (TypeError, ValueError):
        limit = 50
    raw_columns = request.args.get("columns")
    if raw_columns:
        try:
            visible_columns = json.loads(raw_columns)
        except json.JSONDecodeError:
            return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
        if (
            not isinstance(visible_columns, list)
            or not visible_columns
            or any(column not in schema_columns for column in visible_columns)
        ):
            return jsonify({"error":"invalid_columns","message":"The selected columns do not match the dataset schema."}),400
    else:
        visible_columns = schema_columns
    try:
        page_frame, total_rows = _read_dataset_excel_sorted_page(
            dataset,
            extension=extension,
            sort_by=sort_by,
            ascending=(sort_dir == "asc"),
            offset=offset,
            limit=limit,
            transform=lambda frame: _filter_explorer_chunk(
                frame, query, requested_filters
            ),
        )
    except (DatasetPageUnsupported, DatasetSortUnsupported):
        return None
    except DatasetReadError as exc:
        return jsonify({"error":"read_failed","message":str(exc)}),422
    except Exception as exc:
        from .analysis.engine import AnalysisError
        if isinstance(exc, (AnalysisError, ValueError, TypeError)):
            return jsonify({"error":"invalid_filter","message":str(exc)}),400
        current_app.logger.exception("Disk-backed Excel Data Explorer sort failed")
        return jsonify({"error":"explorer_failed","message":str(exc)}),422
    page_frame = page_frame.reindex(columns=visible_columns)
    records = [
        {str(key): _safe_cell(value) for key, value in row.items()}
        for row in page_frame.to_dict(orient="records")
    ]
    return jsonify({
        "columns": list(page_frame.columns),
        "rows": records,
        "total_rows": total_rows,
        "offset": offset,
        "limit": limit,
    })


def _columnar_sorted_records_response(dataset, extension, query, requested_filters):
    """Handle a bounded sorted-page query for Parquet or Arrow IPC/Feather."""
    sort_by = request.args.get("sort_by")
    if not sort_by or not _can_stream_explorer_filters(dataset, requested_filters):
        return None
    schema_columns = [
        str(column.get("name"))
        for column in dataset.get("profile", {}).get("columns", [])
        if column.get("name") is not None
    ]
    if sort_by not in schema_columns:
        return jsonify({"error":"invalid_sort","message":"Unknown sort column."}),400
    sort_dir = request.args.get("sort_dir", "asc")
    if sort_dir not in {"asc", "desc"}:
        return jsonify({"error":"invalid_sort","message":"sort_dir must be asc or desc."}),400
    try:
        offset = max(0, int(request.args.get("offset", 0)))
    except (TypeError, ValueError):
        offset = 0
    try:
        limit = min(200, max(1, int(request.args.get("limit", 50))))
    except (TypeError, ValueError):
        limit = 50
    raw_columns = request.args.get("columns")
    if raw_columns:
        try:
            visible_columns = json.loads(raw_columns)
        except json.JSONDecodeError:
            return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
        if (
            not isinstance(visible_columns, list)
            or not visible_columns
            or any(column not in schema_columns for column in visible_columns)
        ):
            return jsonify({"error":"invalid_columns","message":"The selected columns do not match the dataset schema."}),400
    else:
        visible_columns = schema_columns
    try:
        page_frame, total_rows = _read_dataset_columnar_sorted_page(
            dataset,
            extension=extension,
            sort_by=sort_by,
            ascending=(sort_dir == "asc"),
            offset=offset,
            limit=limit,
            transform=lambda frame: _filter_explorer_chunk(
                frame, query, requested_filters
            ),
        )
    except (DatasetPageUnsupported, DatasetSortUnsupported):
        return None
    except DatasetReadError as exc:
        return jsonify({"error":"read_failed","message":str(exc)}),422
    except Exception as exc:
        from .analysis.engine import AnalysisError
        if isinstance(exc, (AnalysisError, ValueError, TypeError)):
            return jsonify({"error":"invalid_filter","message":str(exc)}),400
        current_app.logger.exception("Disk-backed columnar Data Explorer sort failed")
        return jsonify({"error":"explorer_failed","message":str(exc)}),422
    page_frame = page_frame.reindex(columns=visible_columns)
    records = [
        {str(key): _safe_cell(value) for key, value in row.items()}
        for row in page_frame.to_dict(orient="records")
    ]
    return jsonify({
        "columns": list(page_frame.columns),
        "rows": records,
        "total_rows": total_rows,
        "offset": offset,
        "limit": limit,
    })


def _json_sorted_records_response(dataset, extension, query, requested_filters):
    """Handle a JSON/JSONL sorted records request or decline to the full-frame path."""
    sort_by = request.args.get("sort_by")
    if not sort_by or not _can_stream_explorer_filters(dataset, requested_filters):
        return None
    schema_columns = [
        str(column.get("name"))
        for column in dataset.get("profile", {}).get("columns", [])
        if column.get("name") is not None
    ]
    if sort_by not in schema_columns:
        return jsonify({"error":"invalid_sort","message":"Unknown sort column."}),400
    sort_dir = request.args.get("sort_dir", "asc")
    if sort_dir not in {"asc", "desc"}:
        return jsonify({"error":"invalid_sort","message":"sort_dir must be asc or desc."}),400
    try:
        offset = max(0, int(request.args.get("offset", 0)))
    except (TypeError, ValueError):
        offset = 0
    try:
        limit = min(200, max(1, int(request.args.get("limit", 50))))
    except (TypeError, ValueError):
        limit = 50
    raw_columns = request.args.get("columns")
    if raw_columns:
        try:
            visible_columns = json.loads(raw_columns)
        except json.JSONDecodeError:
            return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
        if (
            not isinstance(visible_columns, list)
            or not visible_columns
            or any(column not in schema_columns for column in visible_columns)
        ):
            return jsonify({"error":"invalid_columns","message":"The selected columns do not match the dataset schema."}),400
    else:
        visible_columns = schema_columns
    try:
        page_frame, total_rows = _read_dataset_json_sorted_page(
            dataset,
            extension=extension,
            sort_by=sort_by,
            ascending=(sort_dir == "asc"),
            offset=offset,
            limit=limit,
            transform=lambda frame: _filter_explorer_chunk(
                frame, query, requested_filters
            ),
        )
    except (DatasetPageUnsupported, DatasetSortUnsupported):
        return None
    except DatasetReadError as exc:
        return jsonify({"error":"read_failed","message":str(exc)}),422
    except Exception as exc:
        from .analysis.engine import AnalysisError
        if isinstance(exc, (AnalysisError, ValueError, TypeError)):
            return jsonify({"error":"invalid_filter","message":str(exc)}),400
        current_app.logger.exception("Disk-backed JSON Data Explorer sort failed")
        return jsonify({"error":"explorer_failed","message":str(exc)}),422
    page_frame = page_frame.reindex(columns=visible_columns)
    records = [
        {str(key): _safe_cell(value) for key, value in row.items()}
        for row in page_frame.to_dict(orient="records")
    ]
    return jsonify({
        "columns": list(page_frame.columns),
        "rows": records,
        "total_rows": total_rows,
        "offset": offset,
        "limit": limit,
    })


def _read_dataset_jsonl_page(dataset, *, offset, limit, transform=None):
    columns, dtype_map, datetime_dtypes = _dataset_jsonl_dtypes(dataset)
    return read_jsonl_page(
        Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"],
        offset=offset,
        limit=limit,
        max_rows=current_app.config["MAX_ROWS"],
        max_columns=current_app.config.get("MAX_COLUMNS", 500),
        max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
        max_file_bytes=current_app.config.get("MAX_CONTENT_LENGTH", 250 * 1024 * 1024),
        max_record_bytes=current_app.config.get("MAX_RECORD_BYTES", 8_388_608),
        columns=columns,
        dtype_map=dtype_map,
        datetime_dtypes=datetime_dtypes,
        transform=transform,
    )

def _read_dataset_ipc_page(dataset, *, offset, limit, transform=None):
    return read_ipc_page(
        Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"],
        offset=offset,
        limit=limit,
        max_rows=current_app.config["MAX_ROWS"],
        max_columns=current_app.config.get("MAX_COLUMNS", 500),
        max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
        max_file_bytes=current_app.config.get("MAX_CONTENT_LENGTH", 250 * 1024 * 1024),
        transform=transform,
    )


def _read_dataset_full_frame(dataset):
    return read_dataset(
        Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"],
        dataset["extension"],
        max_rows=current_app.config["MAX_ROWS"],
        max_columns=current_app.config.get("MAX_COLUMNS", 500),
        max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
        max_file_bytes=current_app.config.get("MAX_CONTENT_LENGTH", 250 * 1024 * 1024),
        max_field_chars=current_app.config.get("MAX_FIELD_CHARS", 1_048_576),
        max_record_bytes=current_app.config.get("MAX_RECORD_BYTES", 8_388_608),
        max_archive_entries=current_app.config.get("MAX_ARCHIVE_ENTRIES", 10_000),
        max_expanded_bytes=current_app.config.get("MAX_EXPANDED_BYTES", 268_435_456),
        max_compression_ratio=current_app.config.get("MAX_COMPRESSION_RATIO", 1_000),
    )

def _can_stream_explorer_filters(dataset, filters):
    """Keep global inference semantics for object-typed comparison filters."""
    profiles = {
        str(column.get("name")): str(column.get("dtype"))
        for column in dataset.get("profile", {}).get("columns", [])
        if column.get("name") is not None
    }
    comparison_operators = {"eq", "ne", "gt", "gte", "lt", "lte", "between"}
    simple_operators = {"contains", "in", "is_null", "not_null"}
    numeric_dtypes = {
        "int8", "int16", "int32", "int64",
        "uint8", "uint16", "uint32", "uint64",
        "float16", "float32", "float64",
        "Int8", "Int16", "Int32", "Int64",
        "UInt8", "UInt16", "UInt32", "UInt64",
        "Float32", "Float64", "bool", "boolean",
    }
    for item in filters:
        if not isinstance(item, dict):
            return False
        operator = item.get("operator")
        if operator in simple_operators:
            continue
        if operator in comparison_operators:
            column = item.get("column")
            dtype = profiles.get(str(column))
            if dtype not in numeric_dtypes:
                # The full-frame comparator infers numeric/date semantics using
                # whole-column ratios; a single chunk cannot safely reproduce
                # that threshold for object/string columns.
                return False
            continue
        return False
    return True


def _filter_explorer_chunk(frame, query, filters):
    """Apply the existing Data Explorer query semantics to one bounded chunk."""
    if query:
        mask = frame.astype("string").apply(
            lambda column: column.str.contains(
                query, case=False, na=False, regex=False
            )
        ).any(axis=1)
        frame = frame.loc[mask]
    if filters:
        from .analysis.engine import _apply_filters
        frame = _apply_filters(frame, filters)
    return frame



def _nonce_standalone_report_blocks(document):
    """Bind self-contained report CSS/JS blocks to this response's CSP nonce."""
    nonce = _csp_nonce()

    def add_nonce(match):
        tag = match.group("tag")
        attributes = match.group("attributes") or ""
        if tag.lower() == "script" and re.search(r"\bsrc\s*=", attributes, re.IGNORECASE):
            return match.group(0)
        if re.search(r"\bnonce\s*=", attributes, re.IGNORECASE):
            return match.group(0)
        return f'<{tag} nonce="{nonce}"{attributes}>'

    # Standalone reports are generated by DataForge and contain a single style
    # block plus the bundled chart renderer (or a small fallback script).
    # Nonces keep those blocks functional without enabling unsafe-inline.
    return re.sub(
        r"<(?P<tag>style|script)(?P<attributes>\s[^>]*)?>",
        add_nonce,
        document,
        flags=re.IGNORECASE,
    )


DATASET_PAGE_SIZE = 25


def _render_dataset_listing(*, upload_error=None, status=200):
    """Render one database-paginated dataset page with a bounded profile read."""
    raw_page = request.args.get("page", "1")
    try:
        page = int(raw_page)
    except (TypeError, ValueError):
        abort(400, description="The dataset page must be a positive integer.")
    if page < 1:
        abort(400, description="The dataset page must be a positive integer.")

    listing = repo().list_datasets_page(page=page, per_page=DATASET_PAGE_SIZE)
    total = listing["total"]
    first_item = ((listing["page"] - 1) * DATASET_PAGE_SIZE + 1) if total else 0
    last_item = min(total, listing["page"] * DATASET_PAGE_SIZE)
    return render_template(
        "datasets/list.html",
        datasets=listing["items"],
        dataset_total=total,
        page=listing["page"],
        total_pages=listing["total_pages"],
        has_previous=listing["has_previous"],
        has_next=listing["has_next"],
        dataset_start=first_item,
        dataset_end=last_item,
        upload_error=upload_error,
    ), status


def _workspace_context():
    """Build a bounded, live-data context shared by the landing scene and workspace."""
    dataset_listing = repo().list_datasets_page(page=1, per_page=5)
    return {
        "datasets": dataset_listing["items"],
        "dataset_count": dataset_listing["total"],
        "reports": repo().list_reports(limit=5),
        "report_count": repo().count_reports(),
        "runs": repo().list_runs(limit=5),
    }


def _login_bucket(email):
    material = f"{(request.remote_addr or 'unknown')}\\0{email.strip().lower()}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _login_ip_bucket():
    material = str(request.remote_addr or "unknown").strip()
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _login_locked(bucket_hash, ip_hash=None):
    now = datetime.now(timezone.utc)
    now_text = now.isoformat()
    cutoff = (now - timedelta(minutes=15)).isoformat()
    with connect(current_app.config["DATABASE_PATH"]) as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            """DELETE FROM auth_login_throttles
               WHERE window_started_at < ?
                 AND (locked_until IS NULL OR locked_until <= ?)""",
            (cutoff, now_text),
        )
        connection.execute(
            """DELETE FROM auth_login_ip_throttles
               WHERE window_started_at < ?
                 AND (locked_until IS NULL OR locked_until <= ?)""",
            (cutoff, now_text),
        )
        row = connection.execute(
            "SELECT failures,window_started_at,locked_until "
            "FROM auth_login_throttles WHERE bucket_hash=?",
            (bucket_hash,),
        ).fetchone()
        if row:
            locked_until = (
                datetime.fromisoformat(row["locked_until"])
                if row["locked_until"] else None
            )
            window_start = datetime.fromisoformat(row["window_started_at"])
            if (locked_until and locked_until > now) or (
                now - window_start <= timedelta(minutes=15)
                and int(row["failures"]) >= 8
            ):
                return True

        if ip_hash:
            ip_row = connection.execute(
                "SELECT failures,window_started_at,locked_until "
                "FROM auth_login_ip_throttles WHERE ip_hash=?",
                (ip_hash,),
            ).fetchone()
            if ip_row:
                ip_locked_until = (
                    datetime.fromisoformat(ip_row["locked_until"])
                    if ip_row["locked_until"] else None
                )
                ip_window_start = datetime.fromisoformat(ip_row["window_started_at"])
                if (ip_locked_until and ip_locked_until > now) or (
                    now - ip_window_start <= timedelta(minutes=15)
                    and int(ip_row["failures"]) >= 30
                ):
                    return True
        return False


def _record_login_failure(bucket_hash, ip_hash=None):
    now = datetime.now(timezone.utc)
    now_text = now.isoformat()
    with connect(current_app.config["DATABASE_PATH"]) as connection:
        connection.execute("BEGIN IMMEDIATE")

        def increment(table, key_column, key, threshold):
            row = connection.execute(
                f"SELECT failures,window_started_at FROM {table} WHERE {key_column}=?",
                (key,),
            ).fetchone()
            if not row or now - datetime.fromisoformat(row["window_started_at"]) > timedelta(minutes=15):
                connection.execute(
                    f"""INSERT INTO {table}
                        ({key_column},failures,window_started_at,locked_until)
                        VALUES(?,?,?,NULL)
                        ON CONFLICT({key_column}) DO UPDATE SET
                          failures=excluded.failures,
                          window_started_at=excluded.window_started_at,
                          locked_until=NULL""",
                    (key, 1, now_text),
                )
                return

            failures = int(row["failures"]) + 1
            locked_until = (
                (now + timedelta(minutes=15)).isoformat()
                if failures >= threshold else None
            )
            connection.execute(
                f"UPDATE {table} SET failures=?,locked_until=? WHERE {key_column}=?",
                (failures, locked_until, key),
            )

        increment("auth_login_throttles", "bucket_hash", bucket_hash, 8)
        if ip_hash:
            increment("auth_login_ip_throttles", "ip_hash", ip_hash, 30)


@pages.get("/login")
def login():
    if current_app.config.get("ACCESS_MODE") != "accounts":
        abort(404)
    return render_template("auth/login.html")


@pages.post("/login")
def login_submit():
    if current_app.config.get("ACCESS_MODE") != "accounts":
        abort(404)
    email = str(request.form.get("email", "")).strip().lower()
    password = request.form.get("password", "")
    bucket = _login_bucket(email)
    ip_bucket = _login_ip_bucket()
    if _login_locked(bucket, ip_bucket):
        return render_template(
            "auth/login.html",
            login_error="Too many unsuccessful attempts. Try again in 15 minutes.",
        ), 429

    # End the read transaction before recording a failed attempt. SQLite's
    # rollback journal cannot safely commit a nested writer while this cursor's
    # connection still holds its read transaction.
    with connect(current_app.config["DATABASE_PATH"]) as connection:
        user = connection.execute(
            """SELECT id,email,display_name,password_hash,role,session_version
               FROM users WHERE email=? AND is_active=1 AND auth_provider='password'""",
            (email,),
        ).fetchone()
        valid = bool(
            user
            and isinstance(user["password_hash"], str)
            and check_password_hash(user["password_hash"], password)
        )
        if valid:
            connection.execute(
                "UPDATE users SET last_login_at=? WHERE id=?",
                (datetime.now(timezone.utc).isoformat(), user["id"]),
            )
            connection.execute(
                "DELETE FROM auth_login_throttles WHERE bucket_hash=?",
                (bucket,),
            )
            connection.execute(
                "DELETE FROM auth_login_ip_throttles WHERE ip_hash=?",
                (ip_bucket,),
            )

    if not valid:
        _record_login_failure(bucket, ip_bucket)
        return render_template(
            "auth/login.html",
            login_error="Email or password is incorrect.",
        ), 401

    session.clear()
    session.permanent = True
    session["_dataforge_user_id"] = user["id"]
    session["_dataforge_session_version"] = user["session_version"]
    return redirect(url_for("pages.workspace_page"))


@pages.post("/logout")
def logout():
    if current_app.config.get("ACCESS_MODE") != "accounts":
        abort(404)
    session.clear()
    return redirect(url_for("pages.login"))


@pages.get("/")
def home():
    return render_template("home.html", **_workspace_context())


@pages.get("/workspace")
def workspace_page():
    """Render the standalone application dashboard using the same live workspace data."""
    return render_template("workspace.html", **_workspace_context())


@pages.get("/datasets")
def datasets_page():
    return _render_dataset_listing()


@pages.post("/datasets")
def datasets_upload_fallback():
    """Progressive-enhancement fallback for browsers without the upload script."""
    file = request.files.get("file")
    if not file or not file.filename:
        return _render_dataset_listing(
            upload_error="Choose at least one file before uploading.",
            status=400,
        )

    record, error, status = _persist_uploaded_dataset(file)
    if error:
        return _render_dataset_listing(upload_error=error, status=status)
    return redirect(url_for("pages.dataset_page", dataset_id=record["id"]))

@pages.get("/datasets/<dataset_id>")
def dataset_page(dataset_id):
    dataset=repo().get_dataset(dataset_id)
    if not dataset: abort(404)
    return render_template("datasets/detail.html",dataset=dataset)

@pages.get("/datasets/<dataset_id>/explorer")
def explorer_page(dataset_id):
    dataset=repo().get_dataset(dataset_id)
    if not dataset: abort(404)
    return render_template("explorer/index.html",dataset=dataset)

@pages.get("/datasets/<dataset_id>/analysis")
def analysis_page(dataset_id):
    dataset=repo().get_dataset(dataset_id)
    if not dataset: abort(404)
    return render_template("analysis/configure.html",dataset=dataset)

@pages.get("/reports")
def reports_page(): return render_template("reports/list.html",reports=repo().list_reports())

@pages.get("/reports/<run_id>")
def report_page(run_id):
    if not re.fullmatch(r"[0-9a-f]{32}", run_id): abort(404)
    run=repo().get_run(run_id)
    if not run: abort(404)
    report_path=Path(current_app.config["REPORT_FOLDER"])/run_id/"report.json"
    if not report_path.exists(): abort(404)
    report=json.loads(report_path.read_text(encoding="utf-8"))
    return render_template("reports/detail.html",run=run,report=report)

@pages.get("/history")
def history_page(): return render_template("history/list.html",runs=repo().list_runs())

@pages.get("/settings")
def settings_page(): return render_template("settings/index.html",config=current_app.config)


@api.post("/models/<model_id>/predict")
def prediction_api_not_in_reporting_release(model_id):
    """Return an explicit status for the intentionally excluded ML API surface."""
    if not re.fullmatch(r"[0-9a-f]{32}", model_id):
        abort(404)
    return jsonify({
        "error": "feature_not_available",
        "message": "Predictive model deployment is not included in this reporting-only DataForge release.",
    }), 503


@api.get("/datasets")
def list_datasets():
    """Return a bounded dataset page and explicit pagination metadata."""
    try:
        page = int(request.args.get("page", "1"))
        per_page = int(request.args.get("per_page", "50"))
    except (TypeError, ValueError):
        return jsonify({"error": "invalid_pagination", "message": "page and per_page must be integers."}), 400
    if page < 1 or per_page < 1 or per_page > 100:
        return jsonify({
            "error": "invalid_pagination",
            "message": "page must be positive and per_page must be between 1 and 100.",
        }), 400

    listing = repo().list_datasets_page(page=page, per_page=per_page)
    return jsonify({
        "datasets": listing["items"],
        "pagination": {
            "page": listing["page"],
            "per_page": listing["per_page"],
            "total": listing["total"],
            "total_pages": listing["total_pages"],
            "has_previous": listing["has_previous"],
            "has_next": listing["has_next"],
        },
    })

def _persist_uploaded_dataset(file):
    """Validate, store and profile an uploaded dataset exactly once."""
    if not file or not file.filename:
        return None, "Choose at least one file before uploading.", 400

    filename = safe_filename(file.filename)
    extension = Path(filename).suffix.lower().lstrip(".")
    if extension not in current_app.config["ALLOWED_EXTENSIONS"]:
        return None, f"Unsupported file extension: {extension or '(none)'}", 415

    dataset_id = uuid.uuid4().hex
    stored_name = f"{dataset_id}.{extension}"
    path = Path(current_app.config["UPLOAD_FOLDER"]) / stored_name
    file.save(path)
    stat = path.stat()
    public_quotas = str(current_app.config.get("ACCESS_MODE", "local")).lower() == "public"
    if public_quotas:
        owner_id = getattr(g, "dataforge_user_id", None)
        with connect(current_app.config["DATABASE_PATH"]) as connection:
            usage = connection.execute(
                "SELECT COUNT(*) AS dataset_count, COALESCE(SUM(file_size),0) AS storage_bytes "
                "FROM datasets WHERE owner_id=?",
                (owner_id,),
            ).fetchone()
            global_storage_bytes = connection.execute(
                "SELECT COALESCE(SUM(file_size),0) FROM datasets"
            ).fetchone()[0]
        if int(global_storage_bytes) + stat.st_size > int(
            current_app.config.get("MAX_TOTAL_STORAGE_BYTES", 10 * 1024 * 1024 * 1024)
        ):
            path.unlink(missing_ok=True)
            return None, "DataForge has reached its service-wide upload-storage limit.", 429
        if int(usage["dataset_count"]) >= int(current_app.config.get("MAX_DATASETS_PER_GUEST", 10)):
            path.unlink(missing_ok=True)
            return None, "This anonymous workspace has reached its dataset-count limit.", 429
        if int(usage["storage_bytes"]) + stat.st_size > int(
            current_app.config.get("MAX_STORAGE_BYTES_PER_GUEST", 100 * 1024 * 1024)
        ):
            path.unlink(missing_ok=True)
            return None, "This anonymous workspace has reached its upload-storage limit.", 429

    try:
        frame = read_dataset(
            path,
            extension,
            max_rows=current_app.config["MAX_ROWS"],
            max_columns=current_app.config.get("MAX_COLUMNS", 500),
            max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
            max_file_bytes=current_app.config.get("MAX_CONTENT_LENGTH", 250 * 1024 * 1024),
            max_field_chars=current_app.config.get("MAX_FIELD_CHARS", 1_048_576),
            max_record_bytes=current_app.config.get("MAX_RECORD_BYTES", 8_388_608),
            max_archive_entries=current_app.config.get("MAX_ARCHIVE_ENTRIES", 10_000),
            max_expanded_bytes=current_app.config.get("MAX_EXPANDED_BYTES", 268_435_456),
            max_compression_ratio=current_app.config.get("MAX_COMPRESSION_RATIO", 1_000),
        )
        profile = build_profile(frame)
    except (DatasetReadError, ValueError) as exc:
        path.unlink(missing_ok=True)
        return None, str(exc), 422
    except Exception:
        path.unlink(missing_ok=True)
        current_app.logger.exception("Dataset profiling failed")
        return None, "The file was uploaded but could not be profiled.", 422

    record = {
        "id": dataset_id,
        "filename": filename,
        "stored_name": stored_name,
        "extension": extension,
        "file_size": stat.st_size,
        "sha256": sha256_file(path),
        "row_count": len(frame),
        "column_count": len(frame.columns),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "profile": profile,
    }
    try:
        if public_quotas:
            repo().create_dataset(
                record,
                max_datasets=current_app.config.get("MAX_DATASETS_PER_GUEST", 10),
                max_storage_bytes=current_app.config.get(
                    "MAX_STORAGE_BYTES_PER_GUEST", 100 * 1024 * 1024
                ),
                max_total_storage_bytes=current_app.config.get(
                    "MAX_TOTAL_STORAGE_BYTES", 10 * 1024 * 1024 * 1024
                ),
            )
        else:
            repo().create_dataset(record)
    except WorkspaceQuotaExceeded as exc:
        path.unlink(missing_ok=True)
        return None, str(exc), 429
    except Exception:
        path.unlink(missing_ok=True)
        current_app.logger.exception("Could not persist uploaded dataset metadata")
        return None, "The dataset was uploaded but its metadata could not be saved.", 500
    return record, None, 201


@api.post("/datasets/upload")
def upload_dataset():
    record, error, status = _persist_uploaded_dataset(request.files.get("file"))
    if error:
        error_code = {
            400: "missing_file",
            415: "unsupported_format",
            422: "invalid_dataset",
            429: "workspace_quota_exceeded",
            500: "upload_persistence_failed",
        }.get(status, "upload_failed")
        return jsonify({"error": error_code, "message": error}), status
    return jsonify(
        {
            "dataset": record,
            "next_url": url_for("pages.dataset_page", dataset_id=record["id"]),
        }
    ), 201

@api.get("/datasets/<dataset_id>")
def dataset_detail(dataset_id):
    dataset=repo().get_dataset(dataset_id)
    if not dataset: return jsonify({"error":"dataset_not_found"}),404
    return jsonify({"dataset":dataset})

@api.get("/datasets/<dataset_id>/preview")
def dataset_preview(dataset_id):
    dataset = repo().get_dataset(dataset_id)
    if not dataset:
        return jsonify({"error": "dataset_not_found"}), 404
    try:
        offset = max(0, int(request.args.get("offset", 0)))
    except (TypeError, ValueError):
        offset = 0
    try:
        limit = min(200, max(1, int(request.args.get("limit", 50))))
    except (TypeError, ValueError):
        limit = 50

    path = Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"]
    preview_total_rows = int(dataset["row_count"])
    try:
        if dataset["extension"].lower() in {"csv", "tsv", "txt"}:
            frame, preview_total_rows = read_csv_page(
                path,
                dataset["extension"],
                offset=offset,
                limit=limit,
                max_rows=current_app.config["MAX_ROWS"],
                max_columns=current_app.config.get("MAX_COLUMNS", 500),
                max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                max_file_bytes=current_app.config.get("MAX_CONTENT_LENGTH", 250 * 1024 * 1024),
                max_field_chars=current_app.config.get("MAX_FIELD_CHARS", 1_048_576),
                max_record_bytes=current_app.config.get("MAX_RECORD_BYTES", 8_388_608),
                dtype_map=_dataset_csv_dtype_map(dataset),
            )
        elif dataset["extension"].lower() in {"jsonl", "ndjson"}:
            try:
                frame, preview_total_rows = _read_dataset_jsonl_page(
                    dataset, offset=offset, limit=limit
                )
            except DatasetPageUnsupported:
                full_frame = _read_dataset_full_frame(dataset)
                frame = full_frame.iloc[offset:offset + limit]
                preview_total_rows = len(full_frame)
        elif dataset["extension"].lower() in {"xlsx", "xlsm"}:
            try:
                frame, preview_total_rows = _read_dataset_excel_page(
                    dataset, offset=offset, limit=limit
                )
            except DatasetPageUnsupported:
                full_frame = _read_dataset_full_frame(dataset)
                frame = full_frame.iloc[offset:offset + limit]
                preview_total_rows = len(full_frame)
        elif dataset["extension"].lower() == "json":
            try:
                frame, preview_total_rows = _read_dataset_json_page(
                    dataset, offset=offset, limit=limit
                )
            except DatasetPageUnsupported:
                full_frame = _read_dataset_full_frame(dataset)
                frame = full_frame.iloc[offset:offset + limit]
                preview_total_rows = len(full_frame)
        elif dataset["extension"].lower() == "parquet":
            frame, preview_total_rows = _read_dataset_parquet_page(
                dataset, offset=offset, limit=limit
            )
        elif dataset["extension"].lower() in {"arrow", "feather"}:
            try:
                frame, preview_total_rows = _read_dataset_ipc_page(
                    dataset, offset=offset, limit=limit
                )
            except DatasetPageUnsupported:
                full_frame = _read_dataset_full_frame(dataset)
                frame = full_frame.iloc[offset:offset + limit]
                preview_total_rows = len(full_frame)
        else:
            full_frame = _read_dataset_full_frame(dataset)
            frame = full_frame.iloc[offset:offset + limit]
            preview_total_rows = len(full_frame)
    except DatasetReadError as exc:
        return jsonify({"error": "read_failed", "message": str(exc)}), 422
    except Exception as exc:
        current_app.logger.exception("Dataset preview failed")
        return jsonify({"error": "read_failed", "message": str(exc)}), 422

    records = [
        {str(key): _safe_cell(value) for key, value in row.items()}
        for row in frame.to_dict(orient="records")
    ]
    return jsonify({
        "columns": list(frame.columns),
        "rows": records,
        "total_rows": int(preview_total_rows),
        "offset": offset,
        "limit": limit,
    })

@api.get("/datasets/<dataset_id>/records")
def dataset_records(dataset_id):
    dataset=repo().get_dataset(dataset_id)
    if not dataset: return jsonify({"error":"dataset_not_found"}),404

    if dataset["extension"].lower() in {"xlsx", "xlsm"}:
        query = request.args.get("q", "").strip()[:250]
        try:
            requested_filters = json.loads(request.args.get("filters", "[]"))
        except json.JSONDecodeError:
            return jsonify({"error":"invalid_filters","message":"filters must be a JSON array."}),400
        if not isinstance(requested_filters, list) or len(requested_filters) > 20:
            return jsonify({"error":"invalid_filters","message":"Provide no more than 20 filters."}),400
        sort_by = request.args.get("sort_by")
        if not query and not requested_filters and not sort_by:
            try:
                offset = max(0, int(request.args.get("offset", 0)))
            except (TypeError, ValueError):
                offset = 0
            try:
                limit = min(200, max(1, int(request.args.get("limit", 50))))
            except (TypeError, ValueError):
                limit = 50
            schema_columns = [
                str(column.get("name"))
                for column in dataset.get("profile", {}).get("columns", [])
                if column.get("name") is not None
            ]
            raw_columns = request.args.get("columns")
            if raw_columns:
                try:
                    visible_columns = json.loads(raw_columns)
                except json.JSONDecodeError:
                    return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
                if (
                    not isinstance(visible_columns, list)
                    or not visible_columns
                    or any(column not in schema_columns for column in visible_columns)
                ):
                    return jsonify({"error":"invalid_columns","message":"The selected columns do not match the dataset schema."}),400
            else:
                visible_columns = schema_columns
            try:
                page_frame, total_rows = _read_dataset_excel_page(
                    dataset, offset=offset, limit=limit
                )
            except DatasetPageUnsupported:
                pass
            except DatasetReadError as exc:
                return jsonify({"error":"read_failed","message":str(exc)}),422
            else:
                page_frame = page_frame.reindex(columns=visible_columns)
                records = [
                    {str(key): _safe_cell(value) for key, value in row.items()}
                    for row in page_frame.to_dict(orient="records")
                ]
                return jsonify({
                    "columns": list(page_frame.columns),
                    "rows": records,
                    "total_rows": total_rows,
                    "offset": offset,
                    "limit": limit,
                })

        elif not sort_by and _can_stream_explorer_filters(dataset, requested_filters):
            try:
                offset = max(0, int(request.args.get("offset", 0)))
            except (TypeError, ValueError):
                offset = 0
            try:
                limit = min(200, max(1, int(request.args.get("limit", 50))))
            except (TypeError, ValueError):
                limit = 50
            schema_columns = [
                str(column.get("name"))
                for column in dataset.get("profile", {}).get("columns", [])
                if column.get("name") is not None
            ]
            raw_columns = request.args.get("columns")
            if raw_columns:
                try:
                    visible_columns = json.loads(raw_columns)
                except json.JSONDecodeError:
                    return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
                if (
                    not isinstance(visible_columns, list)
                    or not visible_columns
                    or any(column not in schema_columns for column in visible_columns)
                ):
                    return jsonify({"error":"invalid_columns","message":"The selected columns do not match the dataset schema."}),400
            else:
                visible_columns = schema_columns
            try:
                page_frame, total_rows = _read_dataset_excel_page(
                    dataset,
                    offset=offset,
                    limit=limit,
                    transform=lambda frame: _filter_explorer_chunk(
                        frame, query, requested_filters
                    ),
                )
            except DatasetPageUnsupported:
                pass
            except DatasetReadError as exc:
                return jsonify({"error":"read_failed","message":str(exc)}),422
            except Exception as exc:
                from .analysis.engine import AnalysisError
                if isinstance(exc, (AnalysisError, ValueError, TypeError)):
                    return jsonify({"error":"invalid_filter","message":str(exc)}),400
                current_app.logger.exception("Bounded Excel Data Explorer filter failed")
                return jsonify({"error":"explorer_failed","message":str(exc)}),422
            else:
                page_frame = page_frame.reindex(columns=visible_columns)
                records = [
                    {str(key): _safe_cell(value) for key, value in row.items()}
                    for row in page_frame.to_dict(orient="records")
                ]
                return jsonify({
                    "columns": list(page_frame.columns),
                    "rows": records,
                    "total_rows": total_rows,
                    "offset": offset,
                    "limit": limit,
                })

        elif sort_by:
            sorted_response = _excel_sorted_records_response(
                dataset, dataset["extension"].lower(), query, requested_filters
            )
            if sorted_response is not None:
                return sorted_response

    if dataset["extension"].lower() == "json":
        query = request.args.get("q", "").strip()[:250]
        try:
            requested_filters = json.loads(request.args.get("filters", "[]"))
        except json.JSONDecodeError:
            return jsonify({"error":"invalid_filters","message":"filters must be a JSON array."}),400
        if not isinstance(requested_filters, list) or len(requested_filters) > 20:
            return jsonify({"error":"invalid_filters","message":"Provide no more than 20 filters."}),400
        sort_by = request.args.get("sort_by")
        if not query and not requested_filters and not sort_by:
            try:
                offset = max(0, int(request.args.get("offset", 0)))
            except (TypeError, ValueError):
                offset = 0
            try:
                limit = min(200, max(1, int(request.args.get("limit", 50))))
            except (TypeError, ValueError):
                limit = 50
            schema_columns = [
                str(column.get("name"))
                for column in dataset.get("profile", {}).get("columns", [])
                if column.get("name") is not None
            ]
            raw_columns = request.args.get("columns")
            if raw_columns:
                try:
                    visible_columns = json.loads(raw_columns)
                except json.JSONDecodeError:
                    return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
                if (
                    not isinstance(visible_columns, list)
                    or not visible_columns
                    or any(column not in schema_columns for column in visible_columns)
                ):
                    return jsonify({"error":"invalid_columns","message":"The selected columns do not match the dataset schema."}),400
            else:
                visible_columns = schema_columns
            try:
                page_frame, total_rows = _read_dataset_json_page(
                    dataset, offset=offset, limit=limit
                )
            except DatasetPageUnsupported:
                pass
            except DatasetReadError as exc:
                return jsonify({"error":"read_failed","message":str(exc)}),422
            else:
                page_frame = page_frame.reindex(columns=visible_columns)
                records = [
                    {str(key): _safe_cell(value) for key, value in row.items()}
                    for row in page_frame.to_dict(orient="records")
                ]
                return jsonify({
                    "columns": list(page_frame.columns),
                    "rows": records,
                    "total_rows": total_rows,
                    "offset": offset,
                    "limit": limit,
                })

        elif not sort_by and _can_stream_explorer_filters(dataset, requested_filters):
            try:
                offset = max(0, int(request.args.get("offset", 0)))
            except (TypeError, ValueError):
                offset = 0
            try:
                limit = min(200, max(1, int(request.args.get("limit", 50))))
            except (TypeError, ValueError):
                limit = 50
            schema_columns = [
                str(column.get("name"))
                for column in dataset.get("profile", {}).get("columns", [])
                if column.get("name") is not None
            ]
            raw_columns = request.args.get("columns")
            if raw_columns:
                try:
                    visible_columns = json.loads(raw_columns)
                except json.JSONDecodeError:
                    return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
                if (
                    not isinstance(visible_columns, list)
                    or not visible_columns
                    or any(column not in schema_columns for column in visible_columns)
                ):
                    return jsonify({"error":"invalid_columns","message":"The selected columns do not match the dataset schema."}),400
            else:
                visible_columns = schema_columns
            try:
                page_frame, total_rows = _read_dataset_json_page(
                    dataset,
                    offset=offset,
                    limit=limit,
                    transform=lambda frame: _filter_explorer_chunk(
                        frame, query, requested_filters
                    ),
                )
            except DatasetPageUnsupported:
                pass
            except DatasetReadError as exc:
                return jsonify({"error":"read_failed","message":str(exc)}),422
            except Exception as exc:
                from .analysis.engine import AnalysisError
                if isinstance(exc, (AnalysisError, ValueError, TypeError)):
                    return jsonify({"error":"invalid_filter","message":str(exc)}),400
                current_app.logger.exception("Bounded JSON Data Explorer filter failed")
                return jsonify({"error":"explorer_failed","message":str(exc)}),422
            else:
                page_frame = page_frame.reindex(columns=visible_columns)
                records = [
                    {str(key): _safe_cell(value) for key, value in row.items()}
                    for row in page_frame.to_dict(orient="records")
                ]
                return jsonify({
                    "columns": list(page_frame.columns),
                    "rows": records,
                    "total_rows": total_rows,
                    "offset": offset,
                    "limit": limit,
                })

        elif sort_by:
            sorted_response = _json_sorted_records_response(
                dataset, "json", query, requested_filters
            )
            if sorted_response is not None:
                return sorted_response

    if dataset["extension"].lower() in {"jsonl", "ndjson"}:
        query = request.args.get("q", "").strip()[:250]
        try:
            requested_filters = json.loads(request.args.get("filters", "[]"))
        except json.JSONDecodeError:
            return jsonify({"error":"invalid_filters","message":"filters must be a JSON array."}),400
        if not isinstance(requested_filters, list) or len(requested_filters) > 20:
            return jsonify({"error":"invalid_filters","message":"Provide no more than 20 filters."}),400
        sort_by = request.args.get("sort_by")
        if not query and not requested_filters and not sort_by:
            try:
                offset = max(0, int(request.args.get("offset", 0)))
            except (TypeError, ValueError):
                offset = 0
            try:
                limit = min(200, max(1, int(request.args.get("limit", 50))))
            except (TypeError, ValueError):
                limit = 50
            schema_columns = [
                str(column.get("name"))
                for column in dataset.get("profile", {}).get("columns", [])
                if column.get("name") is not None
            ]
            raw_columns = request.args.get("columns")
            if raw_columns:
                try:
                    visible_columns = json.loads(raw_columns)
                except json.JSONDecodeError:
                    return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
                if (
                    not isinstance(visible_columns, list)
                    or not visible_columns
                    or any(column not in schema_columns for column in visible_columns)
                ):
                    return jsonify({"error":"invalid_columns","message":"The selected columns do not match the dataset schema."}),400
            else:
                visible_columns = schema_columns
            try:
                page_frame, total_rows = _read_dataset_jsonl_page(
                    dataset, offset=offset, limit=limit
                )
            except DatasetPageUnsupported:
                pass
            except DatasetReadError as exc:
                return jsonify({"error":"read_failed","message":str(exc)}),422
            else:
                page_frame = page_frame.reindex(columns=visible_columns)
                records = [
                    {str(key): _safe_cell(value) for key, value in row.items()}
                    for row in page_frame.to_dict(orient="records")
                ]
                return jsonify({
                    "columns": list(page_frame.columns),
                    "rows": records,
                    "total_rows": total_rows,
                    "offset": offset,
                    "limit": limit,
                })

        elif not sort_by and _can_stream_explorer_filters(dataset, requested_filters):
            try:
                offset = max(0, int(request.args.get("offset", 0)))
            except (TypeError, ValueError):
                offset = 0
            try:
                limit = min(200, max(1, int(request.args.get("limit", 50))))
            except (TypeError, ValueError):
                limit = 50
            schema_columns = [
                str(column.get("name"))
                for column in dataset.get("profile", {}).get("columns", [])
                if column.get("name") is not None
            ]
            raw_columns = request.args.get("columns")
            if raw_columns:
                try:
                    visible_columns = json.loads(raw_columns)
                except json.JSONDecodeError:
                    return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
                if (
                    not isinstance(visible_columns, list)
                    or not visible_columns
                    or any(column not in schema_columns for column in visible_columns)
                ):
                    return jsonify({"error":"invalid_columns","message":"The selected columns do not match the dataset schema."}),400
            else:
                visible_columns = schema_columns
            try:
                page_frame, total_rows = _read_dataset_jsonl_page(
                    dataset,
                    offset=offset,
                    limit=limit,
                    transform=lambda frame: _filter_explorer_chunk(
                        frame, query, requested_filters
                    ),
                )
            except DatasetPageUnsupported:
                pass
            except DatasetReadError as exc:
                return jsonify({"error":"read_failed","message":str(exc)}),422
            except Exception as exc:
                from .analysis.engine import AnalysisError
                if isinstance(exc, (AnalysisError, ValueError, TypeError)):
                    return jsonify({"error":"invalid_filter","message":str(exc)}),400
                current_app.logger.exception("Bounded JSONL Data Explorer filter failed")
                return jsonify({"error":"explorer_failed","message":str(exc)}),422
            else:
                page_frame = page_frame.reindex(columns=visible_columns)
                records = [
                    {str(key): _safe_cell(value) for key, value in row.items()}
                    for row in page_frame.to_dict(orient="records")
                ]
                return jsonify({
                    "columns": list(page_frame.columns),
                    "rows": records,
                    "total_rows": total_rows,
                    "offset": offset,
                    "limit": limit,
                })

        elif sort_by:
            sorted_response = _json_sorted_records_response(
                dataset, dataset["extension"].lower(), query, requested_filters
            )
            if sorted_response is not None:
                return sorted_response

    if dataset["extension"].lower() in {"arrow", "feather"}:
        query = request.args.get("q", "").strip()[:250]
        try:
            requested_filters = json.loads(request.args.get("filters", "[]"))
        except json.JSONDecodeError:
            return jsonify({"error":"invalid_filters","message":"filters must be a JSON array."}),400
        if not isinstance(requested_filters, list) or len(requested_filters) > 20:
            return jsonify({"error":"invalid_filters","message":"Provide no more than 20 filters."}),400
        sort_by = request.args.get("sort_by")
        if not query and not requested_filters and not sort_by:
            try:
                offset = max(0, int(request.args.get("offset", 0)))
            except (TypeError, ValueError):
                offset = 0
            try:
                limit = min(200, max(1, int(request.args.get("limit", 50))))
            except (TypeError, ValueError):
                limit = 50
            schema_columns = [
                str(column.get("name"))
                for column in dataset.get("profile", {}).get("columns", [])
                if column.get("name") is not None
            ]
            raw_columns = request.args.get("columns")
            if raw_columns:
                try:
                    visible_columns = json.loads(raw_columns)
                except json.JSONDecodeError:
                    return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
                if (
                    not isinstance(visible_columns, list)
                    or not visible_columns
                    or any(column not in schema_columns for column in visible_columns)
                ):
                    return jsonify({"error":"invalid_columns","message":"The selected columns do not match the dataset schema."}),400
            else:
                visible_columns = schema_columns
            try:
                page_frame, total_rows = _read_dataset_ipc_page(
                    dataset, offset=offset, limit=limit
                )
            except DatasetPageUnsupported:
                pass
            except DatasetReadError as exc:
                return jsonify({"error":"read_failed","message":str(exc)}),422
            else:
                page_frame = page_frame.reindex(columns=visible_columns)
                records = [
                    {str(key): _safe_cell(value) for key, value in row.items()}
                    for row in page_frame.to_dict(orient="records")
                ]
                return jsonify({
                    "columns": list(page_frame.columns),
                    "rows": records,
                    "total_rows": total_rows,
                    "offset": offset,
                    "limit": limit,
                })

        elif not sort_by and _can_stream_explorer_filters(dataset, requested_filters):
            try:
                offset = max(0, int(request.args.get("offset", 0)))
            except (TypeError, ValueError):
                offset = 0
            try:
                limit = min(200, max(1, int(request.args.get("limit", 50))))
            except (TypeError, ValueError):
                limit = 50
            schema_columns = [
                str(column.get("name"))
                for column in dataset.get("profile", {}).get("columns", [])
                if column.get("name") is not None
            ]
            raw_columns = request.args.get("columns")
            if raw_columns:
                try:
                    visible_columns = json.loads(raw_columns)
                except json.JSONDecodeError:
                    return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
                if (
                    not isinstance(visible_columns, list)
                    or not visible_columns
                    or any(column not in schema_columns for column in visible_columns)
                ):
                    return jsonify({"error":"invalid_columns","message":"The selected columns do not match the dataset schema."}),400
            else:
                visible_columns = schema_columns
            try:
                page_frame, total_rows = _read_dataset_ipc_page(
                    dataset,
                    offset=offset,
                    limit=limit,
                    transform=lambda frame: _filter_explorer_chunk(
                        frame, query, requested_filters
                    ),
                )
            except DatasetPageUnsupported:
                pass
            except DatasetReadError as exc:
                return jsonify({"error":"read_failed","message":str(exc)}),422
            except Exception as exc:
                from .analysis.engine import AnalysisError
                if isinstance(exc, (AnalysisError, ValueError, TypeError)):
                    return jsonify({"error":"invalid_filter","message":str(exc)}),400
                current_app.logger.exception("Bounded Arrow Data Explorer filter failed")
                return jsonify({"error":"explorer_failed","message":str(exc)}),422
            else:
                page_frame = page_frame.reindex(columns=visible_columns)
                records = [
                    {str(key): _safe_cell(value) for key, value in row.items()}
                    for row in page_frame.to_dict(orient="records")
                ]
                return jsonify({
                    "columns": list(page_frame.columns),
                    "rows": records,
                    "total_rows": total_rows,
                    "offset": offset,
                    "limit": limit,
                })

        elif sort_by:
            sorted_response = _columnar_sorted_records_response(
                dataset, dataset["extension"].lower(), query, requested_filters
            )
            if sorted_response is not None:
                return sorted_response

    if dataset["extension"].lower() == "parquet":
        query = request.args.get("q", "").strip()[:250]
        try:
            requested_filters = json.loads(request.args.get("filters", "[]"))
        except json.JSONDecodeError:
            return jsonify({"error":"invalid_filters","message":"filters must be a JSON array."}),400
        if not isinstance(requested_filters, list) or len(requested_filters) > 20:
            return jsonify({"error":"invalid_filters","message":"Provide no more than 20 filters."}),400
        sort_by = request.args.get("sort_by")
        if not query and not requested_filters and not sort_by:
            try:
                offset = max(0, int(request.args.get("offset", 0)))
            except (TypeError, ValueError):
                offset = 0
            try:
                limit = min(200, max(1, int(request.args.get("limit", 50))))
            except (TypeError, ValueError):
                limit = 50
            schema_columns = [
                str(column.get("name"))
                for column in dataset.get("profile", {}).get("columns", [])
                if column.get("name") is not None
            ]
            raw_columns = request.args.get("columns")
            if raw_columns:
                try:
                    visible_columns = json.loads(raw_columns)
                except json.JSONDecodeError:
                    return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
                if (
                    not isinstance(visible_columns, list)
                    or not visible_columns
                    or any(column not in schema_columns for column in visible_columns)
                ):
                    return jsonify({"error":"invalid_columns","message":"The selected columns do not match the dataset schema."}),400
            else:
                visible_columns = schema_columns
            try:
                page_frame, total_rows = _read_dataset_parquet_page(
                    dataset, offset=offset, limit=limit
                )
                page_frame = page_frame.reindex(columns=visible_columns)
                records = [
                    {str(key): _safe_cell(value) for key, value in row.items()}
                    for row in page_frame.to_dict(orient="records")
                ]
                return jsonify({
                    "columns": list(page_frame.columns),
                    "rows": records,
                    "total_rows": total_rows,
                    "offset": offset,
                    "limit": limit,
                })
            except DatasetReadError as exc:
                return jsonify({"error":"read_failed","message":str(exc)}),422

        elif not sort_by and _can_stream_explorer_filters(dataset, requested_filters):
            try:
                offset = max(0, int(request.args.get("offset", 0)))
            except (TypeError, ValueError):
                offset = 0
            try:
                limit = min(200, max(1, int(request.args.get("limit", 50))))
            except (TypeError, ValueError):
                limit = 50
            schema_columns = [
                str(column.get("name"))
                for column in dataset.get("profile", {}).get("columns", [])
                if column.get("name") is not None
            ]
            raw_columns = request.args.get("columns")
            if raw_columns:
                try:
                    visible_columns = json.loads(raw_columns)
                except json.JSONDecodeError:
                    return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
                if (
                    not isinstance(visible_columns, list)
                    or not visible_columns
                    or any(column not in schema_columns for column in visible_columns)
                ):
                    return jsonify({"error":"invalid_columns","message":"The selected columns do not match the dataset schema."}),400
            else:
                visible_columns = schema_columns
            try:
                page_frame, total_rows = _read_dataset_parquet_page(
                    dataset,
                    offset=offset,
                    limit=limit,
                    transform=lambda frame: _filter_explorer_chunk(
                        frame, query, requested_filters
                    ),
                )
            except DatasetPageUnsupported:
                pass
            except DatasetReadError as exc:
                return jsonify({"error":"read_failed","message":str(exc)}),422
            except Exception as exc:
                from .analysis.engine import AnalysisError
                if isinstance(exc, (AnalysisError, ValueError, TypeError)):
                    return jsonify({"error":"invalid_filter","message":str(exc)}),400
                current_app.logger.exception("Bounded columnar Data Explorer filter failed")
                return jsonify({"error":"explorer_failed","message":str(exc)}),422
            else:
                page_frame = page_frame.reindex(columns=visible_columns)
                records = [
                    {str(key): _safe_cell(value) for key, value in row.items()}
                    for row in page_frame.to_dict(orient="records")
                ]
                return jsonify({
                    "columns": list(page_frame.columns),
                    "rows": records,
                    "total_rows": total_rows,
                    "offset": offset,
                    "limit": limit,
                })

        elif sort_by:
            sorted_response = _columnar_sorted_records_response(
                dataset, "parquet", query, requested_filters
            )
            if sorted_response is not None:
                return sorted_response

    if dataset["extension"].lower() in {"csv", "tsv", "txt"}:
        query = request.args.get("q", "").strip()[:250]
        raw_filters = request.args.get("filters", "[]")
        try:
            requested_filters = json.loads(raw_filters)
        except json.JSONDecodeError:
            return jsonify({"error":"invalid_filters","message":"filters must be a JSON array."}),400
        if not isinstance(requested_filters, list) or len(requested_filters) > 20:
            return jsonify({"error":"invalid_filters","message":"Provide no more than 20 filters."}),400
        sort_by = request.args.get("sort_by")
        if sort_by and _can_stream_explorer_filters(dataset, requested_filters):
            schema_columns = [
                str(column.get("name"))
                for column in dataset.get("profile", {}).get("columns", [])
                if column.get("name") is not None
            ]
            if sort_by not in schema_columns:
                return jsonify({"error":"invalid_sort","message":"Unknown sort column."}),400
            sort_dir = request.args.get("sort_dir", "asc")
            if sort_dir not in {"asc", "desc"}:
                return jsonify({"error":"invalid_sort","message":"sort_dir must be asc or desc."}),400
            try:
                offset = max(0, int(request.args.get("offset", 0)))
            except (TypeError, ValueError):
                offset = 0
            try:
                limit = min(200, max(1, int(request.args.get("limit", 50))))
            except (TypeError, ValueError):
                limit = 50
            raw_columns = request.args.get("columns")
            if raw_columns:
                try:
                    visible_columns = json.loads(raw_columns)
                except json.JSONDecodeError:
                    return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
                if (
                    not isinstance(visible_columns, list)
                    or not visible_columns
                    or any(column not in schema_columns for column in visible_columns)
                ):
                    return jsonify({"error":"invalid_columns","message":"The selected columns do not match the dataset schema."}),400
            else:
                visible_columns = schema_columns

            try:
                page_frame, total_rows = read_csv_sorted_page(
                    Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"],
                    dataset["extension"],
                    sort_by=sort_by,
                    ascending=(sort_dir == "asc"),
                    offset=offset,
                    limit=limit,
                    dtype_map=_dataset_csv_dtype_map(dataset),
                    reader_options={
                        "max_rows": current_app.config["MAX_ROWS"],
                        "max_columns": current_app.config.get("MAX_COLUMNS", 500),
                        "max_total_cells": current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                        "max_file_bytes": current_app.config.get("MAX_CONTENT_LENGTH", 250 * 1024 * 1024),
                        "max_field_chars": current_app.config.get("MAX_FIELD_CHARS", 1_048_576),
                        "max_record_bytes": current_app.config.get("MAX_RECORD_BYTES", 8_388_608),
                    },
                    transform=lambda frame: _filter_explorer_chunk(
                        frame, query, requested_filters
                    ),
                    temp_dir=current_app.config.get("TEMP_FOLDER"),
                    max_spool_bytes=current_app.config.get(
                        "MAX_SORTED_EXPORT_SPOOL_BYTES", 512 * 1024 * 1024
                    ),
                )
                page_frame = page_frame.reindex(columns=visible_columns)
                records = [
                    {str(key): _safe_cell(value) for key, value in row.items()}
                    for row in page_frame.to_dict(orient="records")
                ]
                return jsonify({
                    "columns": list(page_frame.columns),
                    "rows": records,
                    "total_rows": total_rows,
                    "offset": offset,
                    "limit": limit,
                })
            except DatasetSortUnsupported:
                # Preserve the previous full-frame implementation for string,
                # object and other sort types whose global ordering cannot be
                # guaranteed by independently parsed chunks.
                pass
            except DatasetReadError as exc:
                return jsonify({"error":"read_failed","message":str(exc)}),422
            except Exception as exc:
                from .analysis.engine import AnalysisError
                if isinstance(exc, (AnalysisError, ValueError, TypeError)):
                    return jsonify({"error":"invalid_filter","message":str(exc)}),400
                current_app.logger.exception("Disk-backed Data Explorer sort failed")
                return jsonify({"error":"explorer_failed","message":str(exc)}),422

        if not sort_by and _can_stream_explorer_filters(dataset, requested_filters):
            try:
                offset = max(0, int(request.args.get("offset", 0)))
            except (TypeError, ValueError):
                offset = 0
            try:
                limit = min(200, max(1, int(request.args.get("limit", 50))))
            except (TypeError, ValueError):
                limit = 50

            schema_columns = [
                str(column.get("name"))
                for column in dataset.get("profile", {}).get("columns", [])
                if column.get("name") is not None
            ]
            raw_columns = request.args.get("columns")
            if raw_columns:
                try:
                    requested_columns = json.loads(raw_columns)
                except json.JSONDecodeError:
                    return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
                if (
                    not isinstance(requested_columns, list)
                    or not requested_columns
                    or any(column not in schema_columns for column in requested_columns)
                ):
                    return jsonify({"error":"invalid_columns","message":"The selected columns do not match the dataset schema."}),400
                visible_columns = requested_columns
            else:
                visible_columns = schema_columns

            if not query and not requested_filters:
                try:
                    page_frame, total_rows = read_csv_page(
                        Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"],
                        dataset["extension"],
                        offset=offset,
                        limit=limit,
                        max_rows=current_app.config["MAX_ROWS"],
                        max_columns=current_app.config.get("MAX_COLUMNS", 500),
                        max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                        max_file_bytes=current_app.config.get("MAX_CONTENT_LENGTH", 250 * 1024 * 1024),
                        max_field_chars=current_app.config.get("MAX_FIELD_CHARS", 1_048_576),
                        max_record_bytes=current_app.config.get("MAX_RECORD_BYTES", 8_388_608),
                        dtype_map=_dataset_csv_dtype_map(dataset),
                    )
                    page_frame = page_frame[visible_columns]
                    records = [
                        {str(key): _safe_cell(value) for key, value in row.items()}
                        for row in page_frame.to_dict(orient="records")
                    ]
                    return jsonify({
                        "columns": list(page_frame.columns),
                        "rows": records,
                        "total_rows": total_rows,
                        "offset": offset,
                        "limit": limit,
                    })
                except DatasetReadError as exc:
                    return jsonify({"error":"read_failed","message":str(exc)}),422

            try:
                chunks = iter_csv_chunks(
                    Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"],
                    dataset["extension"],
                    max_rows=current_app.config["MAX_ROWS"],
                    max_columns=current_app.config.get("MAX_COLUMNS", 500),
                    max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                    max_file_bytes=current_app.config.get("MAX_CONTENT_LENGTH", 250 * 1024 * 1024),
                    max_field_chars=current_app.config.get("MAX_FIELD_CHARS", 1_048_576),
                    max_record_bytes=current_app.config.get("MAX_RECORD_BYTES", 8_388_608),
                    dtype_map=_dataset_csv_dtype_map(dataset),
                )
                page_parts = []
                filtered_rows = 0
                page_end = offset + limit
                for chunk in chunks:
                    filtered = _filter_explorer_chunk(
                        chunk, query, requested_filters
                    )
                    chunk_start = filtered_rows
                    filtered_rows += len(filtered)
                    if filtered_rows <= offset or chunk_start >= page_end:
                        continue
                    start_in_chunk = max(0, offset - chunk_start)
                    end_in_chunk = min(len(filtered), page_end - chunk_start)
                    if end_in_chunk > start_in_chunk:
                        page_parts.append(
                            filtered.iloc[start_in_chunk:end_in_chunk][visible_columns]
                        )
                if page_parts:
                    page_frame = pd.concat(page_parts, ignore_index=True)
                else:
                    page_frame = pd.DataFrame(columns=visible_columns)
                records = [
                    {str(key): _safe_cell(value) for key, value in row.items()}
                    for row in page_frame.to_dict(orient="records")
                ]
                return jsonify({
                    "columns": list(page_frame.columns),
                    "rows": records,
                    "total_rows": filtered_rows,
                    "offset": offset,
                    "limit": limit,
                })
            except Exception as exc:
                from .analysis.engine import AnalysisError
                if isinstance(exc, DatasetReadError):
                    return jsonify({"error":"read_failed","message":str(exc)}),422
                if isinstance(exc, (AnalysisError, ValueError, TypeError)):
                    return jsonify({"error":"invalid_filter","message":str(exc)}),400
                current_app.logger.exception("Chunked Data Explorer page failed")
                return jsonify({"error":"explorer_failed","message":str(exc)}),422

    try:
        frame=read_dataset(Path(current_app.config["UPLOAD_FOLDER"])/dataset["stored_name"],dataset["extension"],max_rows=current_app.config["MAX_ROWS"],max_columns=current_app.config.get("MAX_COLUMNS",500),max_total_cells=current_app.config.get("MAX_TOTAL_CELLS",5_000_000),max_file_bytes=current_app.config.get("MAX_CONTENT_LENGTH",250*1024*1024),max_field_chars=current_app.config.get("MAX_FIELD_CHARS",1_048_576),max_record_bytes=current_app.config.get("MAX_RECORD_BYTES",8_388_608),max_archive_entries=current_app.config.get("MAX_ARCHIVE_ENTRIES",10_000),max_expanded_bytes=current_app.config.get("MAX_EXPANDED_BYTES",268_435_456),max_compression_ratio=current_app.config.get("MAX_COMPRESSION_RATIO",1_000))
        query=request.args.get("q","").strip()[:250]
        if query:
            mask=frame.astype("string").apply(lambda col: col.str.contains(query,case=False,na=False,regex=False)).any(axis=1)
            frame=frame.loc[mask]
        raw_filters=request.args.get("filters", "[]")
        try: filters=json.loads(raw_filters)
        except json.JSONDecodeError: return jsonify({"error":"invalid_filters","message":"filters must be a JSON array."}),400
        if not isinstance(filters,list) or len(filters)>20: return jsonify({"error":"invalid_filters","message":"Provide no more than 20 filters."}),400
        if filters:
            from .analysis.engine import _apply_filters, AnalysisError
            try: frame=_apply_filters(frame,filters)
            except (AnalysisError,ValueError,TypeError) as exc: return jsonify({"error":"invalid_filter","message":str(exc)}),400
        sort_by=request.args.get("sort_by")
        sort_dir=request.args.get("sort_dir","asc")
        if sort_by:
            if sort_by not in frame.columns: return jsonify({"error":"invalid_sort","message":"Unknown sort column."}),400
            if sort_dir not in {"asc","desc"}: return jsonify({"error":"invalid_sort","message":"sort_dir must be asc or desc."}),400
            frame=frame.sort_values(sort_by,ascending=(sort_dir=="asc"),na_position="last",kind="mergesort")
        raw_columns=request.args.get("columns")
        if raw_columns:
            try: requested_columns=json.loads(raw_columns)
            except json.JSONDecodeError: return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
            if not isinstance(requested_columns,list) or any(c not in frame.columns for c in requested_columns):
                return jsonify({"error":"invalid_columns","message":"The selected columns do not match the dataset schema."}),400
            if not requested_columns: return jsonify({"error":"invalid_columns","message":"Select at least one visible column."}),400
            frame=frame[requested_columns]
        total_rows=len(frame)
        try: offset=max(0,int(request.args.get("offset",0)))
        except ValueError: offset=0
        try: limit=min(200,max(1,int(request.args.get("limit",50))))
        except ValueError: limit=50
        records=[{str(k):_safe_cell(v) for k,v in row.items()} for row in frame.iloc[offset:offset+limit].to_dict(orient="records")]
        return jsonify({"columns":list(frame.columns),"rows":records,"total_rows":total_rows,"offset":offset,"limit":limit})
    except Exception as exc:
        current_app.logger.exception("Data Explorer query failed")
        return jsonify({"error":"explorer_failed","message":str(exc)}),422

@api.get("/datasets/<dataset_id>/export")
def export_dataset_view(dataset_id):
    dataset=repo().get_dataset(dataset_id)
    if not dataset: return jsonify({"error":"dataset_not_found"}),404

    if dataset["extension"].lower() in {"json", "jsonl", "ndjson"}:
        query = request.args.get("q", "").strip()[:250]
        try:
            requested_filters = json.loads(request.args.get("filters", "[]"))
        except json.JSONDecodeError:
            return jsonify({"error":"invalid_filters","message":"filters must be a JSON array."}),400
        if not isinstance(requested_filters, list) or len(requested_filters) > 20:
            return jsonify({"error":"invalid_filters","message":"Provide no more than 20 filters."}),400
        sort_by = request.args.get("sort_by")
        if sort_by and _can_stream_explorer_filters(dataset, requested_filters):
            schema_columns = [
                str(column.get("name"))
                for column in dataset.get("profile", {}).get("columns", [])
                if column.get("name") is not None
            ]
            if sort_by not in schema_columns:
                return jsonify({"error":"invalid_sort","message":"Unknown sort column."}),400
            sort_dir = request.args.get("sort_dir", "asc")
            if sort_dir not in {"asc", "desc"}:
                return jsonify({"error":"invalid_sort","message":"sort_dir must be asc or desc."}),400
            raw_columns = request.args.get("columns")
            if raw_columns:
                try:
                    visible_columns = json.loads(raw_columns)
                except json.JSONDecodeError:
                    return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
                if (
                    not isinstance(visible_columns, list)
                    or not visible_columns
                    or any(column not in schema_columns for column in visible_columns)
                ):
                    return jsonify({"error":"invalid_columns","message":"Select one or more valid dataset columns."}),400
            else:
                visible_columns = schema_columns
            try:
                sorted_chunks = _iter_dataset_json_sorted_export(
                    dataset,
                    extension=dataset["extension"].lower(),
                    sort_by=sort_by,
                    ascending=(sort_dir == "asc"),
                    columns=visible_columns,
                    transform=lambda frame: _filter_explorer_chunk(
                        frame, query, requested_filters
                    ),
                )
                first_chunk = next(sorted_chunks)
            except (DatasetSortUnsupported, DatasetPageUnsupported):
                pass
            except DatasetReadError as exc:
                return jsonify({"error":"export_failed","message":str(exc)}),422
            except Exception as exc:
                from .analysis.engine import AnalysisError
                if isinstance(exc, (AnalysisError, ValueError, TypeError)):
                    return jsonify({"error":"invalid_filter","message":str(exc)}),400
                current_app.logger.exception("Could not initialize disk-backed JSON sorted export")
                return jsonify({"error":"export_failed","message":str(exc)}),422
            else:
                def stream_json_sorted_export():
                    yield first_chunk
                    yield from sorted_chunks

                return Response(
                    stream_json_sorted_export(),
                    mimetype="text/csv",
                    headers={
                        "Content-Disposition": (
                            f"attachment; filename={dataset['id'][:8]}-dataforge-export.csv"
                        )
                    },
                )

        elif not sort_by and _can_stream_explorer_filters(dataset, requested_filters):
            schema_columns, dtype_map, datetime_dtypes = _dataset_json_dtypes(dataset)
            raw_columns = request.args.get("columns")
            if raw_columns:
                try:
                    visible_columns = json.loads(raw_columns)
                except json.JSONDecodeError:
                    return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
                if (
                    not isinstance(visible_columns, list)
                    or not visible_columns
                    or any(column not in schema_columns for column in visible_columns)
                ):
                    return jsonify({"error":"invalid_columns","message":"Select one or more valid dataset columns."}),400
            else:
                visible_columns = schema_columns
            try:
                frames = iter_json_frames(
                    Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"],
                    dataset["extension"].lower(),
                    max_rows=current_app.config["MAX_ROWS"],
                    max_columns=current_app.config.get("MAX_COLUMNS", 500),
                    max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                    max_file_bytes=current_app.config.get("MAX_CONTENT_LENGTH", 250 * 1024 * 1024),
                    max_record_bytes=current_app.config.get("MAX_RECORD_BYTES", 8_388_608),
                    columns=schema_columns,
                    dtype_map=dtype_map,
                    datetime_dtypes=datetime_dtypes,
                )
                return _bounded_frame_csv_response(
                    dataset, frames, visible_columns, query, requested_filters
                )
            except DatasetPageUnsupported:
                pass
            except DatasetReadError as exc:
                return jsonify({"error":"export_failed","message":str(exc)}),422
            except Exception as exc:
                from .analysis.engine import AnalysisError
                if isinstance(exc, (AnalysisError, ValueError, TypeError)):
                    return jsonify({"error":"invalid_filter","message":str(exc)}),400
                current_app.logger.exception("Could not initialize bounded JSON export")
                return jsonify({"error":"export_failed","message":str(exc)}),422

    if dataset["extension"].lower() in {"parquet", "arrow", "feather"}:
        query = request.args.get("q", "").strip()[:250]
        try:
            requested_filters = json.loads(request.args.get("filters", "[]"))
        except json.JSONDecodeError:
            return jsonify({"error":"invalid_filters","message":"filters must be a JSON array."}),400
        if not isinstance(requested_filters, list) or len(requested_filters) > 20:
            return jsonify({"error":"invalid_filters","message":"Provide no more than 20 filters."}),400
        sort_by = request.args.get("sort_by")
        if sort_by and _can_stream_explorer_filters(dataset, requested_filters):
            schema_columns = [
                str(column.get("name"))
                for column in dataset.get("profile", {}).get("columns", [])
                if column.get("name") is not None
            ]
            if sort_by not in schema_columns:
                return jsonify({"error":"invalid_sort","message":"Unknown sort column."}),400
            sort_dir = request.args.get("sort_dir", "asc")
            if sort_dir not in {"asc", "desc"}:
                return jsonify({"error":"invalid_sort","message":"sort_dir must be asc or desc."}),400
            raw_columns = request.args.get("columns")
            if raw_columns:
                try:
                    visible_columns = json.loads(raw_columns)
                except json.JSONDecodeError:
                    return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
                if (
                    not isinstance(visible_columns, list)
                    or not visible_columns
                    or any(column not in schema_columns for column in visible_columns)
                ):
                    return jsonify({"error":"invalid_columns","message":"Select one or more valid dataset columns."}),400
            else:
                visible_columns = schema_columns
            try:
                sorted_chunks = _iter_dataset_columnar_sorted_export(
                    dataset,
                    extension=dataset["extension"].lower(),
                    sort_by=sort_by,
                    ascending=(sort_dir == "asc"),
                    columns=visible_columns,
                    transform=lambda frame: _filter_explorer_chunk(
                        frame, query, requested_filters
                    ),
                )
                first_chunk = next(sorted_chunks)
            except (DatasetSortUnsupported, DatasetPageUnsupported):
                pass
            except DatasetReadError as exc:
                return jsonify({"error":"export_failed","message":str(exc)}),422
            except Exception as exc:
                from .analysis.engine import AnalysisError
                if isinstance(exc, (AnalysisError, ValueError, TypeError)):
                    return jsonify({"error":"invalid_filter","message":str(exc)}),400
                current_app.logger.exception("Could not initialize disk-backed columnar sorted export")
                return jsonify({"error":"export_failed","message":str(exc)}),422
            else:
                def stream_columnar_sorted_export():
                    yield first_chunk
                    yield from sorted_chunks

                return Response(
                    stream_columnar_sorted_export(),
                    mimetype="text/csv",
                    headers={
                        "Content-Disposition": (
                            f"attachment; filename={dataset['id'][:8]}-dataforge-export.csv"
                        )
                    },
                )

        elif not sort_by and _can_stream_explorer_filters(dataset, requested_filters):
            schema_columns, dtype_map, datetime_dtypes = _dataset_json_dtypes(dataset)
            raw_columns = request.args.get("columns")
            if raw_columns:
                try:
                    visible_columns = json.loads(raw_columns)
                except json.JSONDecodeError:
                    return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
                if (
                    not isinstance(visible_columns, list)
                    or not visible_columns
                    or any(column not in schema_columns for column in visible_columns)
                ):
                    return jsonify({"error":"invalid_columns","message":"Select one or more valid dataset columns."}),400
            else:
                visible_columns = schema_columns
            try:
                frames = iter_columnar_frames(
                    Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"],
                    dataset["extension"].lower(),
                    max_rows=current_app.config["MAX_ROWS"],
                    max_columns=current_app.config.get("MAX_COLUMNS", 500),
                    max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                    max_file_bytes=current_app.config.get("MAX_CONTENT_LENGTH", 250 * 1024 * 1024),
                    max_expanded_bytes=current_app.config.get("MAX_EXPANDED_BYTES", 268_435_456),
                    columns=schema_columns,
                )
                return _bounded_frame_csv_response(
                    dataset, frames, visible_columns, query, requested_filters
                )
            except DatasetPageUnsupported:
                pass
            except DatasetReadError as exc:
                return jsonify({"error":"export_failed","message":str(exc)}),422
            except Exception as exc:
                from .analysis.engine import AnalysisError
                if isinstance(exc, (AnalysisError, ValueError, TypeError)):
                    return jsonify({"error":"invalid_filter","message":str(exc)}),400
                current_app.logger.exception("Could not initialize bounded columnar export")
                return jsonify({"error":"export_failed","message":str(exc)}),422

    if dataset["extension"].lower() in {"xlsx", "xlsm"}:
        query = request.args.get("q", "").strip()[:250]
        try:
            requested_filters = json.loads(request.args.get("filters", "[]"))
        except json.JSONDecodeError:
            return jsonify({"error":"invalid_filters","message":"filters must be a JSON array."}),400
        if not isinstance(requested_filters, list) or len(requested_filters) > 20:
            return jsonify({"error":"invalid_filters","message":"Provide no more than 20 filters."}),400
        sort_by = request.args.get("sort_by")
        if sort_by and _can_stream_explorer_filters(dataset, requested_filters):
            schema_columns = [
                str(column.get("name"))
                for column in dataset.get("profile", {}).get("columns", [])
                if column.get("name") is not None
            ]
            if sort_by not in schema_columns:
                return jsonify({"error":"invalid_sort","message":"Unknown sort column."}),400
            sort_dir = request.args.get("sort_dir", "asc")
            if sort_dir not in {"asc", "desc"}:
                return jsonify({"error":"invalid_sort","message":"sort_dir must be asc or desc."}),400
            raw_columns = request.args.get("columns")
            if raw_columns:
                try:
                    visible_columns = json.loads(raw_columns)
                except json.JSONDecodeError:
                    return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
                if (
                    not isinstance(visible_columns, list)
                    or not visible_columns
                    or any(column not in schema_columns for column in visible_columns)
                ):
                    return jsonify({"error":"invalid_columns","message":"Select one or more valid dataset columns."}),400
            else:
                visible_columns = schema_columns
            try:
                sorted_chunks = _iter_dataset_excel_sorted_export(
                    dataset,
                    extension=dataset["extension"].lower(),
                    sort_by=sort_by,
                    ascending=(sort_dir == "asc"),
                    columns=visible_columns,
                    transform=lambda frame: _filter_explorer_chunk(
                        frame, query, requested_filters
                    ),
                )
                first_chunk = next(sorted_chunks)
            except (DatasetSortUnsupported, DatasetPageUnsupported):
                pass
            except DatasetReadError as exc:
                return jsonify({"error":"export_failed","message":str(exc)}),422
            except Exception as exc:
                from .analysis.engine import AnalysisError
                if isinstance(exc, (AnalysisError, ValueError, TypeError)):
                    return jsonify({"error":"invalid_filter","message":str(exc)}),400
                current_app.logger.exception("Could not initialize disk-backed Excel sorted export")
                return jsonify({"error":"export_failed","message":str(exc)}),422
            else:
                def stream_excel_sorted_export():
                    yield first_chunk
                    yield from sorted_chunks

                return Response(
                    stream_excel_sorted_export(),
                    mimetype="text/csv",
                    headers={
                        "Content-Disposition": (
                            f"attachment; filename={dataset['id'][:8]}-dataforge-export.csv"
                        )
                    },
                )

        elif not sort_by and _can_stream_explorer_filters(dataset, requested_filters):
            schema_columns, dtype_map, datetime_dtypes = _dataset_json_dtypes(dataset)
            raw_columns = request.args.get("columns")
            if raw_columns:
                try:
                    visible_columns = json.loads(raw_columns)
                except json.JSONDecodeError:
                    return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
                if (
                    not isinstance(visible_columns, list)
                    or not visible_columns
                    or any(column not in schema_columns for column in visible_columns)
                ):
                    return jsonify({"error":"invalid_columns","message":"Select one or more valid dataset columns."}),400
            else:
                visible_columns = schema_columns
            try:
                frames = iter_excel_frames(
                    Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"],
                    dataset["extension"].lower(),
                    max_rows=current_app.config["MAX_ROWS"],
                    max_columns=current_app.config.get("MAX_COLUMNS", 500),
                    max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                    max_file_bytes=current_app.config.get("MAX_CONTENT_LENGTH", 250 * 1024 * 1024),
                    max_archive_entries=current_app.config.get("MAX_ARCHIVE_ENTRIES", 10_000),
                    max_expanded_bytes=current_app.config.get("MAX_EXPANDED_BYTES", 268_435_456),
                    max_compression_ratio=current_app.config.get("MAX_COMPRESSION_RATIO", 1_000),
                    columns=schema_columns,
                    dtype_map=dtype_map,
                    datetime_dtypes=datetime_dtypes,
                )
                return _bounded_frame_csv_response(
                    dataset, frames, visible_columns, query, requested_filters
                )
            except DatasetPageUnsupported:
                pass
            except DatasetReadError as exc:
                return jsonify({"error":"export_failed","message":str(exc)}),422
            except Exception as exc:
                from .analysis.engine import AnalysisError
                if isinstance(exc, (AnalysisError, ValueError, TypeError)):
                    return jsonify({"error":"invalid_filter","message":str(exc)}),400
                current_app.logger.exception("Could not initialize bounded Excel export")
                return jsonify({"error":"export_failed","message":str(exc)}),422

    if dataset["extension"].lower() in {"csv", "tsv", "txt"}:
        query = request.args.get("q", "").strip()[:250]
        try:
            requested_filters = json.loads(request.args.get("filters", "[]"))
        except json.JSONDecodeError:
            return jsonify({"error":"invalid_filters","message":"filters must be a JSON array."}),400
        if not isinstance(requested_filters, list) or len(requested_filters) > 20:
            return jsonify({"error":"invalid_filters","message":"Provide no more than 20 filters."}),400
        sort_by = request.args.get("sort_by")
        if sort_by and _can_stream_explorer_filters(dataset, requested_filters):
            schema_columns = [
                str(column.get("name"))
                for column in dataset.get("profile", {}).get("columns", [])
                if column.get("name") is not None
            ]
            if sort_by not in schema_columns:
                return jsonify({"error":"invalid_sort","message":"Unknown sort column."}),400
            sort_dir = request.args.get("sort_dir", "asc")
            if sort_dir not in {"asc", "desc"}:
                return jsonify({"error":"invalid_sort","message":"sort_dir must be asc or desc."}),400
            raw_columns = request.args.get("columns")
            if raw_columns:
                try:
                    visible_columns = json.loads(raw_columns)
                except json.JSONDecodeError:
                    return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
                if (
                    not isinstance(visible_columns, list)
                    or not visible_columns
                    or any(column not in schema_columns for column in visible_columns)
                ):
                    return jsonify({"error":"invalid_columns","message":"Select one or more valid dataset columns."}),400
            else:
                visible_columns = schema_columns

            try:
                sorted_chunks = iter_csv_sorted_export(
                    Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"],
                    dataset["extension"],
                    sort_by=sort_by,
                    ascending=(sort_dir == "asc"),
                    columns=visible_columns,
                    dtype_map=_dataset_csv_dtype_map(dataset),
                    reader_options={
                        "max_rows": current_app.config["MAX_ROWS"],
                        "max_columns": current_app.config.get("MAX_COLUMNS", 500),
                        "max_total_cells": current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                        "max_file_bytes": current_app.config.get("MAX_CONTENT_LENGTH", 250 * 1024 * 1024),
                        "max_field_chars": current_app.config.get("MAX_FIELD_CHARS", 1_048_576),
                        "max_record_bytes": current_app.config.get("MAX_RECORD_BYTES", 8_388_608),
                    },
                    transform=lambda frame: _filter_explorer_chunk(
                        frame, query, requested_filters
                    ),
                    temp_dir=current_app.config.get("TEMP_FOLDER"),
                    max_spool_bytes=current_app.config.get(
                        "MAX_SORTED_EXPORT_SPOOL_BYTES", 512 * 1024 * 1024
                    ),
                )
                first_chunk = next(sorted_chunks)
            except DatasetSortUnsupported:
                # Preserve the original full-frame behavior for object/string sorts.
                pass
            except DatasetReadError as exc:
                return jsonify({"error":"export_failed","message":str(exc)}),422
            except Exception as exc:
                from .analysis.engine import AnalysisError
                if isinstance(exc, (AnalysisError, ValueError, TypeError)):
                    return jsonify({"error":"invalid_filter","message":str(exc)}),400
                current_app.logger.exception("Could not initialize disk-backed sorted export")
                return jsonify({"error":"export_failed","message":str(exc)}),422
            else:
                def stream_sorted_export():
                    yield first_chunk
                    yield from sorted_chunks

                return Response(
                    stream_sorted_export(),
                    mimetype="text/csv",
                    headers={
                        "Content-Disposition": (
                            f"attachment; filename={dataset['id'][:8]}-dataforge-export.csv"
                        )
                    },
                )

        if not sort_by and _can_stream_explorer_filters(dataset, requested_filters):
            schema_columns = [
                str(column.get("name"))
                for column in dataset["profile"].get("columns", [])
                if column.get("name") is not None
            ]
            raw_columns = request.args.get("columns")
            if raw_columns:
                try:
                    columns = json.loads(raw_columns)
                except json.JSONDecodeError:
                    return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
            else:
                columns = schema_columns
            if (
                not isinstance(columns, list)
                or not columns
                or any(column not in schema_columns for column in columns)
            ):
                return jsonify({"error":"invalid_columns","message":"Select one or more valid dataset columns."}),400

            try:
                chunks = iter_csv_chunks(
                    Path(current_app.config["UPLOAD_FOLDER"]) / dataset["stored_name"],
                    dataset["extension"],
                    max_rows=current_app.config["MAX_ROWS"],
                    max_columns=current_app.config.get("MAX_COLUMNS", 500),
                    max_total_cells=current_app.config.get("MAX_TOTAL_CELLS", 5_000_000),
                    max_file_bytes=current_app.config.get("MAX_CONTENT_LENGTH", 250 * 1024 * 1024),
                    max_field_chars=current_app.config.get("MAX_FIELD_CHARS", 1_048_576),
                    max_record_bytes=current_app.config.get("MAX_RECORD_BYTES", 8_388_608),
                    dtype_map=_dataset_csv_dtype_map(dataset),
                )
                chunk_iterator = iter(chunks)
                first_raw_chunk = next(chunk_iterator, None)
                first_filtered_chunk = (
                    _filter_explorer_chunk(first_raw_chunk, query, requested_filters)
                    if first_raw_chunk is not None else None
                )
            except DatasetReadError as exc:
                return jsonify({"error":"export_failed","message":str(exc)}),422
            except Exception as exc:
                from .analysis.engine import AnalysisError
                if isinstance(exc, (AnalysisError, ValueError, TypeError)):
                    return jsonify({"error":"invalid_filter","message":str(exc)}),400
                current_app.logger.exception("Could not initialize streamed dataset export")
                return jsonify({"error":"export_failed","message":str(exc)}),422

            from itertools import chain
            from .exports import iter_frame_csv

            def stream_export():
                # Emit one BOM/header even when filtering produces zero records.
                yield from iter_frame_csv(
                    pd.DataFrame(columns=columns),
                    include_bom=True,
                    include_header=True,
                )
                filtered_chunks = chain(
                    [first_filtered_chunk] if first_filtered_chunk is not None else [],
                    (
                        _filter_explorer_chunk(chunk, query, requested_filters)
                        for chunk in chunk_iterator
                    ),
                )
                for filtered in filtered_chunks:
                    if filtered.empty:
                        continue
                    yield from iter_frame_csv(
                        filtered[columns],
                        include_bom=False,
                        include_header=False,
                    )

            return Response(
                stream_export(),
                mimetype="text/csv",
                headers={
                    "Content-Disposition": (
                        f"attachment; filename={dataset['id'][:8]}-dataforge-export.csv"
                    )
                },
            )

    try:
        frame=read_dataset(Path(current_app.config["UPLOAD_FOLDER"])/dataset["stored_name"],dataset["extension"],max_rows=current_app.config["MAX_ROWS"],max_columns=current_app.config.get("MAX_COLUMNS",500),max_total_cells=current_app.config.get("MAX_TOTAL_CELLS",5_000_000),max_file_bytes=current_app.config.get("MAX_CONTENT_LENGTH",250*1024*1024),max_field_chars=current_app.config.get("MAX_FIELD_CHARS",1_048_576),max_record_bytes=current_app.config.get("MAX_RECORD_BYTES",8_388_608),max_archive_entries=current_app.config.get("MAX_ARCHIVE_ENTRIES",10_000),max_expanded_bytes=current_app.config.get("MAX_EXPANDED_BYTES",268_435_456),max_compression_ratio=current_app.config.get("MAX_COMPRESSION_RATIO",1_000))
        query=request.args.get("q","").strip()[:250]
        if query:
            mask=frame.astype("string").apply(lambda col: col.str.contains(query,case=False,na=False,regex=False)).any(axis=1)
            frame=frame.loc[mask]
        try: filters=json.loads(request.args.get("filters","[]"))
        except json.JSONDecodeError: return jsonify({"error":"invalid_filters","message":"filters must be a JSON array."}),400
        if not isinstance(filters,list) or len(filters)>20: return jsonify({"error":"invalid_filters","message":"Provide no more than 20 filters."}),400
        if filters:
            from .analysis.engine import _apply_filters, AnalysisError
            frame=_apply_filters(frame,filters)
        sort_by=request.args.get("sort_by")
        sort_dir=request.args.get("sort_dir","asc")
        if sort_by:
            if sort_by not in frame.columns or sort_dir not in {"asc","desc"}: return jsonify({"error":"invalid_sort","message":"Invalid sort selection."}),400
            frame=frame.sort_values(sort_by,ascending=(sort_dir=="asc"),na_position="last",kind="mergesort")
        try: columns=json.loads(request.args.get("columns",json.dumps(list(frame.columns))))
        except json.JSONDecodeError: return jsonify({"error":"invalid_columns","message":"columns must be a JSON array."}),400
        if not isinstance(columns,list) or not columns or any(c not in frame.columns for c in columns):
            return jsonify({"error":"invalid_columns","message":"Select one or more valid dataset columns."}),400
        frame=frame[columns]
        from .exports import iter_frame_csv
        return Response(
            iter_frame_csv(frame),
            mimetype="text/csv",
            headers={
                "Content-Disposition": (
                    f"attachment; filename={dataset['id'][:8]}-dataforge-export.csv"
                )
            },
        )
    except Exception as exc:
        current_app.logger.exception("Dataset export failed")
        return jsonify({"error":"export_failed","message":str(exc)}),422

@api.delete("/datasets/<dataset_id>")
def delete_dataset(dataset_id):
    repository = repo()
    dataset = repository.get_dataset(dataset_id)
    if not dataset:
        return jsonify({"error": "dataset_not_found"}), 404

    cancellation = repository.cancel_active_jobs_for_dataset(dataset_id)
    running_cancelling = cancellation["running_cancelling"]
    if running_cancelling:
        return jsonify({
            "error": "dataset_jobs_cancelling",
            "message": "Active analysis jobs were asked to stop. Retry dataset deletion after they reach a terminal state.",
            "queued_jobs_cancelled": len(cancellation["queued_cancelled"]),
            "running_jobs_cancelling": len(running_cancelling),
        }), 409

    deletion = repository.delete_dataset_and_enqueue_cleanup(dataset_id)
    if deletion is None:
        return jsonify({"error": "delete_failed"}), 409

    from .maintenance import process_pending_file_cleanup
    cleanup = process_pending_file_cleanup(
        current_app.config["DATABASE_PATH"],
        {
            "uploads": current_app.config["UPLOAD_FOLDER"],
            "reports": current_app.config["REPORT_FOLDER"],
            "runs": current_app.config["RUN_FOLDER"],
        },
        logger=current_app.logger,
    )
    with connect(current_app.config["DATABASE_PATH"]) as connection:
        pending_count = int(
            connection.execute("SELECT COUNT(*) FROM pending_file_cleanup").fetchone()[0]
        )
    return jsonify({
        "deleted": True,
        "dataset_id": dataset_id,
        "deleted_analysis_runs": deletion["deleted_analysis_runs"],
        "cleanup_pending": pending_count,
        "cleanup_failures_this_request": cleanup["failed"],
    })

@api.get("/datasets/<dataset_id>/default-config")
def get_default_config(dataset_id):
    dataset=repo().get_dataset(dataset_id)
    if not dataset: return jsonify({"error":"dataset_not_found"}),404
    return jsonify({"config":default_config(dataset["profile"])})

@api.post("/analysis")
def start_analysis():
    payload=request.get_json(silent=True) or {}
    dataset_id=payload.get("dataset_id")
    dataset=repo().get_dataset(dataset_id) if dataset_id else None
    if not dataset: return jsonify({"error":"dataset_not_found","message":"Select an uploaded dataset."}),404
    config=payload.get("config")
    if not isinstance(config,dict): config=default_config(dataset["profile"])
    try:
        from .analysis.validators import validate_config
        config=validate_config(config,dataset["profile"],list(c["name"] for c in dataset["profile"]["columns"]))
    except AnalysisValidationError as exc:
        return jsonify({"error":"invalid_configuration","message":str(exc)}),400
    try:
        # Capacity is reserved inside a single SQLite BEGIN IMMEDIATE
        # transaction in JobManager/Repository. Do not reintroduce a
        # list_jobs()-then-submit check here: it is inherently racy.
        job = current_app.extensions["dataforge_jobs"].submit_analysis(dataset_id, config)
    except WorkspaceQuotaExceeded as exc:
        return jsonify({"error": "workspace_quota_exceeded", "message": str(exc)}), 429
    except ActiveJobLimitReached as exc:
        return jsonify({
            "error": "too_many_active_jobs",
            "message": str(exc),
            "limit": exc.limit,
            "active_jobs": exc.active_count,
        }), 429
    except JobDispatchError:
        current_app.logger.exception("Could not schedule analysis job for dataset %s", dataset_id)
        return jsonify({
            "error": "job_submission_failed",
            "message": "The analysis worker could not be scheduled. Please retry shortly.",
        }), 503
    return jsonify({"job_id":job["id"],"status":"queued","status_url":url_for("api.get_job",job_id=job["id"])}),202

@api.post("/jobs/<job_id>/cancel")
def cancel_job(job_id):
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        abort(404)
    repository = repo()
    job = repository.get_job(job_id)
    if not job:
        return jsonify({"error": "job_not_found"}), 404
    outcome = repository.request_job_cancel(job_id)
    if outcome is None:
        return jsonify({"error": "job_not_found"}), 404
    if outcome not in {"cancelled", "cancelling"}:
        return jsonify({
            "error": "job_not_cancellable",
            "message": f"The job is already {outcome}.",
            "status": outcome,
        }), 409
    return jsonify({"job_id": job_id, "status": outcome}), 202


@api.post("/jobs/<job_id>/retry")
def retry_job(job_id):
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        abort(404)
    repository = repo()
    previous = repository.get_job(job_id)
    if not previous:
        return jsonify({"error": "job_not_found"}), 404
    if previous["status"] not in {"failed", "cancelled", "timed_out"}:
        return jsonify({
            "error": "job_not_retryable",
            "message": "Only failed, cancelled or timed-out jobs can be resubmitted.",
        }), 409
    if not repository.get_dataset(previous["dataset_id"]):
        return jsonify({"error": "dataset_not_found"}), 404
    try:
        new_job = current_app.extensions["dataforge_jobs"].submit_analysis(
            previous["dataset_id"], previous["config"]
        )
    except ActiveJobLimitReached as exc:
        return jsonify({
            "error": "too_many_active_jobs",
            "message": str(exc),
            "limit": exc.limit,
        }), 429
    except JobDispatchError as exc:
        return jsonify({"error": "job_dispatch_failed", "message": str(exc)}), 503
    return jsonify({"job_id": new_job["id"], "status": "queued", "retry_of": job_id}), 202


@api.get("/jobs/<job_id>")
def get_job(job_id):
    job=repo().get_job(job_id)
    if not job: return jsonify({"error":"job_not_found"}),404
    if job["status"]=="completed":
        with __import__("contextlib").suppress(Exception):
            # Reuse the database context manager so both transaction handling
            # and connection closure are guaranteed on every path.
            with connect(current_app.config["DATABASE_PATH"]) as conn:
                owner_id = getattr(g, "dataforge_user_id", None)
                sql = "SELECT id FROM analysis_runs WHERE job_id=?"
                params = [job_id]
                if owner_id is not None:
                    sql += " AND owner_id=?"
                    params.append(owner_id)
                row = conn.execute(sql, params).fetchone()
                if row:
                    job["run_id"] = row[0]
    return jsonify({"job":job})

@api.get("/reports")
def list_reports(): return jsonify({"reports":repo().list_reports()})

@api.get("/reports/<run_id>")
def get_report(run_id):
    if not re.fullmatch(r"[0-9a-f]{32}", run_id): abort(404)
    if not repo().get_run(run_id): abort(404)
    path=Path(current_app.config["REPORT_FOLDER"])/run_id/"report.json"
    if not path.exists(): return jsonify({"error":"report_not_found"}),404
    return jsonify({"report":json.loads(path.read_text(encoding="utf-8"))})

@api.get("/reports/<run_id>/download/<kind>")
def download_report(run_id,kind):
    if not re.fullmatch(r"[0-9a-f]{32}", run_id): abort(404)
    # Enforce owner authorization before touching any report artifact path.
    # CSV exports read the run from the repository; PDF/XLSX/HTML/JSON are
    # filesystem-backed and must not rely on an unguessable run ID as access control.
    run = repo().get_run(run_id)
    if not run: abort(404)
    if kind in {"findings-csv","group-analysis-csv","statistical-tests-csv","correlations-csv","numeric-summary-csv","categorical-summary-csv","outliers-csv","historical-analysis-csv","data-quality-csv"}:
        from .exports import export_result_csv
        payload=export_result_csv(run["result"],kind)
        return Response(payload,mimetype="text/csv",headers={"Content-Disposition":f"attachment; filename=dataforge-{kind}-{run_id[:8]}.csv"})
    if kind not in {"html","pdf","xlsx","json"}: abort(404)
    base=Path(current_app.config["REPORT_FOLDER"])/run_id
    filenames={"html":"report.html","pdf":"report.pdf","xlsx":"report.xlsx","json":"report.json"}
    path=base/filenames[kind]
    if not path.is_file(): abort(404)
    if kind == "html":
        document = path.read_text(encoding="utf-8")
        document = _nonce_standalone_report_blocks(document)
        return Response(
            document,
            mimetype="text/html",
            headers={"Content-Disposition": f'inline; filename="dataforge-report-{run_id}.html"'},
        )
    attachment_mime_types = {
        "pdf": "application/pdf",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "json": "application/json",
    }
    return send_file(
        path,
        mimetype=attachment_mime_types[kind],
        as_attachment=True,
        download_name=f"dataforge-report-{run_id}.{kind}",
    )

@api.delete("/history/<run_id>")
def delete_analysis_run(run_id):
    if not re.fullmatch(r"[0-9a-f]{32}", run_id):
        abort(404)
    if not repo().delete_run_and_enqueue_cleanup(run_id):
        return jsonify({"error": "run_not_found"}), 404

    from .maintenance import process_pending_file_cleanup
    cleanup = process_pending_file_cleanup(
        current_app.config["DATABASE_PATH"],
        {
            "uploads": current_app.config["UPLOAD_FOLDER"],
            "reports": current_app.config["REPORT_FOLDER"],
            "runs": current_app.config["RUN_FOLDER"],
        },
        logger=current_app.logger,
    )
    with connect(current_app.config["DATABASE_PATH"]) as connection:
        pending_count = int(
            connection.execute("SELECT COUNT(*) FROM pending_file_cleanup").fetchone()[0]
        )
    return jsonify({
        "deleted": True,
        "run_id": run_id,
        "cleanup_pending": pending_count,
        "cleanup_failures_this_request": cleanup["failed"],
    })


@api.get("/history")
def history_api(): return jsonify({"runs":repo().list_runs(limit=200)})

@api.get("/system/diagnostics")
def diagnostics():
    import os
    checks={}
    for key in ("UPLOAD_FOLDER","REPORT_FOLDER","EXPORT_FOLDER"):
        path=Path(current_app.config[key])
        checks[key]={"exists":path.is_dir(),"writable":path.is_dir() and os.access(path,os.W_OK)}
    database_path=Path(current_app.config["DATABASE_PATH"])
    checks["database"]={"exists":database_path.is_file(),"parent_writable":database_path.parent.is_dir() and os.access(database_path.parent,os.W_OK)}
    healthy=all(item.get("exists",False) and item.get("writable",item.get("parent_writable",False)) for item in checks.values())
    return jsonify({"status":"ok" if healthy else "warning","checks":checks})


def _safe_cell(value):
    from .utils import json_safe
    return json_safe(value)


def register_blueprints(app):
    app.register_blueprint(pages)
    app.register_blueprint(api)
