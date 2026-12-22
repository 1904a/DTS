"""Stage tabular sources in bounded Arrow batches, keeping Bronze separate."""

import codecs
import csv
import io
import json
import re
import shutil
import stat
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from itertools import chain, islice
from pathlib import Path, PurePosixPath
from zipfile import ZipFile, is_zipfile

import chardet
import fastexcel
import ijson
import openpyxl
import polars as pl
import pyarrow as pa
import pyarrow.parquet as pq

from .ingestion import detect_format

ROW_ID = "__dts_row_id"
DELIMITERS = ",\t;|"


@dataclass
class InputTable:
    name: str
    origin: str
    format: str
    stage: Path
    columns: list
    options: dict


def names_for(headers, *, normalize=True, prefix="column"):
    used = {ROW_ID}
    columns = []
    for index, original in enumerate(headers, 1):
        original = str(original) if original is not None else ""
        text = unicodedata.normalize("NFKC", original.strip())
        text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", text)
        base = re.sub(r"[\W_]+", "_", text.lower()).strip("_") if normalize else original
        base = base or f"{prefix}_{index}"
        if base[0].isdigit():
            base = f"{prefix}_{base}"
        name, suffix = base, 2
        while name in used:
            name = f"{base}_{suffix}"
            suffix += 1
        used.add(name)
        columns.append({"original_column_name": original, "normalized_column_name": name})
    return columns


