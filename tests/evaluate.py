"""Score the real reports against independent synthetic fixture contracts."""

import csv
import json
import re
import shutil
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from itertools import combinations
from pathlib import Path

import polars as pl
import yaml

from pipeline.orchestrator import process_dataset
from pipeline.storage import ROOT

from .generators.catalog import business_rule_fields, field_specs

CATEGORIES = (
    "missing", "exact_duplicates", "duplicate_composite_key", "invalid_type", "invalid_email", "invalid_dates",
    "invalid_phone", "invalid_timestamp", "invalid_url", "invalid_format", "outlier",
    "primary_key", "foreign_key", "business_rule",
)
CLEAN_RULES = {
    "missing_values": "missing", "whitespace_errors": "missing", "exact_duplicates": "exact_duplicates",
    "duplicate_composite_key": "duplicate_composite_key", "invalid_types": "invalid_type",
    "invalid_email": "invalid_email", "invalid_dates": "invalid_dates", "invalid_phone": "invalid_phone",
    "invalid_timestamp": "invalid_timestamp", "invalid_url": "invalid_url", "outliers": "outlier",
    "primary_key_violations": "primary_key", "foreign_key_violations": "foreign_key",
    "business_rule_violations": "business_rule", "inconsistent_formats": "invalid_format",
}


def measure(truth, observed, universe=None):
    tp, fp, fn = len(truth & observed), len(observed - truth), len(truth - observed)
    tn = len(universe - (truth | observed)) if universe is not None and (truth | observed) <= universe else None

    def divide(a, b):
        return a / b if b else None

    precision, recall = divide(tp, tp + fp), divide(tp, tp + fn)
    return {"tp": tp, "fp": fp, "tn": tn, "fn": fn, "precision": precision, "recall": recall,
            "f1": divide(2 * precision * recall, precision + recall)
            if precision is not None and recall is not None else None,
            "accuracy": divide(tp + tn, tp + tn + fp + fn) if tn is not None else None}


def confirmed_config(root, domain):
    """Predeclare ordinary input policies; synthetic outcomes are never read here."""
    root.mkdir(parents=True, exist_ok=True)
    for path in (ROOT / "configs").glob("*.yaml"):
        shutil.copyfile(path, root / path.name)
    schema = field_specs(domain)
    config_path = root / "validation_rules.yaml"
    config = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    rule = next(rule for rule in config["rules"] if rule["condition"] == "primary_key")
    rule["parameters"]["tables"] = {f"{table}.csv": fields[0].name for table, fields in schema.items()}
    rule = next(rule for rule in config["rules"] if rule["condition"] == "foreign_key")
    rule["parameters"]["references"] = [
        {"source_table": f"{table}.csv", "source_column": field.name,
         "target_table": f"{field.target}.csv", "target_column": schema[field.target][0].name}
        for table, fields in schema.items() for field in fields if field.target
    ]
    checks = []
    for table, fields in schema.items():
        column, previous, minimum, maximum = business_rule_fields(fields)
        check = {"table": f"{table}.csv", "column": column}
        if previous:
            check["not_before"] = previous
        if minimum is not None:
            check["min"] = minimum
        if maximum is not None:
            check["max"] = maximum
        checks.append(check)
    config["rules"].append({"rule_id": "confirmed_business", "condition": "confirmed_business",
                            "enabled": True, "action": "FLAG", "severity": "ERROR",
                            "parameters": {"checks": checks}})
    config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    cleaning_path = root / "cleaning_rules.yaml"
    cleaning = yaml.safe_load(cleaning_path.read_text(encoding="utf-8"))
    duplicate = next(rule for rule in cleaning["rules"] if rule["rule_id"] == "exact_duplicate")
    cleaning["rules"].append(dict(duplicate, rule_id="confirmed_composite",
                                  parameters={"columns": ["group_key", "sequence_key"]}))
    missing = next(rule for rule in cleaning["rules"] if rule["condition"] == "missing_marker")
    missing["parameters"]["markers"].append("N/A")
    cleaning_path.write_text(yaml.safe_dump(cleaning, sort_keys=False), encoding="utf-8")
    return root / "pipeline.yaml"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_fixtures(root):
    records = {}
    for path in sorted((root / "corrupted_dataset").glob("*.csv")):
        with path.open(newline="", encoding="utf-8") as stream:
            records[path.stem] = list(csv.DictReader(stream))
    schema = read_json(root / "expected_schema.json")
    return records, schema, read_json(root / "expected_relationships.json"), read_json(root / "injected_errors.json")


