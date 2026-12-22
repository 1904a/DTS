"""Automatic dataset-only scoring with the DTS3 General weights."""

import ipaddress
import re
from collections import Counter
from email.errors import MessageError
from email.headerregistry import Address
from functools import lru_cache
from urllib.parse import urlsplit

import polars as pl

from .schema_detection import INTEGER, conversion


# DTS3 config/scoring_weights.json. The DTS3 metrics share each dimension equally.
DIMENSIONS = {
    "accuracy": (20.8, {
        "A1": "Đúng kiểu dữ liệu", "A2": "Đúng định dạng",
    }),
    "completeness": (11.1, {
        "CP1": "Đầy đủ ô", "CP2": "Đầy đủ dòng", "CP3": "Cột có dữ liệu",
    }),
    "consistency": (23.3, {
        "CS1": "Không trùng dòng", "CS2": "Đúng cấu trúc dòng", "CS3": "Tên cột hợp lệ",
    }),
}
TYPE_CHECKS = {"Integer", "Decimal", "Float", "Time", "String", "Categorical", "Object", "Array"}
FORMATS = {
    "Email": {"email", "email_address", "e_mail", "e_mail_address"},
    "URL": {"url", "uri", "website_url", "web_url"},
    "IPv4": {"ipv4", "ipv4_address"},
    "IPv6": {"ipv6", "ipv6_address"},
    "UUID": {"uuid"},
    "Date": {"date"},
    "Datetime": {"datetime"},
    "Boolean": {"boolean"},
}
NUMERIC_TEXT = r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$"
UUID_TEXT = r"(?i)^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$"


def format_kind(field, has_header, kind):
    if kind in {"Date", "Datetime", "Boolean"}:
        return kind
    if field["semantic_type"] in {"Email", "URL"}:
        return field["semantic_type"]
    if has_header:
        name = re.sub(r"[^a-z0-9]+", "_", field["original_column_name"].lower()).strip("_")
        return next((fmt for fmt, names in FORMATS.items() if name in names), None)
    return None


def type_matches(col, dtype, kind):
    if kind in {"String", "Categorical"}:
        return pl.lit(dtype.base_type() in {pl.String, pl.Categorical, pl.Enum})
    if kind == "Object":
        return pl.lit(dtype.base_type() == pl.Struct)
    if kind == "Array":
        return pl.lit(dtype.base_type() in {pl.List, pl.Array})
    if kind == "Integer" and dtype.is_integer():
        return pl.lit(True)
    if kind in {"Decimal", "Float"} and dtype.is_numeric():
        return col.is_finite() if dtype.is_float() else pl.lit(True)
    if kind == "Time" and dtype == pl.Time:
        return pl.lit(True)
    if dtype != pl.String:
        return pl.lit(False)
    text = col.str.strip_chars()
    if kind == "Integer":
        return text.str.contains(INTEGER)
    if kind in {"Decimal", "Float"}:
        return text.str.contains(NUMERIC_TEXT)
    return text.str.strptime(pl.Time, "%H:%M:%S%.f", strict=False).is_not_null()


@lru_cache(maxsize=4096)
def syntax_matches(value, kind):
    try:
        if kind == "Email":
            address = Address(addr_spec=value)
            return bool(address.username and "." in address.domain and not re.search(r"\s", address.domain))
        if kind == "URL":
            if re.search(r"\s|\\", value):
                return False
            url = urlsplit(value)
            return url.scheme in {"http", "https", "ftp"} and bool(url.hostname) and url.port != 0
        return ipaddress.ip_address(value).version == (4 if kind == "IPv4" else 6)
    except (ValueError, MessageError):
        return False


def format_matches(col, dtype, field, kind, settings):
    if (kind == "Date" and dtype == pl.Date or kind == "Datetime" and dtype.base_type() == pl.Datetime
            or kind == "Boolean" and dtype == pl.Boolean):
        return pl.lit(True)
    if kind == "Boolean" and dtype.is_integer():
        return col.is_in([0, 1])
    if dtype.base_type() not in {pl.String, pl.Categorical, pl.Enum}:
        return pl.lit(False)
    text = col.cast(pl.String)
    if kind == "Boolean":
        return text.str.strip_chars().str.to_lowercase().is_in(
            [*settings["boolean_true"], *settings["boolean_false"], "0", "1"]
        )
    if kind in {"Date", "Datetime"}:
        valid = conversion(dict(field, inferred_dtype=kind), settings).is_not_null()
        if kind == "Datetime":
            return valid | text.str.to_datetime(format="%+", strict=False, time_zone="UTC").is_not_null()
        return valid
    if kind == "UUID":
        return text.str.contains(UUID_TEXT)
    return text.map_batches(
        lambda batch: pl.Series([bool(value) and syntax_matches(value, kind) for value in batch],
                                dtype=pl.Boolean),
        return_dtype=pl.Boolean, is_elementwise=True,
    )


