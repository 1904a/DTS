"""Generate independent, reproducible fixtures and an exact mutation ledger."""

import argparse
import csv
import json
import re
import shutil
from collections import Counter
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import openpyxl
import pyarrow as pa
import pyarrow.parquet as pq
import yaml
from faker import Faker

from .catalog import DOMAINS, business_rule_fields, field_specs
from .inject import DEFAULT_RATES, Injector

FORMATS = {"csv", "tsv", "json", "ndjson", "parquet", "xlsx"}
TEXT_FORMATS = {"csv", "tsv", "json", "ndjson"}
RUNTIME_ROOT = Path(__file__).resolve().parents[2]


def parse_size(text):
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(b|kb|mb|gb|kib|mib|gib)?", text.strip().lower())
    if not match:
        raise argparse.ArgumentTypeError("Use sizes such as 10MB, 500MB or 5GB")
    amount, unit = match.groups()
    factors = {None: 1, "b": 1, "kb": 1000, "mb": 1000**2, "gb": 1000**3,
               "kib": 1024, "mib": 1024**2, "gib": 1024**3}
    return int(float(amount) * factors[unit])


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


@contextmanager
def array_writer(path):
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write("[")
        prefix = "\n"

        def append(record):
            nonlocal prefix
            stream.write(prefix)
            stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
            prefix = ",\n"

        yield append
        stream.write("\n]\n")


@contextmanager
def row_writer(path, keys, headers):
    fmt = path.suffix[1:]
    if fmt in {"csv", "tsv"}:
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, delimiter="\t" if fmt == "tsv" else ",")
            writer.writerow(headers)
            yield lambda row: writer.writerow([row[key] for key in keys])
    elif fmt in {"json", "ndjson"}:
        if fmt == "json":
            with array_writer(path) as append:
                yield append
        else:
            with path.open("w", encoding="utf-8", newline="\n") as stream:
                yield lambda row: stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    elif fmt == "xlsx":
        book = openpyxl.Workbook(write_only=True)
        sheet = book.create_sheet(path.stem)
        sheet.append(headers)
        try:
            yield lambda row: sheet.append([row[key] for key in keys])
        finally:
            book.save(path)
            book.close()
    else:
        schema = pa.schema([(name, pa.large_string()) for name in keys])
        with pq.ParquetWriter(path, schema, compression="zstd") as writer:
            pending = []

            def append(row):
                pending.append({key: None if value is None else str(value) for key, value in row.items()})
                if len(pending) == 2048:
                    writer.write_table(pa.Table.from_pylist(pending, schema=schema))
                    pending.clear()

            yield append
            if pending:
                writer.write_table(pa.Table.from_pylist(pending, schema=schema))