def duplicate_truth(records, table, keys, *, all_members=False, null_violation=False, label=None):
    lookup = defaultdict(list)
    for row_id, record in enumerate(records, 1):
        lookup[tuple(record[key] for key in keys)].append(row_id)
    return {(table, row_id, label) for values, members in lookup.items()
            for row_id in (members if null_violation and "" in values else members if all_members and len(members) > 1
                           else members[1:])}


def the_truth(records, schema, relations, events):
    expected = defaultdict(set)
    for event in events:
        category = CLEAN_RULES.get(event["error_type"])
        if not category or not event["expected_detection"] or event["source_row_id"] is None:
            continue
        if category in {"primary_key", "foreign_key", "duplicate_composite_key", "exact_duplicates"}:
            continue
        col = event["column_name"]
        if event["error_type"] == "inconsistent_formats":
            category = {"phone": "invalid_phone", "created_at": "invalid_timestamp", "url": "invalid_url"}[col]
        elif category == "invalid_type" and col == "phone":
            expected["invalid_phone"].add((event["table_name"], event["source_row_id"], col))
        expected[category].add((event["table_name"], event["source_row_id"], col))
    for table, rows in records.items():
        keys = [col["name"] for col in schema[table]["columns"]]
        pk = schema[table]["primary_key"]
        combo = schema[table]["composite_key"]
        expected["exact_duplicates"].update(duplicate_truth(rows, table, keys))
        expected["primary_key"].update(duplicate_truth(rows, table, [pk], all_members=True, null_violation=True, label=pk))
        expected["duplicate_composite_key"].update(duplicate_truth(rows, table, combo, label=",".join(combo)))
        for idx, record in enumerate(rows, 1):
            expected["missing"].update((table, idx, key) for key, value in record.items()
                                       if value is None or not value.strip() or value.strip().lower() == "n/a")
    for item in relations:
        source, target = item["source_table"], item["target_table"]
        skey, tkey = item["source_column"], item["target_column"]
        domain = {record[tkey] for record in records[target]}
        expected["foreign_key"].update((source, idx, skey) for idx, record in enumerate(records[source], 1)
                                       if record[skey] and record[skey] not in domain)
    expected["invalid_format"] = set.union(*(expected[key] for key in
                                             ("invalid_email", "invalid_dates", "invalid_phone",
                                              "invalid_timestamp", "invalid_url")))
    return expected


def observed_errors(report, root):
    actual = defaultdict(set)
    by_rule = {"completeness": "missing", "exact_duplicate": "exact_duplicates",
               "confirmed_composite": "duplicate_composite_key", "confirmed_key": "primary_key",
               "confirmed_reference": "foreign_key", "confirmed_business": "business_rule",
               "email_format": "invalid_email", "phone_format": "invalid_phone", "url_format": "invalid_url",
               "valid_age": "business_rule", "statistical_outlier": "outlier"}
    for table in report["tables"]:
        table_name = Path(table["name"]).stem
        events = pl.read_parquet(root / table["artifacts"]["row_events"]).filter(pl.col("phase") == "bronze")
        for event in events.select("rule_id", "source_row_id", "column_name", "error_type").iter_rows(named=True):
            rule, col = event["rule_id"], event["column_name"]
            category = by_rule.get(rule)
            if rule in {"schema_conformity", "mixed_values"}:
                if col == "event_date":
                    category = "invalid_dates"
                elif col == "created_at":
                    category = "invalid_timestamp"
                else:
                    category = "invalid_type"
            if category:
                actual[category].add((table_name, event["source_row_id"], col))
    actual["invalid_format"] = set.union(*(actual[key] for key in
                                           ("invalid_email", "invalid_dates", "invalid_phone",
                                            "invalid_timestamp", "invalid_url")))
    return actual


