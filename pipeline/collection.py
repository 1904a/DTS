"""Import identity, Bronze manifests, scoped metadata and export summaries."""

import csv
import json
import os
import shutil
from collections import defaultdict
from pathlib import Path

import pyarrow.parquet as pq

from .storage import canonical, database, file_hash, fingerprint, timestamp, write_json

RESERVE = 128 * 1024**2
SCOPED_OUTPUTS = ("data/silver", "data/quarantine", "metadata/bronze", "metadata/silver", "scores")
SUPPORTED_SUFFIXES = {".csv", ".tsv", ".xlsx", ".xls", ".json", ".ndjson", ".jsonl", ".parquet", ".zip"}
STATUS = {
    "exact": "AVAILABLE", "sample_estimate": "ESTIMATED", "not_applicable": "NOT_APPLICABLE",
    "insufficient_information": "INSUFFICIENT_EVIDENCE", "error": "EXTRACTION_FAILED",
}
VALUE_TYPES = {bool: "Boolean", int: "Integer", float: "Number", str: "String", list: "Array", dict: "Object"}


def collect_inputs(paths, names, individual_names, limit):
    inputs = []
    seen = defaultdict(int)
    total = 0
    for path, name in zip(paths, names, strict=True):
        path = path.resolve()
        source_key = name.casefold()
        seen[source_key] += 1
        dataset_id = fingerprint([source_key, seen[source_key]])[:20]
        item = {"dataset_id": dataset_id, "file_name": name, "source_path": str(path) if not individual_names else None,
                "input_path": str(path), "file_size": 0, "file_hash": None, "processing_status": "PENDING",
                "table_list": [], "extracted_files": [], "issues": []}
        try:
            if not path.is_file():
                raise ValueError("Tệp không tồn tại hoặc không phải tệp thường")
            item["file_size"] = path.stat().st_size
            if total + item["file_size"] > limit:
                raise ValueError("Tệp đưa collection vượt giới hạn dung lượng")
            total += item["file_size"]
            item["file_hash"] = file_hash(path)
        except (OSError, ValueError) as exc:
            item.update(processing_status="FAILED", issues=[{"message": str(exc)[:300]}])
        inputs.append(item)
    return inputs, total


def storage_base(root, collection_id, dataset_id):
    return root / "data/bronze" / collection_id / dataset_id


def public_input(info):
    return {key: value for key, value in info.items() if key != "input_path"}


def manifest(root, collection_id, info, artifact=None):
    directory = storage_base(root, collection_id, info["dataset_id"])
    path = directory / "manifest.json"
    payload = {**public_input(info), "collection_id": collection_id, "original_file_name": info["file_name"],
               "original_file_path": info["source_path"] or info.get("bronze_path"),
               "number_of_tables": len(info["table_list"])}
    payload.update({key: info.get(key) for key in ["file_format", "encoding", "delimiter", "ingestion_timestamp"]})
    write_json(path, payload)
    info["manifest_path"] = artifact(path) if artifact else path.relative_to(root).as_posix()