def split_rows(rows, names):
    return {name: rows // len(names) + (index < rows % len(names)) for index, name in enumerate(names)}


def effective_contract(domain, rows, columns, tables, ambiguous, target_bytes, fmt, payload_bytes):
    if fmt not in FORMATS:
        raise ValueError(f"Unsupported format: {fmt}")
    if target_bytes is not None and fmt not in TEXT_FORMATS:
        raise ValueError("Target bytes are supported for CSV, TSV, JSON and NDJSON")
    if ambiguous and fmt not in {"csv", "tsv", "xlsx"}:
        raise ValueError("Header ambiguity requires CSV, TSV or XLSX")
    specs = field_specs(domain, tables, columns, ambiguous, bool(target_bytes or payload_bytes))
    if target_bytes is not None:
        if target_bytes < 4096:
            raise ValueError("Target bytes must be at least 4096")
        if rows is None:
            rows = max(2 * len(specs), target_bytes // 1500)
        if payload_bytes:
            raise ValueError("Use either a target size or an explicit payload width")
    rows = rows if rows is not None else 10000
    if rows < len(specs) * 2:
        raise ValueError("At least two rows per table are required")
    return specs, rows


def field_value(column, table, row, counts, rng, people, payloads):
    name, kind = column.name, column.kind
    start = date(2024, 1, 1) + timedelta(days=(row * 13) % 730)
    if column.target:
        # Deliberately repeat valid foreign keys while preserving a broad overlap.
        return f"{1 + (row - 1) // 2 % counts[column.target]:010d}"
    if name == "email":
        return f"{table}-{row}@synthetic.test"
    if name == "phone":
        return f"+1202555{100 + row % 100:04d}"
    if name == "url":
        return f"https://synthetic.test/{table}/{row}"
    if name == "full_name":
        return people[row % len(people)]
    if name == "city":
        return f"Ville fictive {1 + row % 11}"
    if name == "gender":
        return ("female", "male", "other")[row % 3]
    if name == "active":
        return "true" if row % 3 else "false"
    if name == "age":
        return str(20 + row % 62)
    if name == "grade":
        return str(50 + row % 51)
    if name == "group_key":
        return str(1 + row % 13)
    if name == "sequence_key":
        return str(row)
    if name == "null_sample":
        return f"sample-{row % 5}"
    if name == "constant_sample":
        return f"category-{row % 4}"
    if name == "high_cardinality":
        return f"group-{row % 10}"
    if name == "valid_unusual":
        return "5"
    if name == "synthetic_payload":
        return payloads[row % len(payloads)]
    if kind == "Date":
        if name in {"shipped_on", "discharged_on"}:
            start += timedelta(days=3)
        return start.isoformat()
    if kind == "Datetime":
        return f"{start.isoformat()}T{row % 23:02d}:30:00"
    if kind == "Decimal":
        cents = int(rng.integers(4000, 9100))
        return f"{cents // 100}.{cents % 100:02}"
    if kind == "Integer":
        return str(3 + row % 13)
    if kind == "Categorical":
        return ("alpha", "beta", "gamma")[row % 3]
    return f"{name}-{row % 7:02d}"


def clean_row(fields, table, row, counts, rng, people, payloads):
    key, *columns = fields
    return {key.name: f"{row:010d}", **{f.name: field_value(f, table, row, counts, rng, people, payloads)
                                        for f in columns}}


def headers_for(fields):
    labels = {"duplicate_header": "duplicate header", "duplicate_header_2": "duplicate header",
              "ten_tieng_viet": "Tên tiếng Việt"}
    return [labels.get(field.name, field.name) for field in fields]


def estimate_overhead(specs, counts, fmt, rows, people, seed):
    rng = np.random.default_rng(seed)
    sizes = []
    for table, fields in specs.items():
        for row in range(1, min(40, counts[table]) + 1):
            values = clean_row(fields, table, row, counts, rng, people, ("",))
            if fmt in {"json", "ndjson"}:
                size = len(json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode()) + 2
            else:
                size = sum(len(str(value or "").encode()) for value in values.values()) + len(fields) + 1
            sizes.append(size)
    return round(np.mean(sizes) * rows)


def json_scalar(value, kind):
    if not isinstance(value, str):
        return value
    if kind == "Integer" and re.fullmatch(r"-?(0|[1-9][0-9]*)", value):
        return int(value)
    if kind == "Boolean" and value in {"true", "false"}:
        return value == "true"
    return value


def normalize_ledger(event, fmt, types):
    def serialize(value, key):
        if isinstance(value, dict):
            return {column: serialize(item, column) for column, item in value.items()}
        if fmt in {"json", "ndjson"}:
            return json_scalar(value, types.get(key))
        if value is None:
            return "" if fmt in {"csv", "tsv"} else None
        if fmt == "xlsx" and value == "":
            return None
        return str(value)
    return dict(event, original_value=serialize(event["original_value"], event["column_name"]),
                corrupted_value=serialize(event["corrupted_value"], event["column_name"]))


def apply_ambiguity(table, row_id, row, count, duplicate):
    base = 1 if duplicate else row_id
    readings = {"null_sample": None, "constant_sample": "constant",
                "high_cardinality": f"record-{base:010d}"}
    if base == count:
        readings["valid_unusual"] = "10000"
    for column, replacement in readings.items():
        original = row[column]
        row[column] = replacement
        if original != replacement:
            yield {"table_name": table, "source_row_id": row_id, "column_name": column,
                   "original_value": original, "corrupted_value": replacement, "error_type": "data_ambiguity",
                   "expected_detection": False, "expected_action": "KEEP"}


def generate(output, rows=None, seed=42, *, domain="general", columns=None, tables=None, rates=None,
             fmt="csv", target_bytes=None, clean=False, ambiguous=False, payload_bytes=0):
    output = Path(output).resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError(f"Output is already populated: {output}")
    domain = domain.lower().replace("_", "-")
    if domain == "ecommerce":
        domain = "e-commerce"
    if domain not in DOMAINS:
        raise ValueError(f"Unknown domain: {domain}")
    specs, rows = effective_contract(domain, rows, columns, tables, ambiguous, target_bytes, fmt, payload_bytes)
    if clean and ambiguous:
        raise ValueError("Use --ambiguity for a fixture with ambiguous cases or --clean for a clean fixture")
    if rates is not None and not isinstance(rates, dict):
        raise ValueError("Error rates must be a YAML mapping")
    rates = {} if clean else {**(DEFAULT_RATES if rates is None else {}), **(rates or {})}
    if set(rates) - set(DEFAULT_RATES) or any(not isinstance(rate, (int, float)) or not 0 <= rate <= 1
                                           for rate in rates.values()):
        raise ValueError("Invalid error type or error rate")
    rng = np.random.default_rng(seed)
    faker = Faker()
    faker.seed_instance(seed)
    names = [faker.name() for _ in range(256)]
    counts = split_rows(rows, specs)
    if fmt == "xlsx" and (max(counts.values()) >= 1_048_576 or max(map(len, specs.values())) > 16_384):
        raise ValueError("The requested table exceeds XLSX worksheet limits")
    if target_bytes:
        overhead = estimate_overhead(specs, counts, fmt, rows, names, seed)
        if overhead > target_bytes:
            raise ValueError("Requested row count and schema already exceed the target size")
        payload_bytes = (target_bytes - overhead) // rows
    if not 0 <= payload_bytes <= 4_000_000:
        raise ValueError("Synthetic payload width must be between 0 and 4,000,000 bytes")
    output.parent.mkdir(parents=True, exist_ok=True)
    if target_bytes and shutil.disk_usage(output.parent).free < target_bytes * 3:
        raise ValueError("Insufficient free space for clean, corrupted and ground-truth artifacts")
    payload_count = max(1, min(32, 16_000_000 // max(1, payload_bytes)))
    payloads = tuple(faker.pystr(min_chars=payload_bytes, max_chars=payload_bytes) for _ in range(payload_count))
    clean_paths, corrupted_paths, relationships = [], [], []
    schema, table_totals = {}, {}
    for directory in ("clean_dataset", "corrupted_dataset"):
        (output / directory).mkdir(parents=True, exist_ok=True)
    with array_writer(output / "injected_errors.json") as log:
        for table, fields in specs.items():
            clean_path = output / "clean_dataset" / f"{table}.{fmt}"
            corrupted_path = output / "corrupted_dataset" / f"{table}.{fmt}"
            clean_paths.append(clean_path)
            corrupted_paths.append(corrupted_path)
            headers = headers_for(fields)
            clean_headers = [f.name for f in fields]
            baseline_headers = ["synthetic_label" if name == "col_001" else name for name in clean_headers]
            schema[table] = {"primary_key": fields[0].name, "composite_key": ["group_key", "sequence_key"],
                             "columns": [{"name": f.name, "header": header, "dtype": f.kind, "semantic": f.semantic}
                                         for f, header in zip(fields, headers, strict=True)],
                             "business_rule": business_rule_fields(fields)}
            for f in fields:
                if f.target:
                    relationships.append({"source_table": table, "source_column": f.name,
                                          "target_table": f.target, "target_column": specs[f.target][0].name,
                                          "type": "one_to_many"})
            injector = Injector(fields, counts[table], rates, rng)
            errors = Counter()
            types = {field.name: field.kind for field in fields}
            def emitted(record):
                if fmt in {"json", "ndjson"}:
                    return {key: json_scalar(value, types[key]) for key, value in record.items()}
                return record

            with row_writer(clean_path, clean_headers, baseline_headers) as put_clean, \
                 row_writer(corrupted_path, clean_headers, headers) as put_corrupted:
                first = clean_row(fields, table, 1, counts, rng, names, payloads)
                for row_id in range(1, counts[table] + 1):
                    record = first if row_id == 1 else clean_row(fields, table, row_id, counts, rng, names, payloads)
                    altered, event = injector.inject(table, row_id, record, first)
                    put_clean(emitted(record))
                    changes = [event] if event else []
                    if ambiguous:
                        altered = dict(altered)
                        duplicate = bool(event and event["error_type"] == "exact_duplicates")
                        variants = list(apply_ambiguity(table, row_id, altered, counts[table], duplicate))
                        if duplicate:
                            changes = [dict(event, original_value=record, corrupted_value=altered)]
                        else:
                            changes.extend(variants)
                    put_corrupted(emitted(altered))
                    for event in changes:
                        event = normalize_ledger(event, fmt, types)
                        if event["original_value"] != event["corrupted_value"]:
                            log(event)
                            errors[event["error_type"]] += 1
            if ambiguous:
                for field, header, baseline in zip(fields, headers, baseline_headers, strict=True):
                    if header != baseline:
                        log({"table_name": table, "source_row_id": None, "column_name": field.name,
                             "original_value": baseline, "corrupted_value": header, "error_type": "header_ambiguity",
                             "expected_detection": False, "expected_action": "NORMALIZE"})
                        errors["header_ambiguity"] += 1
            table_totals[table] = {"rows": counts[table], "columns": len(fields), "actual_injections": dict(errors)}
    config = {"domain": domain, "seed": seed, "rows": rows, "columns": columns, "tables": len(specs),
              "format": fmt, "rates": rates, "target_bytes": target_bytes, "payload_bytes": payload_bytes,
              "clean": clean, "ambiguous": ambiguous}
    expected = {"tables": table_totals, "rows": rows,
                "clean_bytes": sum(path.stat().st_size for path in clean_paths),
                "corrupted_bytes": sum(path.stat().st_size for path in corrupted_paths),
                "actual_injections": sum(sum(table["actual_injections"].values()) for table in table_totals.values())}
    write_json(output / "expected_schema.json", schema)
    write_json(output / "expected_relationships.json", relationships)
    write_json(output / "expected_results.json", expected)
    (output / "generation_config.yaml").write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    return {"root": output, "clean": clean_paths, "corrupted": corrupted_paths, "expected": expected}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, nargs="?")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--domain", choices=[*DOMAINS, "ecommerce"], default="general")
    parser.add_argument("--rows", type=int)
    parser.add_argument("--columns", type=int)
    parser.add_argument("--tables", type=int)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--format", choices=sorted(FORMATS), default="csv")
    parser.add_argument("--target-size", type=parse_size)
    parser.add_argument("--payload-bytes", type=int, default=0)
    parser.add_argument("--rates", type=Path, help="YAML mapping of error names to rates")
    parser.add_argument("--clean", action="store_true")
    parser.add_argument("--ambiguity", action="store_true")
    args = parser.parse_args(argv)
    destination = args.output or args.directory
    if destination is None:
        parent = RUNTIME_ROOT / "data/synthetic"
        destination = parent / f"{args.domain}-{args.seed}"
        index = 1
        while destination.exists():
            index += 1
            destination = parent / f"{args.domain}-{args.seed}-{index}"
    try:
        rates = yaml.safe_load(args.rates.read_text(encoding="utf-8")) if args.rates else None
        result = generate(destination, args.rows, args.seed, domain=args.domain, columns=args.columns, tables=args.tables,
                          rates=rates, fmt=args.format, target_bytes=args.target_size, clean=args.clean,
                          ambiguous=args.ambiguity, payload_bytes=args.payload_bytes)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps({"root": str(result["root"]), **result["expected"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

