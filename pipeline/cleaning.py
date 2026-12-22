"""Execute the declarative cleaning rules and retain original row identities."""

import math

import numpy as np
import polars as pl

from .schema_detection import NUMERIC, conversion


def marker_mask(text, parameters):
    normalized = text.str.strip_chars() if parameters.get("trim", True) else text
    markers = [str(item).lower() for item in parameters.get("markers", [])]
    return normalized.str.to_lowercase().is_in(markers).fill_null(False)


def safe_expression(frame, field, settings):
    name = field["normalized_column_name"]
    kind = field["inferred_dtype"]
    original = pl.col(name)
    if frame.collect_schema()[name] != pl.String:
        return original, pl.lit(False), True
    scale = 0
    if kind == "Decimal":
        text = original.str.strip_chars()
        scale, integer_width = frame.select(
            text.str.extract(r"\.([0-9]+)$", 1).str.len_chars().max().alias("scale"),
            text.str.extract(r"^[+-]?([0-9]+)", 1).str.len_chars().max().alias("integer_width"),
        ).collect(engine="streaming").row(0)
        scale = scale or 0
        if scale + (integer_width or 0) > 38:
            return original, original.is_not_null(), False
    value = conversion(field, settings, scale)
    invalid = original.is_not_null() & value.is_null()
    return value, invalid, True


def clean(frame, fields, events, config):
    for rule in sorted(config["cleaning"]["rules"], key=lambda item: item["priority"]):
        if not rule["enabled"] or rule["condition"] in {"column_names", "duplicate", "outlier"}:
            continue
        parameters = rule["parameters"]
        for field in fields:
            if field["inferred_dtype"] not in rule["applicable_types"]:
                continue
            if field["inference_confidence"] < rule["confidence_threshold"]:
                continue
            name = field["normalized_column_name"]
            source = pl.col(name)
            dtype = frame.collect_schema()[name]
            if dtype != pl.String:
                continue
            if rule["condition"] == "missing_marker":
                predicate = marker_mask(source, parameters)
                if rule["action"] == "NORMALIZE":
                    events.emit(frame, predicate, rule, "cleaning", name, kind="missing_marker")
                    frame = frame.with_columns(pl.when(predicate).then(None).otherwise(source).alias(name))
                else:
                    events.emit(frame, predicate, rule, "cleaning", name)
            elif rule["condition"] == "inferred_type":
                if field["semantic_type"] in {"Identifier", "Postal Code", "Phone Number"}:
                    continue
                candidate, invalid, supported = safe_expression(frame, field, config["inference"])
                has_invalid, has_values = frame.select(invalid.any().alias("has_invalid"), source.is_not_null().any().alias("has_values")).collect(
                    engine="streaming").row(0)
                if has_invalid:
                    events.emit(frame, invalid, rule, "cleaning", name,
                                action=rule["action"] if rule["action"] in {"FLAG", "KEEP", "QUARANTINE"} else "KEEP",
                                kind="cast_failed")
                elif supported and has_values and rule["action"] == "CAST":
                    events.emit(frame, source.is_not_null(), rule, "cleaning", name, kind="cast_verified")
                    frame = frame.with_columns(candidate.alias(name))
            else:
                raise ValueError(f"Unknown cleaning condition: {rule['condition']}")
    return frame


def outlier_bounds(sample, fields, rule):
    params = rule["parameters"]
    method = params["method"]
    bounds = {}
    for field in fields:
        if field["inferred_dtype"] not in rule["applicable_types"] or field["inferred_dtype"] not in NUMERIC:
            continue
        if field["semantic_type"] in {"Identifier", "Postal Code", "Phone Number"}:
            continue
        if field["inference_confidence"] < rule["confidence_threshold"]:
            continue
        name = field["normalized_column_name"]
        values = sample[name].cast(pl.Float64, strict=False).drop_nulls().to_numpy()
        values = values[np.isfinite(values)]
        if method == "domain":
            bounds[name] = (params.get("min", -math.inf), params.get("max", math.inf))
            continue
        if len(values) < params.get("min_values", 8):
            continue
        if method == "iqr":
            q1, q3 = np.quantile(values, [0.25, 0.75])
            spread = params.get("factor", 1.5) * (q3 - q1)
            bounds[name] = (q1 - spread, q3 + spread)
            continue
        if method == "z_score":
            center, spread = np.mean(values), np.std(values)
        elif method == "modified_z_score":
            center = np.median(values)
            spread = np.median(np.abs(values - center)) / 0.6744897501960817
        else:
            raise ValueError(f"Unknown outlier method: {method}")
        if spread > 0:
            span = params.get("factor", 3.5) * spread
            bounds[name] = (center - span, center + span)
    return bounds