def hardlink(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(source, target)
    except OSError:
        with source.open("rb") as original, target.open("xb") as copy:
            shutil.copyfileobj(original, copy, 1024 * 1024)


def record_import(root, report):
    collection_id = report["collection_id"]
    with database(root) as db:
        db.execute(
            "INSERT INTO import_collections(collection_id,run_id,title,received_at,status,report_path) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(collection_id) DO UPDATE SET status=excluded.status,report_path=excluded.report_path",
            (collection_id, report["run_id"], report["dataset_name"], report["ingestion_timestamp"],
             report.get("status", "RUNNING"), report.get("report_path")),
        )
        for item in report["inputs"]:
            if item["file_hash"]:
                db.execute("INSERT OR IGNORE INTO source_versions(dataset_id,file_hash,first_seen) VALUES(?,?,?)",
                           (item["dataset_id"], item["file_hash"], report["ingestion_timestamp"]))
            db.execute(
                "INSERT INTO collection_sources(collection_id,dataset_id,file_hash,manifest_path,status) VALUES(?,?,?,?,?) "
                "ON CONFLICT(collection_id,dataset_id) DO UPDATE SET manifest_path=excluded.manifest_path,status=excluded.status",
                (collection_id, item["dataset_id"], item["file_hash"], item.get("manifest_path"), item["processing_status"]),
            )


def cached_import(root, old, inputs, collection_id, received):
    prior_sources = {item["dataset_id"]: item for item in old["inputs"]}
    for info in inputs:
        prior = prior_sources[info["dataset_id"]]
        original = root / prior["bronze_path"]
        base = storage_base(root, collection_id, info["dataset_id"])
        new_original = base / "original" / original.name
        hardlink(original, new_original)
        extracted = []
        for member in prior["extracted_files"]:
            previous = root / member["path"]
            new_path = base / "extracted" / previous.name
            hardlink(previous, new_path)
            extracted.append({**member, "path": new_path.relative_to(root).as_posix()})
        info.update({key: prior.get(key) for key in
                     ("file_format", "encoding", "delimiter", "number_of_sheets", "table_list", "issues")})
        info.update(bronze_path=new_original.relative_to(root).as_posix(), extracted_files=extracted,
                    ingestion_timestamp=received, processing_status="CACHED")
        manifest(root, collection_id, info)
    report = {**old, "collection_id": collection_id, "cached_from_collection_id": old["collection_id"],
              "ingestion_timestamp": received, "status": "CACHED",
              "inputs": [public_input(info) for info in inputs]}
    path = root / "reports/processing" / collection_id / old["run_id"] / "report.json"
    exports = dict(old.get("exports", {}))
    for name in ("collection_metadata", "trust_score"):
        if name not in exports:
            continue
        scope = json.loads((root / exports[name]).read_text(encoding="utf-8"))
        scope.update(collection_id=collection_id, cached_from_collection_id=old["collection_id"],
                     ingestion_timestamp=received)
        scope_path = path.with_name(f"{name}.json")
        write_json(scope_path, scope)
        exports[name] = scope_path.relative_to(root).as_posix()
    report["exports"] = exports
    report["report_path"] = path.relative_to(root).as_posix()
    write_json(path, report)
    record_import(root, report)
    return report


def folder_inputs(value, roots, max_files):
    folder = Path(value).expanduser().resolve(strict=True)
    authorized = [Path(root).expanduser().resolve(strict=True) for root in roots]
    if not folder.is_dir() or not any(folder.is_relative_to(root) for root in authorized):
        raise ValueError("Thư mục nằm ngoài các thư mục được phép import")
    paths = [entry for entry in sorted(folder.iterdir(), key=lambda item: item.name.casefold())
             if entry.suffix.casefold() in SUPPORTED_SUFFIXES and entry.is_file() and not entry.is_symlink()
             and entry.resolve().is_relative_to(folder)]
    if not paths or len(paths) > max_files:
        raise ValueError("Thư mục trống hoặc số tệp vượt giới hạn import")
    return paths


def metadata_entry(name, value, method, extracted, table=None, column=None, confidence=None):
    status = STATUS["exact"] if value is not None else STATUS["insufficient_information"]
    if isinstance(value, dict) and {"value", "status"} <= value.keys():
        status = STATUS.get(value["status"], STATUS["insufficient_information"])
        value = value["value"]
    if status == "ESTIMATED" and method.startswith("Polars/DuckDB"):
        method += " (deterministic stride sample)"
    return {"metadata_name": name, "metadata_value": value, "data_type": VALUE_TYPES.get(type(value)),
            "extraction_method": method, "extraction_timestamp": extracted, "extraction_status": status,
            "confidence": confidence, "is_estimated": status == "ESTIMATED",
            "source_table": table, "source_column": column}


def profile_records(profile, table, extracted):
    top, columns = [], []
    for group in ("file", "structural_validation", "quality"):
        for name, value in profile.get(group, {}).items():
            if name not in {"columns", "issues", "table_list", "extracted_files", "input_path"}:
                method = {"file": "Ingestion and filesystem", "structural_validation": "Frictionless sample",
                          "quality": "Polars/DuckDB quality profiling"}[group]
                top.append(metadata_entry(f"{group}.{name}", value, method, extracted, table))
    for name in ("row_count", "column_count", "candidate_keys", "sampling", "outlier_thresholds"):
        if name in profile:
            top.append(metadata_entry(name, profile[name], "Polars/DuckDB", extracted, table))
    for field in profile["schema"]:
        name = field["normalized_column_name"]
        for key, value in field.items():
            confidence = field.get("semantic_confidence") if key == "semantic_type" else (
                field.get("inference_confidence") if key == "inferred_dtype" else None
            )
            entry = metadata_entry(f"schema.{key}", value, "Schema and semantic profiling", extracted, table,
                                   name, confidence)
            if key in {"inferred_dtype", "semantic_type", "inference_confidence", "semantic_confidence"} and value is not None:
                entry.update(extraction_status="ESTIMATED", is_estimated=True)
            columns.append(entry)
        for group, metrics in [("statistics", profile["statistics"].get(name, {})),
                               ("quality", profile["quality"]["columns"].get(name, {}))]:
            for key, value in metrics.items():
                columns.append(metadata_entry(f"{group}.{key}", value, "Polars/DuckDB profiling", extracted, table, name))
    return top, columns


def export_metadata(root, report, layer, profiles, artifact):
    groups = defaultdict(list)
    for table_id, dataset_id, table_name, profile in profiles:
        groups[dataset_id].append((table_id, table_name, profile))
    index = {}
    extracted = timestamp()
    files = {info["dataset_id"]: public_input(info) for info in report["inputs"]}
    for dataset_id, tables in groups.items():
        base = root / "metadata" / layer / report["collection_id"] / dataset_id / report["run_id"]
        common = {"collection_id": report["collection_id"], "dataset_id": dataset_id, "run_id": report["run_id"],
                  "layer": layer}
        summary = {"tables": len(tables), "rows": sum(profile["row_count"] for _, _, profile in tables),
                   "input_bytes": files[dataset_id]["file_size"], "file_hash": files[dataset_id]["file_hash"]}
        entries = [metadata_entry(key, value, "Dataset aggregation", extracted) for key, value in summary.items()]
        table_records, column_records = [], []
        for table_id, name, profile in tables:
            extracted_table, extracted_columns = profile_records(profile, name, extracted)
            table_records.append({"table_id": table_id, "table": name, "metadata": extracted_table})
            column_records.append({"table_id": table_id, "table": name, "metadata": extracted_columns})
        index[dataset_id] = {}
        for level, records in [("dataset", entries), ("table", table_records), ("column", column_records)]:
            path = base / f"{level}_metadata.json"
            write_json(path, {**common, "metadata": records})
            index[dataset_id][level] = artifact(path)
    return index


def export_summary(root, report, artifact):
    base = root / "reports/processing" / report["collection_id"] / report["run_id"]
    identifiers = {key: report[key] for key in ("collection_id", "run_id")}
    count = sum(table["bronze_rows"] for table in report["tables"])
    body = {
        "schema": {"tables": [{"table_id": table["id"], "dataset_id": table["dataset_id"], "name": table["name"],
                               "columns": table["schema"]} for table in report["tables"]]},
        "relationships": {"status": report["relationship_status"], "candidates": report["relationships"]},
        "trust_score": {
            **report["trust_score_evaluation"],
            "tables": [{"table_id": table["id"], "dataset_id": table["dataset_id"], "name": table["name"],
                        **table["trust_score_evaluation"]} for table in report["tables"]],
        },
        "cleaning": {"tables": [{"table_id": table["id"], "applied_rules": table["applied_rules"],
                                 "modified_rows": table["modified_rows"], "modified_cells": table["modified_cells"]}
                                for table in report["tables"]]},
        "collection_metadata": {"metadata": [
            metadata_entry(key, value, "Collection aggregation", report["finished_at"])
            for key, value in {"input_files": len(report["inputs"]), "table_count": len(report["tables"]),
                               "input_bytes": report["total_bytes"], "bronze_rows": count,
                               "silver_rows": sum(table["silver_rows"] for table in report["tables"]),
                               "relationship_status": report["relationship_status"],
                               "relationships": report["relationships"]}.items()]},
    }
    exports = {}
    for name, value in body.items():
        path = base / f"{name}.json"
        write_json(path, {**identifiers, **value})
        exports[name] = artifact(path)
    result = base / "bronze_silver_comparison.csv"
    with result.open("w", encoding="utf-8-sig", newline="") as stream:
        fields = ("scope", "dataset_id", "table_id", "metric", "bronze", "silver", "absolute_difference",
                  "relative_difference", "measurement_method", "bronze_status", "silver_status")
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for table in report["tables"]:
            for metric, values in table["comparison"].items():
                writer.writerow({"scope": "table", "dataset_id": table["dataset_id"], "table_id": table["id"],
                                 "metric": metric, **values})
        for name, value, method in (
            ("processing_seconds", report["duration_seconds"], "Elapsed wall clock"),
            ("peak_rss_bytes", report["rss_sample_peak_bytes"], "Sampled process RSS"),
        ):
            writer.writerow({"scope": "collection", "metric": name, "silver": value, "measurement_method": method,
                             "bronze_status": "not_applicable", "silver_status": "exact" if name == "processing_seconds"
                             else "sample_estimate"})
    exports["comparison"] = artifact(result)
    return exports


def quarantine_errors(events_path, quarantine_path, target):
    import duckdb

    with duckdb.connect() as db, target.open("w", encoding="utf-8") as stream:
        reader = db.sql(
            "SELECT e.source_row_id,e.column_name,e.rule_id,e.error_type,e.severity,e.timestamp "
            "FROM read_parquet(?) e JOIN read_parquet(?) q ON e.source_row_id=q.__dts_row_id "
            "WHERE e.action_taken='QUARANTINE'", params=[str(events_path), str(quarantine_path)]
        ).to_arrow_reader(4096)
        stream.write("[")
        separator = ""
        for batch in reader:
            for row in batch.to_pylist():
                stream.write(separator + canonical(row))
                separator = ",\n"
        stream.write("]\n")