def scalar(value):
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, (dict, list)):
        return json_text(value)
    if isinstance(value, bool):
        return str(value).lower()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def json_text(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return "{" + ",".join(f"{json_text(key)}:{json_text(item)}" for key, item in value.items()) + "}"
    if isinstance(value, list):
        return "[" + ",".join(map(json_text, value)) + "]"
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


class UniqueObject(dict):
    def __setitem__(self, key, value):
        if key in self:
            raise ValueError("Duplicate field in JSON object")
        super().__setitem__(key, value)


def unique_object(pairs):
    result = UniqueObject()
    for key, value in pairs:
        result[key] = value
    return result


def row_batches(rows, width, maximum, max_bytes):
    batch, size = [], 0
    for row in rows:
        if len(row) != width:
            raise ValueError("Delimited record width does not match the header")
        row_size = sum(4 * len(value) if isinstance(value, str) else 24 for value in row)
        if row_size > max_bytes:
            raise ValueError("Record exceeds the configured batch size limit")
        if batch and (len(batch) >= maximum or size + row_size > max_bytes):
            yield batch
            batch, size = [], 0
        batch.append(row)
        size += row_size
    if batch:
        yield batch


def stage_rows(rows, headers, path, limits, naming):
    if not headers or len(headers) > limits["max_columns"]:
        raise ValueError("Unsupported number of columns")
    columns = names_for(headers, **naming)
    fields = [column["normalized_column_name"] for column in columns]
    schema = pa.schema([(ROW_ID, pa.uint64()), *((col, pa.large_string()) for col in fields)])
    offset = 0
    batch_rows = min(limits["batch_rows"], max(1, 262144 // len(fields)))
    original_types = [set() for _ in fields]
    with pq.ParquetWriter(path, schema, compression="zstd") as writer:
        for batch in row_batches(rows, len(fields), batch_rows, limits["batch_bytes"]):
            chunks = [pa.array(range(offset + 1, offset + len(batch) + 1), type=pa.uint64())]
            for seen, values in zip(original_types, zip(*batch, strict=True), strict=True):
                seen.update(type(value).__name__ for value in values if value is not None)
                chunks.append(pa.array([scalar(value) for value in values], type=pa.large_string()))
            writer.write_batch(pa.RecordBatch.from_arrays(chunks, schema=schema))
            offset += len(batch)
    if not offset:
        raise ValueError("Table contains no records")
    dtype_names = {"str": "String", "int": "Integer", "float": "Float", "bool": "Boolean",
                   "date": "Date", "datetime": "Datetime", "time": "Time", "dict": "Object", "list": "Array"}
    for column, types in zip(columns, original_types, strict=True):
        column["original_dtype"] = "|".join(sorted(dtype_names.get(item, item) for item in types)) or "Unknown"
    return columns


def encoding_for(prefix, fallback):
    for bom, encoding in [(codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"),
                          (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16"),
                          (codecs.BOM_UTF8, "utf-8-sig")]:
        if prefix.startswith(bom):
            return encoding
    try:
        codecs.getincrementaldecoder("utf-8")().decode(prefix)
        return "utf-8"
    except UnicodeDecodeError:
        detected = chardet.detect(prefix)
        candidate = detected.get("encoding")
        if candidate and detected.get("confidence", 0) >= 0.7:
            return candidate
        for encoding in fallback:
            try:
                prefix.decode(encoding)
                return encoding
            except UnicodeDecodeError:
                continue
        raise ValueError("Unknown text encoding")


def row_sample(text, delimiter):
    return list(islice((row for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter) if row), 36))


def csv_options(text, suffix, settings):
    widths = {}
    for delimiter in DELIMITERS:
        rows = row_sample(text, delimiter)
        if len(rows) > 0 and len({len(row) for row in rows}) == 1 and len(rows[0]) > 1:
            widths[delimiter] = len(rows[0])
    preferred = "\t" if suffix == ".tsv" else ","
    if widths:
        delimiter = max(widths, key=lambda item: (widths[item], item == preferred))
    elif suffix in {".csv", ".tsv"}:
        delimiter = preferred
    else:
        raise ValueError("Unknown delimiter or unsupported file format")
    rows = row_sample(text, delimiter)
    header, evidence = header_options(rows, settings)
    return delimiter, header, evidence


def header_options(rows, settings):
    if not rows:
        raise ValueError("Empty delimited file")
    setting = settings["header"]
    if setting != "auto":
        return setting == "present", "configured"
    first, *other = [[str(value) if value is not None else "" for value in row] for row in rows]
    numeric = re.compile(r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?")
    if other and any(
        not numeric.fullmatch(name.strip()) and all(
            i < len(row) and numeric.fullmatch(row[i].strip()) for row in other[:12]
        ) for i, name in enumerate(first)
    ):
        return True, "value_type_change"
    if any(numeric.fullmatch(name.strip()) for name in first):
        return False, "numeric_first_record"
    return settings["ambiguous_header"] == "present", "ambiguous_fallback"


def json_records(path, encoding, ndjson):
    with path.open("r", encoding=encoding) as stream:
        if ndjson:
            records = (json.loads(line, parse_float=Decimal, object_pairs_hook=unique_object)
                       for line in stream if line.strip())
        else:
            char = next((char for char in iter(lambda: stream.read(1), "") if not char.isspace()), "")
            stream.seek(0)
            if char not in {"[", "{"}:
                raise ValueError("JSON needs an array of objects or one object")
            prefix = "item" if char == "[" else ""
            if encoding in {"utf-8", "utf-8-sig"}:
                with path.open("rb") as binary:
                    if encoding == "utf-8-sig":
                        binary.seek(len(codecs.BOM_UTF8))
                    yield from json_objects(ijson.items(binary, prefix, map_type=UniqueObject))
                return
            records = ijson.items(Utf8Reader(stream), prefix, map_type=UniqueObject)
        yield from json_objects(records)


class Utf8Reader:
    def __init__(self, source):
        self.source = source

    def read(self, size):
        return self.source.read(size).encode("utf-8")


def json_objects(records):
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("JSON records must be objects")
        yield record


def inspect_input(path, settings):
    with path.open("rb") as source:
        prefix = source.read(65536)
    if not prefix:
        raise ValueError("Empty input file")
    if prefix.startswith(b"PK") and is_zipfile(path):
        with ZipFile(path) as archive:
            entries = set(archive.namelist())
            if entries.intersection({"xl/workbook.xml", "xl/workbook.bin"}):
                return "excel", {}
        return "zip", {}
    if prefix.startswith((b"PAR1", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")):
        if prefix.startswith(b"\xd0"):
            return "excel", {}
        return detect_format(path), {}
    encoding = encoding_for(prefix, settings["encodings"])
    sample = codecs.getincrementaldecoder(encoding)().decode(prefix)
    if not sample.strip() or "\x00" in sample:
        raise ValueError("Empty or unsupported text")
    suffix = path.suffix.lower()
    if sample.lstrip().startswith(("[", "{")) or suffix in {".json", ".jsonl", ".ndjson"}:
        text = sample.lstrip()
        first, _, rest = text.partition("\n")
        try:
            multiple = isinstance(json.loads(first), dict) and bool(rest.strip())
        except ValueError:
            multiple = False
        return ("ndjson" if multiple or suffix in {".jsonl", ".ndjson"} else "json"), {"encoding": encoding}
    if len(prefix) == 65536:
        newline = sample.rfind("\n")
        if newline >= 0:
            sample = sample[:newline + 1]
    delimiter, header, evidence = csv_options(sample, suffix, settings)
    return ("tsv" if delimiter == "\t" else "csv"), {
        "encoding": encoding, "delimiter": delimiter, "has_header": header, "header_evidence": evidence,
    }


def archive_files(source, directory, limits, accounting):
    with ZipFile(source) as archive:
        entries = archive.infolist()
        accounting["members"] += len(entries)
        if accounting["members"] > limits["archive_members"]:
            raise ValueError("ZIP member limit exceeded")
        safe_entries = []
        for member in entries:
            name = member.filename.replace("\\", "/")
            parts = PurePosixPath(name).parts
            if not parts or name.startswith("/") or ".." in parts or any(":" in part for part in parts):
                raise ValueError("Unsafe ZIP member path")
            if stat.S_ISLNK(member.external_attr >> 16) or member.flag_bits & 1:
                raise ValueError("ZIP links and encrypted entries are unsupported")
            accounting.setdefault("archive_structure", []).append(
                {"path": name, "directory": member.is_dir(), "bytes": member.file_size,
                 "compressed_bytes": member.compress_size}
            )
            if member.is_dir() or name.startswith("__MACOSX/") or Path(name).name.startswith("."):
                continue
            if member.file_size / max(1, member.compress_size) > limits["archive_ratio"]:
                raise ValueError("ZIP compression ratio limit exceeded")
            accounting["bytes"] += member.file_size
            if accounting["bytes"] > limits["archive_bytes"]:
                raise ValueError("ZIP expansion limit exceeded")
            safe_entries.append((member, name))
        directory.mkdir(parents=True, exist_ok=True)
        if sum(member.file_size for member, _ in safe_entries) > shutil.disk_usage(directory).free:
            raise ValueError("Insufficient disk space to extract ZIP")
        for member, name in safe_entries:
            suffix = Path(name).suffix.lower()
            suffix = suffix if re.fullmatch(r"\.[a-z0-9]{1,12}", suffix) else ""
            path = directory / f"member_{accounting['index']:04d}{suffix}"
            accounting["index"] += 1
            with archive.open(member) as src, path.open("xb") as dst:
                remaining = member.file_size
                while chunk := src.read(1024 * 1024):
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise ValueError("ZIP member exceeded advertised size")
                    dst.write(chunk)
            yield path, name


def stage_inputs(path, name, scratch, config, *, depth=0, accounting=None, extracted=None,
                 on_member=None, on_issue=None):
    limits, settings = config["limits"], config["inference"]
    if accounting is None:
        accounting = {"members": 0, "bytes": 0, "index": 0}
    fmt, options = inspect_input(path, settings)
    name_rule = next((rule for rule in config["cleaning"]["rules"] if rule["condition"] == "column_names"), {})
    naming = {"normalize": name_rule.get("enabled", False),
              "prefix": name_rule.get("parameters", {}).get("generated_prefix", "column")}
    if fmt == "zip":
        if depth >= 2:
            raise ValueError("Unsupported nested ZIP depth")
        for member, relative in archive_files(path, extracted or scratch, limits, accounting):
            member_name = f"{name}/{relative}"
            member_label = PurePosixPath(relative).name.casefold()
            documentation = (PurePosixPath(relative).suffix.casefold() in {".md", ".markdown"}
                             or member_label == "datapackage.json" or member_label.endswith(".metadata.json"))
            if on_member:
                on_member(member, member_name, name, documentation)
            if documentation:
                continue
            try:
                yield from stage_inputs(member, member_name, scratch, config, depth=depth + 1,
                                        accounting=accounting, extracted=extracted,
                                        on_member=on_member, on_issue=on_issue)
            except Exception as exc:
                if not on_issue:
                    raise
                on_issue(member_name, exc)
        return

    def stage(headers, rows, sheet=None, **table_options):
        label = f"{name}::{sheet}" if sheet is not None else name
        index = accounting.setdefault("tables", 0)
        accounting["tables"] += 1
        target = scratch / f"table_{hash_path(path)}_{index}.parquet"
        columns = stage_rows(rows, headers, target, limits, naming)
        return InputTable(label, name, fmt, target, columns, dict(options, sheet=sheet, **table_options))

    def stage_sheet(records, title):
        buffered = list(islice(records, 36))
        if not buffered:
            return
        header, evidence = header_options(buffered, settings)
        if header and len(buffered) == 1:
            return
        if header:
            headers, *body = buffered
        else:
            headers = [f"column_{i}" for i in range(1, len(buffered[0]) + 1)]
            body = buffered
        yield stage(headers, chain(body, records), title, has_header=header, header_evidence=evidence,
                    header_row=1 if header else None)

    if fmt in {"csv", "tsv"}:
        csv.field_size_limit(limits["field_chars"])
        with path.open(encoding=options["encoding"], newline="") as source:
            records = iter(csv.reader(source, delimiter=options["delimiter"], strict=True))
            first = next(records, None)
            if first is None:
                raise ValueError("Empty delimited file")
            parsed = (row if row else [None] * len(first) for row in records)
            if options["has_header"]:
                yield stage(first, parsed, header_row=1)
            else:
                yield stage([f"column_{i}" for i in range(1, len(first) + 1)], chain([first], parsed), header_row=None)
    elif fmt in {"json", "ndjson"}:
        headers = {}
        for record in json_records(path, options["encoding"], fmt == "ndjson"):
            headers.update(dict.fromkeys(record))
            if len(headers) > limits["max_columns"]:
                raise ValueError("JSON column limit exceeded")
        rows = ([record.get(key) for key in headers]
                for record in json_records(path, options["encoding"], fmt == "ndjson"))
        yield stage(list(headers), rows)
    elif fmt == "excel":
        if path.stat().st_size > limits["excel_bytes"]:
            raise ValueError("Workbook exceeds configured Excel size limit")
        if is_zipfile(path):
            options["excel_format"] = "xlsx"
            with ZipFile(path) as archive:
                members = archive.infolist()
                if sum(item.file_size for item in members) > limits["archive_bytes"]:
                    raise ValueError("Workbook expansion limit exceeded")
            with path.open("rb") as stream:
                book = openpyxl.load_workbook(stream, read_only=True, data_only=False)
                try:
                    options["number_of_sheets"] = len(book.worksheets)
                    for sheet in book.worksheets:
                        try:
                            yield from stage_sheet(excel_rows(sheet), sheet.title)
                        except Exception as exc:
                            if not on_issue:
                                raise
                            on_issue(f"{name}::{sheet.title}", exc)
                finally:
                    book.close()
        else:
            options["excel_format"] = "xls"
            reader = fastexcel.read_excel(path)
            options["number_of_sheets"] = len(reader.sheet_names)
            for sheet in reader.sheet_names:
                try:
                    frame = reader.load_sheet(sheet, header_row=None, dtypes="string").to_polars()
                    yield from stage_sheet(frame.iter_rows(), sheet)
                except Exception as exc:
                    if not on_issue:
                        raise
                    on_issue(f"{name}::{sheet}", exc)
    else:
        frame = pl.scan_parquet(path, glob=False, hive_partitioning=False)
        schema = frame.collect_schema()
        if len(schema) > limits["max_columns"] or not len(schema):
            raise ValueError("Unsupported number of columns")
        columns = names_for(list(schema), **naming)
        for column, dtype in zip(columns, schema.values(), strict=True):
            column["original_dtype"] = str(dtype)
        rename = {column["original_column_name"]: column["normalized_column_name"] for column in columns}
        target = scratch / f"table_{hash_path(path)}.parquet"
        frame.rename(rename).with_row_index(ROW_ID, offset=1).sink_parquet(target, engine="streaming")
        if pq.ParquetFile(target).metadata.num_rows == 0:
            raise ValueError("Empty Parquet table")
        yield InputTable(name, name, fmt, target, columns, options)


def excel_rows(sheet):
    for row in sheet.iter_rows():
        values = []
        for cell in row:
            value = cell.value
            formatting = getattr(cell, "number_format", "")
            if type(value) is int and formatting and re.fullmatch(r"0{2,}", formatting):
                value = str(value).zfill(len(formatting))
            values.append(value)
        yield values


def hash_path(path):
    from hashlib import sha256

    return sha256(str(path).encode()).hexdigest()[:20]

