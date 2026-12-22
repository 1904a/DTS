"""Validate structure, missing values, domain rules, and confirmed constraints."""

from math import isfinite

import polars as pl

from .cleaning import marker_mask, outlier_bounds, safe_expression
from .inputs import ROW_ID
from .profiling import duplicate_candidates, metric, ratio
from .storage import scan, sql_name


def enabled(config, group):
    for rule in config[group]["rules"]:
        if rule.get("enabled", True):
            yield dict(rule, version=rule.get("version", config[group]["version"]))


def audit_rule(rule, phase):
    if rule["action"] == "QUARANTINE" and phase in {"bronze", "silver"}:
        return dict(rule, action="FLAG")
    return rule


def evaluate(table, path, sample, events, phase, config):
    frame = pl.scan_parquet(path)
    fields = table["profile"]["schema"]
    columns = [field["normalized_column_name"] for field in fields]
    missing_rules = [rule for rule in enabled(config, "cleaning") if rule["condition"] == "missing_marker"]
    for rule in enabled(config, "validation"):
        condition = rule["condition"]
        if condition in {"primary_key", "foreign_key", "confirmed_business"}:
            continue
        for field in fields:
            name = field["normalized_column_name"]
            original = pl.col(name)
            if condition == "missing":
                text = original.cast(pl.String, strict=False)
                predicate = original.is_null() | (text.str.strip_chars() == "")
                for marker in missing_rules:
                    if field["inferred_dtype"] in marker["applicable_types"]:
                        predicate |= marker_mask(text, marker["parameters"])
            elif condition in {"invalid_cast", "mixed_type"}:
                inferred = field["inferred_dtype"]
                if condition == "mixed_type":
                    if inferred != "Mixed":
                        continue
                    counts = field["inference_evidence"].get("sample_type_counts", {})
                    if not counts:
                        continue
                    inferred = max(counts, key=counts.get)
                    if counts[inferred] / sum(counts.values()) < rule["parameters"]["dominant_ratio"]:
                        continue
                if inferred not in {"Date", "Datetime", "Time", "Integer", "Float", "Decimal", "Boolean"}:
                    continue
                if field["semantic_type"] in {"Identifier", "Postal Code", "Phone Number"}:
                    continue
                _, predicate, _ = safe_expression(frame, dict(field, inferred_dtype=inferred), config["inference"])
                predicate &= original.cast(pl.String, strict=False).str.strip_chars() != ""
            else:
                raise ValueError(f"Unknown validation condition: {condition}")
            kind = "invalid_date" if condition == "invalid_cast" and field["inferred_dtype"] in {"Date", "Datetime"} else condition
            events.emit(frame, predicate, audit_rule(rule, phase), phase, name, kind=kind)
    for rule in enabled(config, "domain"):
        for field in fields:
            if field["semantic_type"] != rule["semantic"] or field["semantic_confidence"] < rule["confidence_threshold"]:
                continue
            name = field["normalized_column_name"]
            value = pl.col(name).cast(pl.String, strict=False).str.strip_chars()
            params = rule["parameters"]
            condition = rule["condition"]
            if condition == "regex":
                pattern = params.get("by_table", {}).get(table["name"], params["pattern"])
                predicate = ~value.str.contains(pattern)
            elif condition in {"range", "percentage"}:
                number = value.cast(pl.Float64, strict=False)
                if condition == "percentage":
                    suffix = params.get("suffix")
                    if suffix:
                        number = value.str.strip_suffix(suffix).cast(pl.Float64, strict=False)
                predicate = number.is_null() | ~number.is_finite()
                if "min" in params:
                    predicate |= number < params["min"]
                if "max" in params:
                    predicate |= number > params["max"]
                if condition == "percentage" and suffix:
                    predicate &= value.str.ends_with(suffix)
            else:
                raise ValueError(f"Unknown domain condition: {condition}")
            events.emit(frame, value.is_not_null() & (value != "") & predicate,
                        audit_rule(rule, phase), phase, name)
    source, row = scan(path), sql_name(ROW_ID)
    bounds = {}
    for rule in enabled(config, "cleaning"):
        if rule["condition"] == "duplicate":
            keys = rule["parameters"].get("columns") or columns
            if keys == columns or set(keys).issubset(columns):
                identifiers = list(map(sql_name, keys))
                partition = ", ".join(identifiers)
                query = (
                    f"{duplicate_candidates(source, identifiers)} SELECT id,group_id FROM "
                    f"(SELECT {row} id, min({row}) OVER (PARTITION BY {partition}) group_id "
                    f"FROM candidates) WHERE id<>group_id"
                )
                events.emit_sql(query, audit_rule(rule, phase), phase, ",".join(keys) if keys != columns else None)
        elif rule["condition"] == "outlier":
            bounds = table.setdefault("outlier_bounds", {}).get(rule["rule_id"])
            if bounds is None:
                bounds = outlier_bounds(sample, fields, rule)
                table["outlier_bounds"][rule["rule_id"]] = bounds
            for column, (low, high) in bounds.items():
                value = pl.col(column).cast(pl.Float64, strict=False)
                kind = "domain_threshold" if rule["parameters"]["method"] == "domain" else "outlier"
                events.emit(frame, value.is_finite() & ((value < low) | (value > high)), rule, phase, column,
                            kind=kind)


