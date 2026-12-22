"""Collect metadata observations and full-scan evidence from a read-only snapshot."""

from collections import Counter
import math
import re
import unicodedata

import polars as pl

from .metadata_adapter import adapt, date_value

DOC_FIELDS = {
    "title", "description", "source_name", "source_url", "publisher", "owner_name", "owner_contact",
    "responsible_organization", "licenses", "data_dictionary", "documented_schema", "usage_example",
    "sources", "homepage", "scheme", "descriptor.path", "persistent_identifier", "documented_missing_values",
}
COLUMN_DOCS = {"title": "field_title", "description": "column_description", "example": "field_example",
               "rdfType": "rdf_type"}
TYPES = {"Integer", "Float", "Decimal", "String", "Categorical", "Date", "Datetime", "Time", "Boolean",
         "Object", "Array"}
INTEGER = r"^[+-]?[0-9]+$"
NUMBER = r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?$"
MEDIA = {"csv": "text/csv", "tsv": "text/tab-separated-values", "json": "application/json",
         "ndjson": "application/x-ndjson", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         "xls": "application/vnd.ms-excel", "parquet": "application/vnd.apache.parquet"}


def registered_evidence(config, profile, table_name):
    file = profile["file"]
    registry = config.get("evidence", {}).get("datasets", {})
    entry = registry.get(file.get("component_file_hash") or file.get("file_hash")) or registry.get(file.get("file_hash"))
    if not isinstance(entry, dict) or not isinstance(entry.get("source"), str) or not entry["source"].strip():
        return {}
    tables = entry.get("tables", {})
    if tables and table_name not in tables:
        return {}
    return {**entry, **tables.get(table_name, {})}


def matches_type(col, text, dtype, kind, inference):
    if kind in {"String", "Categorical"}:
        return pl.lit(dtype.base_type() in {pl.String, pl.Categorical, pl.Enum})
    if kind == "Object" or kind == "Array":
        return pl.lit(dtype.base_type() in ({pl.Struct} if kind == "Object" else {pl.List, pl.Array}))
    if kind == "Integer" and dtype.is_integer():
        return pl.lit(True)
    if kind in {"Integer", "Float", "Decimal"}:
        pattern = INTEGER if kind == "Integer" else NUMBER
        return (text.str.contains(pattern) & text.cast(pl.Float64, strict=False).is_finite()
                if kind == "Float" else text.str.contains(pattern))
    if kind == "Boolean":
        return text.str.to_lowercase().is_in([*inference["boolean_true"], *inference["boolean_false"], "0", "1"])
    if kind == "Date" and dtype == pl.Date or kind == "Datetime" and dtype.base_type() == pl.Datetime:
        return pl.lit(True)
    if kind == "Time":
        return pl.lit(True) if dtype == pl.Time else text.str.strptime(pl.Time, "%H:%M:%S%.f", strict=False).is_not_null()
    if kind in {"Date", "Datetime"}:
        target = pl.Date if kind == "Date" else pl.Datetime("us")
        formats = inference["date_formats" if kind == "Date" else "datetime_formats"]
        checks = [text.str.strptime(target, fmt, strict=False) for fmt in formats]
        if kind == "Datetime":
            checks.append(text.str.to_datetime(format="%+", strict=False, time_unit="us", time_zone="UTC")
                          .dt.replace_time_zone(None))
        if checks:
            candidate = pl.coalesce(checks)
            return candidate.is_not_null() & ~pl.any_horizontal(
                [(other.is_not_null() & (other != candidate)).fill_null(False) for other in checks])
    return pl.lit(False)


def format_check(text, fmt, settings):
    if fmt == "date":
        return text.str.strptime(pl.Date, settings["formats"][fmt], strict=False).is_not_null()
    if fmt == "datetime":
        return text.str.strptime(pl.Datetime("us"), settings["formats"][fmt], strict=False).is_not_null()
    pattern = settings["formats"].get(fmt)
    return text.str.contains(pattern) if pattern else None


