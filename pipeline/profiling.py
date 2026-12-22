"""Profile both layers with the same definitions and explicit metric status."""

import math

from .inputs import ROW_ID
from .storage import scan, sql_name, sql_string

NUMERIC = {"Integer", "Float", "Decimal"}


def metric(value=None, status="exact"):
    if isinstance(value, float) and not math.isfinite(value):
        value = None
    return {"value": value, "status": status if value is not None else
            (status if status in {"not_applicable", "error"} else "insufficient_information")}


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def duplicate_candidates(source, keys):
    projection = ", ".join(keys)
    hashed = f"hash({projection})"
    qualified = ", ".join(f"data.{key}" for key in keys)
    return (
        f"WITH repeated AS MATERIALIZED (SELECT {hashed} AS row_hash "
        f"FROM {source} GROUP BY 1 HAVING count(*)>1), "
        f"candidates AS (SELECT data.* FROM {source} data SEMI JOIN repeated "
        f"ON hash({qualified})=repeated.row_hash) "
    )


def profile(db, path, fields, sample, config):
    source = scan(path)
    rows = db.execute(f"SELECT count(*) FROM {source}").fetchall()[0][0]
    names = [field["normalized_column_name"] for field in fields]
    keys = list(map(sql_name, names))
    group_by = ", ".join(keys)
    duplicate_count = db.execute(
        f"{duplicate_candidates(source, keys)} "
        f"SELECT coalesce(sum(n-1),0) FROM (SELECT count(*) n FROM candidates GROUP BY {group_by})"
    ).fetchall()[0][0]
    if rows == 0:
        duplicate_count = 0
    total_null, total_empty, total_whitespace, total_markers = 0, 0, 0, 0
    counts = {}
    missing_rules = [rule for rule in config["cleaning"]["rules"]
                     if rule.get("enabled") and rule["condition"] == "missing_marker"]
    for field in fields:
        name = field["normalized_column_name"]
        col = sql_name(name)
        as_text = f"try_cast({col} AS VARCHAR)"
        spaces = f"regexp_replace({as_text}, '^\\s+|\\s+$', '', 'g')"
        checks = []
        for rule in missing_rules:
            if field["inferred_dtype"] not in rule["applicable_types"]:
                continue
            params = rule["parameters"]
            markers = ", ".join(sql_string(str(value).lower()) for value in params.get("markers", []))
            if markers:
                text = spaces if params.get("trim", True) else as_text
                checks.append(f"lower({text}) IN ({markers})")
        missing_marker = " OR ".join(checks) or "FALSE"
        distinct, nulls, empty, whitespace, marker_count = db.execute(
            f"SELECT count(DISTINCT {col}), count(*)-count({col}), "
            f"count(*) FILTER ({as_text}=''), count(*) FILTER ({spaces}='' AND {as_text}<>''), "
            f"count(*) FILTER (({missing_marker}) AND {spaces}<>'') FROM {source}"
        ).fetchall()[0]
        total_null += nulls
        total_empty += empty
        total_whitespace += whitespace
        total_markers += marker_count
        counts[name] = {"empty_string_count": metric(empty), "whitespace_only_count": metric(whitespace),
                        "missing_marker_count": metric(marker_count),
                        "missing_count": metric(nulls + empty + whitespace + marker_count),
                        "missing_ratio": metric(ratio(nulls + empty + whitespace + marker_count, rows))}
        field.update({"nullable": bool(nulls), "unique_count": distinct, "null_count": nulls,
                      "distinct_ratio": ratio(distinct, rows),
                      "candidate_primary_key": bool(rows and distinct == rows and not (empty or whitespace or marker_count)),
                      "candidate_foreign_key": []})

    sample_count = sample.height
    status = "exact" if sample_count == rows else "sample_estimate"
    sample_db = sample.drop(ROW_ID).to_arrow()
    db.register("profile_sample", sample_db)
    stats = {}
    try:
        for field in fields:
            name = field["normalized_column_name"]
            col = sql_name(name)
            text = f"try_cast({col} AS VARCHAR)"
            string_stats = field["staged_dtype"] in {"String", "Categorical"}
            numeric = field["inferred_dtype"] in NUMERIC and field["semantic_type"] not in {"Identifier", "Postal Code"}
            number = f"try_cast({col} AS DOUBLE)"
            numeric_metrics = ["min", "max", "mean", "median", "standard_deviation", "variance",
                               "quantile_25", "quantile_75", "iqr", "skewness", "kurtosis"]
            length_metrics = ["minimum_length", "maximum_length", "average_length"]
            result = {key: metric(status="not_applicable") for key in numeric_metrics + length_metrics}
            try:
                if numeric:
                    values = db.execute(
                        f"SELECT min(v),max(v),avg(v),median(v),stddev_samp(v),var_samp(v),"
                        f"quantile_cont(v,.25),quantile_cont(v,.75),quantile_cont(v,.75)-quantile_cont(v,.25),"
                        f"skewness(v),kurtosis(v) FROM (SELECT {number} v FROM profile_sample) "
                        f"WHERE isfinite(v)"
                    ).fetchall()[0]
                    result.update({key: metric(value, status) for key, value in zip(numeric_metrics, values)})
                if string_stats:
                    lengths = db.execute(
                        f"SELECT min(length({text})),max(length({text})),avg(length({text})) FROM profile_sample"
                    ).fetchall()[0]
                    result.update({key: metric(value, status) for key, value in zip(length_metrics, lengths)})
                frequent = db.execute(
                    f"SELECT {text} as value,count(*) as frequency FROM profile_sample WHERE {col} IS NOT NULL "
                    f"GROUP BY 1 ORDER BY frequency DESC,value LIMIT ?", [config["limits"]["frequency_limit"]]
                ).fetchall()
                # Frequency counts remain useful without exposing the most common personal values.
                private = field["semantic_type"] in {
                    "Full Name", "Email", "Phone Number", "Address", "Date of Birth", "Identifier", "Free Text",
                    "Postal Code", "URL", "Unknown"
                }
                result["mode"] = metric(frequent[0][0], status) if frequent and not private else metric()
                result["value_frequency"] = metric(
                    [{"count": count, **({} if private else {"value": value})} for value, count in frequent], status
                )
            except Exception:
                result = {key: metric(status="error") for key in
                          numeric_metrics + length_metrics + ["mode", "value_frequency"]}
            stats[name] = result
    finally:
        db.unregister("profile_sample")
    cells = rows * len(fields)
    missing = total_null + total_empty + total_whitespace + total_markers
    quality = {
        "total_cells": metric(cells), "null_count": metric(total_null), "null_ratio": metric(ratio(total_null, cells)),
        "empty_string_count": metric(total_empty), "whitespace_only_count": metric(total_whitespace),
        "missing_marker_count": metric(total_markers), "missing_count": metric(missing),
        "missing_ratio": metric(ratio(missing, cells)), "duplicate_row_count": metric(duplicate_count),
        "duplicate_row_ratio": metric(ratio(duplicate_count, rows)),
        "distinct_count": metric(rows - duplicate_count), "distinct_ratio": metric(ratio(rows - duplicate_count, rows)),
        "columns": counts,
    }
    return {"row_count": rows, "column_count": len(fields), "column_names": names, "schema": fields,
            "data_types": {field["normalized_column_name"]: field["staged_dtype"] for field in fields},
            "inferred_types": {field["normalized_column_name"]: field["inferred_dtype"] for field in fields},
            "semantic_types": {field["normalized_column_name"]: field["semantic_type"] for field in fields},
            "candidate_keys": [field["normalized_column_name"] for field in fields if field["candidate_primary_key"]],
            "quality": quality, "statistics": stats,
            "sampling": {"method": "deterministic_stride", "sample_rows": sample_count, "population": rows}}