def check_spaces(records, schema, relations):
    columns = {
        "missing": {col for rows in records.values() for col in rows[0]},
        "exact_duplicates": {None}, "duplicate_composite_key": {"group_key,sequence_key"},
        "invalid_type": {"active", "phone", "quantity", "amount", "revenue", "group_key", "sequence_key"},
        "invalid_email": {"email"}, "invalid_dates": {"event_date"}, "invalid_phone": {"phone"},
        "invalid_timestamp": {"created_at"}, "invalid_url": {"url"},
        "invalid_format": {"email", "event_date", "phone", "created_at", "url"},
        "outlier": {"amount", "revenue", "price", "quantity", "age", "grade", "group_key", "sequence_key"},
    }
    universes = {}
    for kind, candidates in columns.items():
        universes[kind] = {(table, i, column) for table, rows in records.items()
                           for column in candidates if column is None or column == "group_key,sequence_key"
                           or column in rows[0] for i in range(1, len(rows) + 1)}
    universes["primary_key"] = {(table, i, schema[table]["primary_key"]) for table, rows in records.items()
                               for i in range(1, len(rows) + 1)}
    universes["business_rule"] = {(table, i, schema[table]["business_rule"][0]) for table, rows in records.items()
                                 for i in range(1, len(rows) + 1)}
    universes["foreign_key"] = {(link["source_table"], i, link["source_column"]) for link in relations
                                for i in range(1, len(records[link["source_table"]]) + 1)}
    return universes


def equal_cell(before, after, column_type):
    if before == after or before == "" and after is None:
        return True
    if after is None or before is None:
        return False
    text = str(after)
    if column_type in {"Integer", "Float", "Decimal"}:
        try:
            return Decimal(str(before)) == Decimal(text)
        except InvalidOperation:
            return False
    if column_type == "Boolean":
        return before.lower() == text.lower()
    if column_type == "Datetime":
        return before.replace("T", " ") == text.replace("T", " ")
    return before == text