def valid_headers(fields, layer, settings, has_header):
    if not has_header:
        return 0, 0
    key = "original_column_name" if layer == "bronze" else "normalized_column_name"
    values = [field[key].strip() for field in fields]
    counts = Counter(values)
    good = sum(bool(value) and counts[value] == 1 and not any(unicodedata.category(c) == "Cc" for c in value)
               and not (settings["reject_placeholders"] and re.fullmatch(settings["placeholder_pattern"],
                                                                         value, re.IGNORECASE))
               for value in values)
    return good, len(values)


def scan_evidence(path, fields, evidence, inference, missing_rules, contract, settings, rule_source):
    frame = pl.scan_parquet(path)
    schema = frame.collect_schema()
    checks, specs, missing_masks, distributions = [], [], [], []
    static_checks = []
    contract_fields = contract.get("columns", {})

    def add(key, applicable, valid, column, mandatory=False):
        index = len(specs)
        checked = applicable.fill_null(False)
        checks.extend([checked.cast(pl.UInt64).sum().alias(f"n{index}"),
                       (checked & valid.fill_null(False)).cast(pl.UInt64).sum().alias(f"p{index}")])
        specs.append((key, column, mandatory))

    names = {field["normalized_column_name"] for field in fields}
    for name, spec in contract_fields.items():
        if name not in names and spec.get("required"):
            static_checks.append((name, False, spec.get("mandatory", False)))
    for field in fields:
        name, inferred = field["normalized_column_name"], field["inferred_dtype"]
        col = pl.col(name)
        dtype = schema[name]
        text = col.cast(pl.String, strict=False).str.strip_chars() if dtype.base_type() not in {
            pl.Struct, pl.List, pl.Array, pl.Binary} else None
        missing = col.is_null()
        if text is not None:
            missing |= (text == "").fill_null(False)
            for rule in missing_rules:
                if inferred in rule["applicable_types"]:
                    markers = [str(value).lower() for value in rule["parameters"].get("markers", [])]
                    candidate = text if rule["parameters"].get("trim", True) else col.cast(pl.String, strict=False)
                    missing |= candidate.str.to_lowercase().is_in(markers).fill_null(False)
        missing_masks.append(missing)
        present = ~missing
        spec = contract_fields.get(name, {})
        mandatory = spec.get("mandatory", False)
        expected = spec.get("type", inferred)
        if dtype.base_type() == pl.Struct and "type" not in spec:
            expected = "Object"
        if dtype.base_type() in {pl.List, pl.Array} and "type" not in spec:
            expected = "Array"
        if expected in TYPES:
            valid_type = matches_type(col, text, dtype, expected, inference) if text is not None else (
                pl.lit(expected == "Object" and dtype.base_type() == pl.Struct
                       or expected == "Array" and dtype.base_type() in {pl.List, pl.Array}))
            add("typed_values", present, valid_type, name)
            if "type" in spec:
                add("schema_checks", present, valid_type, name, mandatory)
        if spec.get("nullable") is False:
            add("schema_checks", col.is_not_null() | col.is_null(), present, name, mandatory)
        if spec.get("required"):
            static_checks.append((name, True, False))
        if text is None:
            continue
        fmt = spec.get("format") or {
            "Email": "email", "URL": "url", "Phone Number": "phone",
        }.get(field["semantic_type"]) or {"Date": "date", "Datetime": "datetime"}.get(expected)
        header = re.sub(r"[^a-z0-9]+", "_", name.casefold())
        if fmt is None and header in settings["formats"]:
            fmt = header
        if fmt:
            predicate = format_check(text, fmt, settings)
            if predicate is not None:
                add("format_checks", present, predicate, name, bool(spec.get("format") and mandatory))
        number = text.cast(pl.Float64, strict=False)
        for key, check in [("min", "declared_minimum"), ("max", "declared_maximum")]:
            if key in spec:
                valid = number.is_finite() & (number >= spec[key] if key == "min" else number <= spec[key])
                add(check, present, valid, name, mandatory)
                add("contract_checks", present, valid, name)
        if "precision" in spec:
            fraction = text.str.extract(r"^[+-]?[0-9]*\.([0-9]+)$", 1).str.len_chars().fill_null(0)
            plain = text.str.contains(r"^[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)$")
            valid = plain & (fraction <= spec["precision"])
            add("declared_precision", present, valid, name, mandatory)
            add("contract_checks", present, valid, name)
        if "allowed_values" in spec:
            valid = text.is_in([str(value) for value in spec["allowed_values"]])
            add("categorical_counts", present, valid, name, mandatory)
            add("contract_checks", present, valid, name)
        elif isinstance(spec.get("reference_distribution"), dict):
            distributions.append((name, text, present, spec["reference_distribution"]))
        if "regex" in spec:
            add("contract_checks", present, text.str.contains(spec["regex"]), name, mandatory)
        other = spec.get("not_before")
        if other in names:
            left = text.str.strptime(pl.Date, "%Y-%m-%d", strict=False)
            right = pl.col(other).cast(pl.String, strict=False).str.strptime(pl.Date, "%Y-%m-%d", strict=False)
            add("contract_checks", present & pl.col(other).is_not_null(), left >= right, name, mandatory)
        if spec.get("unique") is True:
            index = len(specs)
            checks.extend([present.cast(pl.UInt64).sum().alias(f"n{index}"),
                           col.filter(present).n_unique().cast(pl.UInt64).alias(f"p{index}")])
            specs.append(("declared_unique", name, mandatory))

    total = frame.select(
        pl.all_horizontal(missing_masks).cast(pl.UInt64).sum().alias("empty"), *checks,
    ).collect(engine="streaming").row(0, named=True)
    evidence.count("empty_rows", total["empty"], evidence.value("row_count"), source="snapshot.full_scan")
    totals, violations = {}, []
    if static_checks:
        totals["schema_checks"] = [sum(passed for _, passed, _ in static_checks), len(static_checks)]
        violations.extend(("schema_checks", name, evidence.value("row_count"))
                          for name, passed, mandatory in static_checks if mandatory and not passed)
    for index, (key, column, mandatory) in enumerate(specs):
        n, p = total[f"n{index}"], total[f"p{index}"]
        count = totals.setdefault(key, [0, 0])
        count[0] += p
        count[1] += n
        if mandatory and p < n:
            violations.append((key, column, n - p))
    for key, (p, n) in totals.items():
        evidence.count(key, p, n, source=rule_source,
                       type_basis="declared_where_available" if contract_fields else "inferred_technical",
                       basis="conditional")
    if "categorical_counts" in totals:
        p, n = totals["categorical_counts"]
        evidence.count("categorical_distribution", p, n, source=rule_source, basis="conditional")
    elif distributions:
        distances = []
        for _, text, present, reference in distributions:
            if not all(isinstance(v, (float, int)) and v >= 0 for v in reference.values()) or not math.isclose(
                    sum(reference.values()), 1, abs_tol=1e-8):
                continue
            grouped = frame.filter(present).group_by(text.alias("category")).len().collect(engine="streaming")
            n = grouped["len"].sum()
            if n:
                observed = {key: count / n for key, count in grouped.iter_rows()}
                distance = sum(abs(observed.get(key, 0) - reference.get(key, 0))
                               for key in observed.keys() | reference.keys()) / 2
                distances.append((n, distance))
        if distances:
            n = sum(count for count, _ in distances)
            weighted = sum(count * distance for count, distance in distances)
            evidence.count("categorical_distribution", n - weighted, n, source="snapshot.full_scan+reference_distribution", basis="conditional")
    return violations


