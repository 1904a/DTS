"""Detect and read tabular files from Bronze."""

import codecs
import csv
import io
import json
from itertools import islice
from pathlib import Path
from typing import Literal
from zipfile import BadZipFile, ZipFile

import polars as pl


FileFormat = Literal["csv", "tsv", "excel", "json", "ndjson", "parquet"]
_SAMPLE_SIZE = 64 * 1024
_EXCEL_SUFFIXES = {".xls", ".xlsx", ".xlsm", ".xlsb"}
_NDJSON_SUFFIXES = {".ndjson", ".jsonl"}


def _delimiter_width(sample: str, separator: str) -> int:
    """Return the width of consistently delimited records in the sample."""
    reader = csv.reader(io.StringIO(sample, newline=""), delimiter=separator)
    widths = {len(row) for row in islice((row for row in reader if row), 10)}
    return widths.pop() if len(widths) == 1 else 0


def detect_format(source: str | Path) -> FileFormat:
    """Use file signatures and text records, with the suffix as a hint."""
    path = Path(source)
    suffix = path.suffix.lower()
    with path.open("rb") as stream:
        prefix = stream.read(_SAMPLE_SIZE + 1)
        if prefix.startswith(b"PAR1"):
            stream.seek(-4, io.SEEK_END)
            if stream.read(4) == b"PAR1" and len(prefix) >= 12:
                return "parquet"
            raise ValueError(f"Incomplete Parquet file: {path}")

    if prefix.startswith(b"PK\x03\x04"):
        try:
            with ZipFile(path) as archive:
                entries = set(archive.namelist())
        except BadZipFile as exc:
            raise ValueError(f"Invalid ZIP or Excel file: {path}") from exc
        if entries.intersection({"xl/workbook.xml", "xl/workbook.bin"}):
            return "excel"
        raise ValueError(f"ZIP file does not contain an Excel workbook: {path}")

    if prefix.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        if suffix in _EXCEL_SUFFIXES:
            return "excel"
        raise ValueError(f"Legacy Excel files require an Excel extension: {path}")

    truncated = len(prefix) > _SAMPLE_SIZE
    try:
        decoder = codecs.getincrementaldecoder("utf-8-sig")()
        sample = decoder.decode(prefix[:_SAMPLE_SIZE], final=not truncated)
    except UnicodeDecodeError as exc:
        raise ValueError(f"Unsupported format or invalid UTF-8: {path}") from exc

    if not sample.strip() or "\x00" in sample:
        raise ValueError(f"Empty file or unsupported format: {path}")

    text = sample.lstrip()
    leading_value = text[1:].lstrip()
    if text.startswith("[") and (not leading_value or leading_value.startswith(("{", "]"))):
        return "json"
    if text.startswith("{") and (not leading_value or leading_value.startswith(('"', "}"))):
        first_line, newline, remaining = text.partition("\n")
        try:
            first_record = json.loads(first_line)
        except json.JSONDecodeError:
            if not newline and suffix in _NDJSON_SUFFIXES:
                return "ndjson"
            return "json"
        if isinstance(first_record, dict):
            if remaining.strip() or suffix in _NDJSON_SUFFIXES:
                return "ndjson"
            return "json"

    # Ignore a partial physical line at the sample boundary when possible.
    if truncated:
        last_newline = max(sample.rfind("\r"), sample.rfind("\n"))
        if last_newline >= 0:
            sample = sample[:last_newline + 1]

    csv_width = _delimiter_width(sample, ",")
    tsv_width = _delimiter_width(sample, "\t")
    if csv_width > 1 and tsv_width > 1:
        if suffix == ".csv":
            return "csv"
        if suffix == ".tsv":
            return "tsv"
        raise ValueError(f"Ambiguous delimiter. Use a .csv or .tsv extension: {path}")
    if tsv_width > 1 or (csv_width <= 1 and suffix == ".tsv"):
        return "tsv"
    if csv_width > 1 or suffix == ".csv":
        return "csv"
    raise ValueError(f"Unsupported tabular format: {path}")


def read_dataset(source: str | Path, *, sheet_name: str | None = None) -> pl.LazyFrame:
    """Read one dataset as a Polars LazyFrame, using the first Excel sheet by default."""
    path = Path(source)
    file_format = detect_format(path)
    if sheet_name is not None and file_format != "excel":
        raise ValueError("A sheet name can only be specified for Excel files.")

    match file_format:
        case "csv" | "tsv":
            separator = "\t" if file_format == "tsv" else ","
            return pl.scan_csv(path, separator=separator, glob=False)
        case "excel":
            with path.open("rb") as stream:
                frame = pl.read_excel(stream, sheet_name=sheet_name, engine="calamine")
            return frame.lazy()
        case "json":
            return pl.read_json(path, infer_schema_length=None).lazy()
        case "ndjson":
            # Polars expands globs in NDJSON paths and does not skip a UTF-8 BOM.
            with path.open("rb") as stream:
                has_bom = stream.read(3) == codecs.BOM_UTF8
                if has_bom or any(character in str(path) for character in "*?[]"):
                    stream.seek(3 if has_bom else 0)
                    return pl.scan_ndjson(stream, infer_schema_length=None)
            return pl.scan_ndjson(path, infer_schema_length=None)
        case "parquet":
            return pl.scan_parquet(path, glob=False, hive_partitioning=False)
