"""Infer logical types from samples and produce expressions for full validation."""

import re
from collections import Counter
from datetime import date, datetime, time
from decimal import Decimal

import polars as pl

NUMERIC = {"Integer", "Float", "Decimal"}
INTEGER = r"^[+-]?[0-9]+$"
DECIMAL = r"^[+-]?(?:[0-9]+\.[0-9]+|\.[0-9]+)$"
FLOAT = r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)[eE][+-]?[0-9]+$"
LEADING_ZERO = r"^[+-]?0[0-9]+(?:$|[.eE])"


def classify(value, settings):
    if not isinstance(value, str):
        if isinstance(value, bool):
            return "Boolean"
        if isinstance(value, datetime):
            return "Datetime"
        if isinstance(value, date):
            return "Date"
        if isinstance(value, time):
            return "Time"
        if isinstance(value, Decimal):
            return "Decimal"
        if isinstance(value, int):
            return "Integer"
        if isinstance(value, float):
            return "Float"
        return "Unknown"
    value = value.strip()
    if value.lower() in settings["boolean_true"] + settings["boolean_false"]:
        return "Boolean"
    if re.match(LEADING_ZERO, value):
        return "String"
    for pattern, dtype in [(INTEGER, "Integer"), (DECIMAL, "Decimal"), (FLOAT, "Float")]:
        if re.fullmatch(pattern, value):
            return dtype
    if re.fullmatch(r"\d{4}-\d\d-\d\d|\d\d?/\d\d?/\d{4}", value):
        return "Date"
    if re.match(r"^\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d", value):
        return "Datetime"
    if re.fullmatch(r"\d\d:\d\d:\d\d(?:\.\d{1,9})?", value):
        return "Time"
    return "String"


def infer_column(values, settings):
    useful = [value for value in values if value is not None and
              (not isinstance(value, str) or value.strip())]
    if not useful:
        return "Unknown", 0, {}
    counts = Counter(classify(value, settings) for value in useful)
    leading_zero = sum(isinstance(value, str) and bool(re.match(LEADING_ZERO, value.strip()))
                       for value in useful)
    numeric = sum(counts[kind] for kind in NUMERIC)
    if leading_zero and numeric + leading_zero == len(useful):
        return "String", 1, {"leading_zero_count": leading_zero}
    if numeric:
        choice = next(kind for kind in ("Float", "Decimal", "Integer") if counts[kind])
        confidence = numeric / len(useful)
    else:
        choice, count = counts.most_common(1)[0]
        confidence = count / len(useful)
    if confidence < settings["type_confidence"]:
        return "Mixed", confidence, {"sample_type_counts": dict(counts)}
    if choice == "String":
        distinct = len(set(useful))
        if distinct <= settings["categorical_max"] and distinct / len(useful) <= settings["categorical_ratio"]:
            choice = "Categorical"
    return choice, confidence, {"sample_type_counts": dict(counts)}


def sample_frame(frame, maximum, rows):
    stride = max(1, (rows + maximum - 1) // maximum)
    return frame.filter((pl.col("__dts_row_id") - 1) % stride == 0).head(maximum).collect(engine="streaming")


def infer_schema(frame, columns, sample, settings):
    schema = frame.collect_schema()
    result = []
    for column in columns:
        name = column["normalized_column_name"]
        dtype, confidence, evidence = infer_column(sample[name].to_list(), settings)
        native = schema[name]
        if native.is_integer():
            dtype, confidence = "Integer", 1.0
        elif native.is_float():
            dtype, confidence = "Float", 1.0
        elif native.is_decimal():
            dtype, confidence = "Decimal", 1.0
        elif native == pl.Date:
            dtype, confidence = "Date", 1.0
        elif native.base_type() == pl.Datetime:
            dtype, confidence = "Datetime", 1.0
        elif native == pl.Boolean:
            dtype, confidence = "Boolean", 1.0
        elif native == pl.Time:
            dtype, confidence = "Time", 1.0
        result.append(dict(column, staged_dtype=str(native), inferred_dtype=dtype,
                           inference_confidence=confidence, inference_evidence=evidence))
    return result


def conversion(field, settings, scale=0):
    name = field["normalized_column_name"]
    kind = field["inferred_dtype"]
    original = pl.col(name)
    text = original.cast(pl.String, strict=False).str.strip_chars()
    if kind == "Integer":
        return pl.when(~text.str.contains(LEADING_ZERO)).then(text.cast(pl.Int64, strict=False))
    if kind == "Float":
        value = text.cast(pl.Float64, strict=False)
        # Long mantissas and integers beyond exact Float64 representation stay as text.
        digits = text.str.extract(r"^[+-]?([0-9.]+)", 1).str.replace_all(r"\.", "").str.len_chars()
        return pl.when(value.is_finite() & (digits <= 15) & ~text.str.contains(LEADING_ZERO)).then(value)
    if kind == "Decimal":
        plain = text.str.contains(r"^[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)$")
        return pl.when(plain & ~text.str.contains(LEADING_ZERO)).then(
            text.cast(pl.Decimal(38, scale), strict=False))
    if kind == "Boolean":
        lower = text.str.to_lowercase()
        return pl.when(lower.is_in(settings["boolean_true"])).then(True).when(
            lower.is_in(settings["boolean_false"])).then(False).otherwise(None)
    if kind in {"Date", "Datetime"}:
        formats = settings["date_formats" if kind == "Date" else "datetime_formats"]
        target = pl.Date if kind == "Date" else pl.Datetime("ns")
        candidates = [text.str.strptime(target, format=fmt, strict=False) for fmt in formats]
        if not candidates:
            return pl.lit(None, dtype=target)
        selected = pl.coalesce(candidates)
        ambiguous = pl.any_horizontal([item.is_not_null() & (item != selected) for item in candidates])
        return pl.when(~ambiguous).then(selected)
    if kind == "Time":
        return text.str.strptime(pl.Time, format="%H:%M:%S%.f", strict=False)
    return original