def primary_key_evidence(path, evidence, contract, settings):
    declared = contract.get("primary_key")
    confirmed = evidence.value("primary_key") or {}
    keys = declared or confirmed.get("columns")
    if isinstance(keys, str):
        keys = [keys]
    if not isinstance(keys, list) or not keys:
        return
    frame = pl.scan_parquet(path)
    schema = frame.collect_schema()
    if any(name not in schema for name in keys):
        return
    fields = contract.get("columns", {})
    predicates, formats = [], []
    for name in keys:
        col = pl.col(name)
        text = col.cast(pl.String, strict=False).str.strip_chars()
        predicates.append(col.is_null() | (text == "").fill_null(False))
        fmt = fields.get(name, {}).get("format")
        predicate = format_check(text, fmt, settings) if fmt else None
        if predicate is not None:
            formats.append(predicate.fill_null(False))
    missing = pl.any_horizontal(predicates)
    duplicate = pl.len().over(keys) > 1
    wrong_format = ~pl.all_horizontal(formats) if formats else pl.lit(False)
    missing_n, duplicate_n, format_n, rows = frame.select(
        missing.cast(pl.UInt64).sum().alias("nulls"),
        (~missing & duplicate).cast(pl.UInt64).sum().alias("duplicates"),
        (~missing & ~duplicate & wrong_format).cast(pl.UInt64).sum().alias("format"),
        pl.len().alias("rows"),
    ).collect(engine="streaming").row(0)
    evidence.count("primary_key", rows - missing_n - duplicate_n - format_n, rows,
                   source="snapshot.full_scan+confirmed_key", columns=keys, null_rows=missing_n,
                   duplicate_rows=duplicate_n, format_rows=format_n)