def convertible(value, kind):
    try:
        if kind == "Integer":
            return bool(re.fullmatch(r"-?(0|[1-9][0-9]*)", value)) and -(2**63) <= int(value) < 2**63
        if kind == "Decimal":
            return bool(re.fullmatch(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?", value)) and len(value.replace(".", "")) <= 38
        if kind == "Boolean":
            return value in {"true", "false"}
        if kind == "Date":
            return date.fromisoformat(value).isoformat() == value
        if kind == "Datetime":
            return datetime.fromisoformat(value).isoformat() == value
    except ValueError:
        return False
    return False


def transformations(report, root, schema, source, events, mode):
    checks = {(item["table_name"], item["source_row_id"], item["column_name"]): "normalize"
              for item in events if item["expected_action"] == "NORMALIZE"}
    if mode == "configured":
        checks.update({(table, i, key): "normalize" for table, rows in source.items()
                       for i, row in enumerate(rows, 1) for key, value in row.items() if value == "N/A"})
    converted, unexpected, total = set(), set(), 0
    for table in report["tables"]:
        name = Path(table["name"]).stem
        fields = {col["name"]: col["dtype"] for col in schema[name]["columns"]}
        silver = pl.read_parquet(root / table["artifacts"]["silver"])
        for col, kind in fields.items():
            if kind not in {"Integer", "Decimal", "Boolean", "Date", "Datetime"}:
                continue
            eligible = [(name, i, col) for i, row in enumerate(source[name], 1)
                        if row[col].strip() and (name, i, col) not in checks]
            # Only expect a cast when all substantive values satisfy the independent fixture type contract.
            if eligible and all(convertible(source[name][i - 1][col], kind) for _, i, _ in eligible):
                checks.update({key: kind for key in eligible})
        target_types = {
            "Integer": pl.Int64, "Boolean": pl.Boolean, "Date": pl.Date,
            "Decimal": pl.Decimal, "Datetime": pl.Datetime,
        }
        for record in silver.iter_rows(named=True):
            idx = record.pop("__dts_row_id")
            for col, old in source[name][idx - 1].items():
                key, value = (name, idx, col), record.get(col)
                total += 1
                if key in checks:
                    expected = checks[key]
                    if (expected == "normalize" and value is None or
                            expected in target_types and silver.schema[col].base_type() == target_types[expected] and
                            equal_cell(old, value, fields[col])):
                        converted.add(key)
                    if expected != "normalize" and not equal_cell(old, value, fields[col]):
                        unexpected.add(key)
                elif not equal_cell(old, value, fields[col]):
                    unexpected.add(key)
    coverage = measure(set(checks), converted)
    coverage["rate"] = coverage["recall"]
    return coverage, {"checked_cells": total, "modified_cells": len(unexpected),
                      "rate": len(unexpected) / total if total else None}


def relationship_accuracy(report, relations, schema):
    truth = {(r["source_table"], r["source_column"], r["target_table"], r["target_column"]) for r in relations}
    actual = {(Path(r["source_table"]).stem, r["source_column"], Path(r["target_table"]).stem, r["target_column"])
              for r in report["relationships"]}
    universe = set()
    for a, b in combinations(schema, 2):
        for source, target in [(a, b), (b, a)]:
            universe.update((source, f["name"], target, schema[target]["primary_key"])
                            for f in schema[source]["columns"])
    return measure(truth, actual, universe)


def evaluate_fixture(fixture, work, domain):
    records, schema, relations, events = read_fixtures(fixture)
    expected = the_truth(records, schema, relations, events)
    universes = check_spaces(records, schema, relations)
    all_metrics, schema_metrics, relationship_metrics, comparisons, summaries = [], [], [], [], []
    for mode in ("automatic", "configured"):
        root = work / mode
        config = None if mode == "automatic" else confirmed_config(work / "confirmed", domain)
        files = sorted((fixture / "corrupted_dataset").glob("*.csv"))
        report = process_dataset(files, config, root=root)
        if report["status"] != "SUCCESS":
            raise RuntimeError(f"Evaluation {domain}/{mode} failed: {report['errors']}")
        observed = observed_errors(report, root)
        base = {"domain": domain, "mode": mode}
        for kind in CATEGORIES:
            all_metrics.append({**base, "category": kind,
                                **measure(expected[kind], observed[kind], universes.get(kind))})
        correct, unexpected = transformations(report, root, schema, records, events, mode)
        all_metrics.append({**base, "category": "correct_transformation", **correct})
        all_metrics.append({**base, "category": "unintended_modification", **unexpected})
        relationship_metrics.append({**base, **relationship_accuracy(report, relations, schema)})
        for table in report["tables"]:
            table_name = Path(table["name"]).stem
            metadata = read_json(root / table["artifacts"]["bronze_metadata"])
            actual_cols = metadata["schema"]
            truth_cols = schema[table_name]["columns"]
            for field, actual in zip(truth_cols, actual_cols, strict=True):
                schema_metrics.append({**base, "table": table_name, "column": field["name"],
                                       "expected_dtype": field["dtype"], "inferred_dtype": actual["inferred_dtype"],
                                       "dtype_correct": field["dtype"] == actual["inferred_dtype"],
                                       "expected_semantic": field["semantic"], "inferred_semantic": actual["semantic_type"],
                                       "semantic_correct": field["semantic"] == actual["semantic_type"]})
            for metric in table["metrics"]["bronze"]:
                before, after = (table["metrics"][layer][metric] for layer in ("bronze", "silver"))
                comparisons.append({**base, "table": table_name, "metric": metric, "bronze": before["value"],
                                    "silver": after["value"], "bronze_status": before["status"],
                                    "silver_status": after["status"], "quarantine_rows": table["quarantine_rows"]})
        summaries.append({**base, "injected_changes": len(events), "seconds": report["duration_seconds"],
                          "rss_bytes": report["rss_sample_peak_bytes"], "run_id": report["run_id"]})
    return all_metrics, schema_metrics, relationship_metrics, comparisons, summaries