def describe_outliers(table, config):
    details = {}
    for rule in enabled(config, "cleaning"):
        rule_id = rule["rule_id"]
        bounds = table.get("outlier_bounds", {}).get(rule_id)
        if not bounds:
            continue
        details[rule_id] = {"method": rule["parameters"]["method"], "fit_layer": "bronze",
                            "columns": {column: [float(value) if isfinite(value) else None for value in limits]
                                        for column, limits in bounds.items()}}
    return details


def configured_constraints(tables, layer, phase, config):
    lookup = {table["name"]: table for table in tables}
    lookup.update({table["id"]: table for table in tables})
    row = sql_name(ROW_ID)
    for rule in enabled(config, "validation"):
        params = rule["parameters"]
        if rule["condition"] == "primary_key":
            for table_name, keys in params.get("tables", {}).items():
                if table_name not in lookup:
                    continue
                table = lookup[table_name]
                key_list = [keys] if isinstance(keys, str) else keys
                columns = list(map(sql_name, key_list))
                if not columns:
                    raise ValueError("Confirmed key has no columns")
                partition = ", ".join(columns)
                missing = " OR ".join(f"{col} IS NULL OR trim(try_cast({col} AS VARCHAR))=''" for col in columns)
                source = scan(table[layer])
                query = (
                    f"SELECT id,group_id FROM (SELECT {row} id, min({row}) OVER (PARTITION BY {partition}) group_id, "
                    f"count(*) OVER (PARTITION BY {partition}) n, ({missing}) missing FROM {source}) "
                    f"WHERE missing OR n>1"
                )
                table["events"].emit_sql(query, audit_rule(rule, phase), phase, ",".join(key_list))
        elif rule["condition"] == "foreign_key":
            for ref in params.get("references", []):
                if ref["source_table"] not in lookup or ref["target_table"] not in lookup:
                    continue
                table, target = lookup[ref["source_table"]], lookup[ref["target_table"]]
                col, target_col = map(sql_name, [ref["source_column"], ref["target_column"]])
                query = (
                    f"SELECT a.{row} id, NULL::UBIGINT group_id FROM {scan(table[layer])} a "
                    f"WHERE a.{col} IS NOT NULL AND NOT EXISTS (SELECT 1 FROM {scan(target[layer])} b "
                    f"WHERE CAST(a.{col} AS VARCHAR)=CAST(b.{target_col} AS VARCHAR))"
                )
                table["events"].emit_sql(query, audit_rule(rule, phase), phase, ref["source_column"])
        elif rule["condition"] == "confirmed_business":
            for check in params.get("checks", []):
                table = lookup.get(check["table"])
                if table is None:
                    continue
                name = check["column"]
                source = pl.col(name).cast(pl.String, strict=False).str.strip_chars()
                predicate = pl.lit(False)
                if "not_before" in check:
                    left = source.str.strptime(pl.Date, "%Y-%m-%d", strict=False)
                    right = pl.col(check["not_before"]).cast(pl.String, strict=False).str.strptime(
                        pl.Date, "%Y-%m-%d", strict=False
                    )
                    predicate |= left.is_not_null() & right.is_not_null() & (left < right)
                value = source.cast(pl.Float64, strict=False)
                if "min" in check:
                    predicate |= value < check["min"]
                if "max" in check:
                    predicate |= value > check["max"]
                table["events"].emit(pl.scan_parquet(table[layer]), predicate,
                                     audit_rule(rule, phase), phase, name)


def add_quality(db, profile, source, filter_sql, configured_rules):
    quality = profile["quality"]
    cells = profile["row_count"] * profile["column_count"]
    conditions = {
        "inconsistent_type_count": ["invalid_cast", "invalid_date", "mixed_type"],
        "outlier_count": ["outlier"],
        "format_violation_count": ["regex", "percentage", "invalid_date"],
        "schema_violation_count": ["invalid_cast", "invalid_date"],
        "primary_key_violation_count": ["primary_key"],
        "foreign_key_violation_count": ["foreign_key"],
        "invalid_count": ["invalid_cast", "invalid_date", "mixed_type", "regex", "range", "percentage",
                          "primary_key", "foreign_key", "domain_threshold", "confirmed_business"],
    }
    from .storage import sql_string
    for name, kinds in conditions.items():
        checks = ", ".join(map(sql_string, kinds))
        applicable = bool(set(kinds).intersection(configured_rules))
        if not applicable:
            quality[name] = metric()
            continue
        count = db.execute(
            f"SELECT count(*) FROM (SELECT DISTINCT source_row_id, column_name FROM {source} "
            f"WHERE ({filter_sql}) AND error_type IN ({checks}))"
        ).fetchall()[0][0]
        quality[name] = metric(count)
    invalid = quality["invalid_count"]["value"]
    outliers = quality["outlier_count"]["value"]
    quality["invalid_ratio"] = metric(ratio(invalid, cells) if invalid is not None else None)
    quality["outlier_ratio"] = metric(ratio(outliers, cells) if outliers is not None else None)