def collect(path, profile, config, mapping, thresholds, ctx, entry):
    evidence = adapt(profile, mapping, ctx["snapshot_id"], ctx["table_id"])
    file, fields = profile["file"], profile["schema"]
    rows, width = profile["row_count"], profile["column_count"]
    evidence.count("cell_missing", evidence.value("missing_count"), rows * width, path="quality.missing_count")
    quality = profile["quality"]
    columns = [quality["columns"].get(field["normalized_column_name"], {}).get("missing_count", {}).get("value")
               for field in fields]
    evidence.count("column_missing", sum(columns) if all(value is not None for value in columns) else None,
                   rows * width, path="quality.columns[].missing_count")
    evidence.count("duplicate_rows", evidence.value("duplicate_count"), rows, path="quality.duplicate_row_count")
    evidence.count("invalid_cells", evidence.value("invalid_count"), rows * width, path="quality.invalid_count")
    evidence.count("structural_rows", 0, rows, source="snapshot.format_reader:entire_accepted_table")
    has_header = ctx["snapshot"] == "silver" or file.get("has_header") is not False
    valid, count = valid_headers(fields, ctx["snapshot"], thresholds["column_names"], has_header)
    if has_header:
        evidence.count("valid_headers", valid, count, path="schema.column_names")
    else:
        evidence.put("valid_headers", state="NOT_APPLICABLE", reason="Tệp nguồn không có dòng tiêu đề.")
    evidence.count("recognized_types", sum(field["inferred_dtype"] in TYPES for field in fields), width,
                   path="schema.inferred_dtype", basis="conditional")
    evidence.count("semantic_labels", sum(field["semantic_type"] not in (None, "Unknown", "") for field in fields),
                   width, path="schema.semantic_type", basis="conditional")
    labels = [field["normalized_column_name"] for field in fields
              if field["semantic_type"] in thresholds["sensitive_semantics"]]
    if labels:
        evidence.put("sensitive_data_identification", True, original=labels, path="schema.semantic_type",
                     method="semantic_detection", estimated=True)
    fmt = evidence.value("file_format")
    evidence.put("file_format", True if fmt else None, original=fmt, path="file.file_format",
                 source="snapshot.format_reader")
    evidence.put("media_type", MEDIA.get(fmt), original=fmt, path="file.file_format", method="format_to_mime")
    encoding = evidence.value("file_encoding")
    if encoding:
        evidence.count("decoded_units", rows, rows, path="file.encoding", source="snapshot.full_text_read")
    elif fmt in {"parquet", "xlsx", "xls"}:
        evidence.put("decoded_units", state="NOT_APPLICABLE", reason="Định dạng không dùng codec văn bản cấp tệp.")
    evidence.put("file_size_bytes", evidence.value("size_bytes"), path="file.file_size")
    evidence.put("sha256", evidence.value("checksum"), path="file.file_hash", source="pipeline.sha256")
    evidence.put("original_filename", ctx.get("source_name"), path="bronze.file.table_origin")
    evidence.put("schema", [{"name": field["normalized_column_name"], "type": field["inferred_dtype"]}
                            for field in fields], method="profile_schema")
    for key, value in ctx.get("lineage", {}).items():
        evidence.put(key, value, source="pipeline.lineage")
    for key, value in ctx.get("confirmed_checks", {}).items():
        evidence.put(key, value, source="pipeline.confirmed_validation", method="counts")
    declarations = entry.get("metadata", {})
    complete = set(entry.get("complete_metadata", []))
    source = entry.get("source", "evidence_registry")
    for key in DOC_FIELDS:
        value = declarations.get(key)
        if value is not None or key in complete:
            declared_source = entry.get("_uploaded_source") if key in entry.get("_uploaded_metadata", []) else source
            evidence.put(key, value, source=declared_source, method="declared_documentation",
                         verified_absence=key in complete and value is None)
    documented_columns = entry.get("column_metadata")
    if isinstance(documented_columns, dict):
        for key, name in COLUMN_DOCS.items():
            provided = sum(bool(documented_columns.get(field["normalized_column_name"], {}).get(key))
                           for field in fields)
            evidence.count(name, provided, width, source=source, basis="attested")
    for key, item in entry.get("verified_evidence", {}).items():
        if isinstance(item, dict) and item.get("verified") is True and item.get("reference"):
            # A separate verified observation never replaces a local measurement.
            if key not in evidence.records:
                evidence.put(key, item.get("value"), source=item["reference"], method="verified_record")
    contract = entry.get("contract", {}) if entry.get("confirmed") is True else {}
    if "expected_row_count" in contract:
        evidence.put("expected_row_count", {"actual": rows, "expected": contract["expected_row_count"]},
                     source=source, method="confirmed_contract")
    primary_key_evidence(path, evidence, contract, thresholds)
    upstream_hash = evidence.value("verified_source_checksum")
    if upstream_hash and ctx["snapshot"] == "bronze":
        evidence.put("source_checksum", {"local": evidence.value("checksum"), "expected": upstream_hash},
                     source=source, method="verified_checksum_comparison")
    elif ctx["snapshot"] == "silver":
        evidence.put("source_checksum", state="NOT_APPLICABLE", reason="Checksum nguồn chỉ so với tệp Bronze gốc.")
    temporal_evidence(path, fields, evidence, contract, config["inference"], source)
    if contract.get("use_timestamp_as_source_update") is True and contract.get("timestamp_column"):
        span = evidence.records.get("actual_time_span", {}).get("original_value")
        if evidence.value("source_updated_at") is None and isinstance(span, dict):
            evidence.put("source_updated_at", span.get("last"), source="snapshot.confirmed_business_timestamp",
                         method="declared_source_update_proxy")
    read_date = date_value(evidence.value("source_updated_at"))
    reference = date_value(ctx["reference_date"])
    if read_date is not None and reference is not None:
        age = (reference.date() - read_date.date()).days
        if age >= -thresholds["future_tolerance_days"]:
            limit = contract.get("freshness_sla_days")
            has_sla = isinstance(limit, (int, float)) and limit >= 0
            value = {"actual": max(0, age), "expected": limit} if has_sla else max(0, age)
            evidence.put("age_days", value, source=source, method="source_date_to_days", original=read_date.isoformat())
            if has_sla:
                evidence.put("delay_days", max(0, age - limit), source=source,
                             method="confirmed_sla")
        else:
            evidence.put("age_days", reason="Ngày cập nhật được xác minh nằm trong tương lai.")
    markers = [rule for rule in config["cleaning"]["rules"] if rule.get("enabled") and rule["condition"] == "missing_marker"]
    declared_columns = entry.get("_declared_columns", {})
    confirmed_columns = contract.get("columns", {})
    if confirmed_columns:
        # Prefer administrator-confirmed fields without inheriting other constraints for those fields.
        declared_columns = {key: value for key, value in declared_columns.items() if key not in confirmed_columns}
    checks_contract = {**contract, "columns": {**declared_columns, **confirmed_columns}}
    rule_sources = ["snapshot.full_scan"]
    if declared_columns:
        rule_sources.append(entry["_uploaded_source"])
    if confirmed_columns:
        rule_sources.append(source)
    violations = scan_evidence(
        path, fields, evidence, config["inference"], markers, checks_contract, thresholds, "+".join(rule_sources),
    )
    return evidence, violations