def scan_checks(path, fields, has_header, settings, *, type_formats=False, accuracy=True):
    frame = pl.scan_parquet(path)
    schema = frame.collect_schema()
    present, plans, counts = [], [], []
    for field in fields:
        name = field["normalized_column_name"]
        col, dtype = pl.col(name), schema[name]
        nonempty = col.is_not_null()
        if dtype.base_type() in {pl.String, pl.Categorical, pl.Enum}:
            nonempty &= col.cast(pl.String) != ""
        nonempty = nonempty.fill_null(False)
        present.append(nonempty)
        if not accuracy:
            continue
        kind = field["inferred_dtype"]
        if dtype.base_type() in {pl.Struct, pl.List, pl.Array}:
            kind = "Object" if dtype.base_type() == pl.Struct else "Array"
        checks = {}
        if kind in TYPE_CHECKS:
            checks["A1"] = (kind, type_matches(col, dtype, kind))
        if type_formats:
            if kind in {"Date", "Datetime", "Boolean"}:
                checks["A1"] = (kind, format_matches(col, dtype, field, kind, settings))
        else:
            fmt = format_kind(field, has_header, kind)
            if fmt:
                checks["A2"] = (fmt, format_matches(col, dtype, field, fmt, settings))
        for code, (expected, valid) in checks.items():
            index = len(plans)
            plans.append((code, name, expected))
            counts.extend([
                nonempty.sum().alias(f"checked{index}"),
                (nonempty & valid.fill_null(False)).sum().alias(f"passed{index}"),
            ])
    totals = frame.select(
        pl.all_horizontal(present).sum().alias("complete_rows"),
        pl.any_horizontal(present).sum().alias("structural_rows"),
        *counts,
    ).collect(engine="streaming").row(0, named=True)
    evidence = {"A1": [], "A2": []}
    for index, (code, name, expected) in enumerate(plans):
        evidence[code].append({"column": name, "expected": expected, "checked": totals[f"checked{index}"],
                               "passed": totals[f"passed{index}"]})
    return totals, evidence


def summarize(counts, dimensions=DIMENSIONS):
    """Reallocate within each dimension, then across applicable dimensions."""
    active_dimensions = sum(weight for weight, items in dimensions.values()
                            if any(counts[item]["checked"] for item in items))
    criteria = []
    earned = 0.0
    for dimension, (weight, items) in dimensions.items():
        applicable = sum(bool(counts[item]["checked"]) for item in items)
        for code, name in items.items():
            evidence = counts[code]
            checked = evidence["checked"]
            score = 100 * evidence["passed"] / checked if checked else None
            effective = 100 * weight / active_dimensions / applicable if checked else 0
            points = effective * evidence["passed"] / checked if checked else None
            earned += points or 0
            criteria.append({
                "id": code, "criterion_name": name, "dimension": dimension, "dts3_dimension_weight": weight,
                "weight": effective, "score": score, "weighted_score": points,
                "evaluation_status": "EVALUATED" if checked else "NOT_APPLICABLE", **evidence,
            })
    evaluated = sum(bool(item["checked"]) for item in criteria)
    return {
        "score": round(earned, 6) if evaluated else None,
        "evaluation_status": "EVALUATED" if evaluated else "NOT_APPLICABLE",
        "automatic_coverage": 100 if evaluated else None,
        "evaluated_criteria": evaluated, "configured_criteria": len(criteria),
        "criteria": criteria,
    }


def dataset_counts(path, profile, layer, settings, *, type_formats=False, accuracy=True):
    fields, rows = profile["schema"], profile["row_count"]
    quality = profile["quality"]
    has_header = layer == "silver" or profile["file"].get("has_header") is not False
    counts, evidence = scan_checks(path, fields, has_header, settings, type_formats=type_formats, accuracy=accuracy)
    columns = len(fields)
    missing = quality["null_count"]["value"] + quality["empty_string_count"]["value"]
    populated = sum(
        field["null_count"] + quality["columns"][field["normalized_column_name"]]["empty_string_count"]["value"] < rows
        for field in fields
    )
    header_key = "original_column_name" if layer == "bronze" else "normalized_column_name"
    headers = [field[header_key] for field in fields] if has_header else []
    frequencies = Counter(headers)
    valid_headers = sum(bool(header.strip()) and frequencies[header] == 1 for header in headers)
    metrics = {
        "CP1": {"passed": rows * columns - missing, "checked": rows * columns, "source": "profile.cell_counts"},
        "CP2": {"passed": counts["complete_rows"], "checked": rows, "source": "scan.complete_rows"},
        "CP3": {"passed": populated, "checked": columns if rows else 0, "source": "profile.column_counts"},
        "CS1": {"passed": rows - quality["duplicate_row_count"]["value"], "checked": rows,
                "source": "profile.exact_duplicate_rows"},
        "CS2": {"passed": counts["structural_rows"], "checked": rows, "source": "staging.fixed_width_and_scan"},
        "CS3": {"passed": valid_headers, "checked": len(headers), "source": "schema.headers"},
    }
    for code, checks in evidence.items():
        metrics[code] = {"passed": sum(item["passed"] for item in checks),
                         "checked": sum(item["checked"] for item in checks),
                         "source": "scan.schema_and_values", "columns": checks}
    return metrics