def temporal_evidence(path, fields, evidence, contract, inference, source):
    if contract.get("periodic") is False:
        for key in ("cadence", "period_gaps"):
            evidence.put(key, state="NOT_APPLICABLE", source=source,
                         reason="Hợp đồng xác nhận dataset không có chu kỳ.")
    declared = contract.get("timestamp_column")
    candidates = [field["normalized_column_name"] for field in fields
                  if field["inferred_dtype"] in {"Date", "Datetime"}]
    name = declared if declared in {field["normalized_column_name"] for field in fields} else (
        candidates[0] if len(candidates) == 1 else None)
    if not name:
        return
    frame = pl.scan_parquet(path)
    dtype = frame.collect_schema()[name]
    col = pl.col(name)
    if dtype.base_type() == pl.Datetime:
        parsed = col.dt.date()
    elif dtype == pl.Date:
        parsed = col
    else:
        text = col.cast(pl.String, strict=False).str.strip_chars()
        parsed = pl.coalesce([text.str.strptime(pl.Date, fmt, strict=False) for fmt in inference["date_formats"]]
                             + [text.str.to_datetime("%+", strict=False, time_zone="UTC").dt.date()]
                             + [text.str.strptime(pl.Datetime("us"), fmt, strict=False).dt.date()
                                for fmt in inference["datetime_formats"]])
    cadence = contract.get("frequency_days")
    if contract.get("periodic") is False:
        cadence = None
    valid = frame.select(parsed.alias("date")).filter(pl.col("date").is_not_null())
    if declared and isinstance(cadence, int) and cadence > 0:
        dates = valid.unique().sort("date").collect(engine="streaming")["date"].to_list()
        if not dates:
            return
        earliest, latest = dates[0], dates[-1]
        observed = {(date - earliest).days // cadence for date in dates}
        expected = (latest - earliest).days // cadence + 1
        evidence.count("period_gaps", expected - len(observed), expected, source=source, basis="conditional")
        gaps = [(right - left).days for left, right in zip(dates, dates[1:])]
        if gaps:
            evidence.count("cadence", sum(gap == cadence for gap in gaps), len(gaps), source=source, basis="conditional")
    else:
        earliest, latest = valid.select(pl.col("date").min().alias("first"),
                                        pl.col("date").max().alias("last")).collect(engine="streaming").row(0)
        if earliest is not None and earliest != latest:
            gaps = valid.unique().sort("date").select(pl.col("date").diff().dt.total_days().alias("gap")).drop_nulls()
            common = gaps.group_by("gap").len().sort(["len", "gap"], descending=[True, False]).head(1)
            observed = common.collect(engine="streaming").row(0, named=True)
            evidence.put("observed_frequency_days", observed, source="snapshot.full_temporal_scan",
                         method="most_frequent_interval", estimated=True)
    if earliest is not None:
        span = (latest - earliest).days
        evidence.put("actual_time_span", span, source="snapshot.full_temporal_scan", method="range_days",
                     original={"column": name, "first": earliest.isoformat(), "last": latest.isoformat()},
                     estimated=not bool(declared))
