"""Single local entry point for versioned dataset processing."""

import json
import logging
import os
import re
import shutil
import time
import uuid
from contextlib import closing, contextmanager
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

import polars as pl
import psutil
import pyarrow.parquet as pq
from frictionless import validate as validate_structure

from . import profiling, validation
from .cleaning import clean
from .inputs import ROW_ID, inspect_input, stage_inputs
from .collection import (RESERVE, SCOPED_OUTPUTS, cached_import, collect_inputs, export_metadata, export_summary,
                         manifest, public_input, quarantine_errors, record_import, storage_base)
from scoring.policy_loader import DOMAIN_NAMES, load_policies
from scoring.scoring_engine import SCORE_CONTRACT_VERSION, blocker, collection as score_collection, evaluate
from scoring.score_storage import persist as persist_scores, record_history as record_score_history, remove_incomplete_run
from .scoring_integration import configure as configure_scoring, rejected_structure, score_table
from .lineage import Events
from .quarantine import split
from .relationships import candidate_relationships
from .schema_detection import infer_schema, sample_frame
from .semantic_detection import derive_semantics
from .storage import (OUTPUTS, ROOT, analytical_db, canonical, copy_result, database,
                      file_hash, fingerprint, read_config, scan, sql_name, store_bronze,
                      timestamp, write_json)
from .transformation import compare, differences
from .usage_recommendations import build_usage_catalog


def preview(path):
    data = pl.scan_parquet(path).head(10).drop(ROW_ID).collect(engine="streaming")
    # A bounded preview keeps the report small even for cells with long free text.
    return [[str(value)[:300] if value is not None else None for value in row] for row in data.iter_rows()]


def bounded_sample(frame, path, config):
    metadata = pq.ParquetFile(path).metadata
    size = sum(metadata.row_group(index).total_byte_size for index in range(metadata.num_row_groups))
    rows = metadata.num_rows
    per_row = max(1, size // max(1, rows))
    limit = min(config["limits"]["sample_rows"], max(1, config["limits"]["batch_bytes"] // per_row))
    return sample_frame(frame, limit, rows)


def header_validation(columns, sample):
    headers = [field["original_column_name"] for field in columns]
    values = [[str(value)[:160] if value is not None else None for value in row]
              for row in sample.drop(ROW_ID).head(20).iter_rows()]
    report = validate_structure([headers, *values], limit_rows=20, limit_errors=200).to_descriptor()
    header_issues = [
        {"type": issue["type"], "field_number": issue.get("fieldNumber")}
        for task in report.get("tasks", []) for issue in task.get("errors", [])
        if "#header" in issue.get("tags", [])
    ]
    return {"engine": "Frictionless", "header_issues": header_issues, "sample_rows": len(values)}


def valid_cache(root, report_path):
    try:
        report = json.loads((root / report_path).read_text(encoding="utf-8"))
        for artifact in report["manifest"]:
            path = (root / artifact["path"]).resolve()
            if not path.is_relative_to(root.resolve()) or not path.is_file() or path.stat().st_size != artifact["size"]:
                return None
            if artifact.get("sha256") and file_hash(path) != artifact["sha256"]:
                return None
        return report
    except (OSError, ValueError, KeyError, TypeError):
        return None


def finish_history(root, report, report_path):
    run_id = report["run_id"]
    with database(root) as db:
        for table in report["tables"]:
            key = (run_id, table["id"])
            db.execute("INSERT INTO dataset_tables VALUES (?,?,?,?,?)",
                       (*key, table["name"], table["bronze_rows"], table["silver_rows"]))
            paths = table["artifacts"]
            for layer in ["bronze", "silver"]:
                db.execute("INSERT INTO metadata_records VALUES (?,?,?,?)",
                           (*key, layer, paths[f"{layer}_metadata"]))
            db.execute("INSERT INTO validation_results VALUES (?,?,?,?)",
                       (*key, paths["validation"], table["validation_issue_count"]))
            db.execute("INSERT INTO quarantine_records VALUES (?,?,?,?)",
                       (*key, paths["quarantine"], table["quarantine_rows"]))
            db.execute("INSERT INTO lineage_records VALUES (?,?,?)", (*key, paths["lineage"]))
            db.executemany("INSERT INTO cleaning_history VALUES (?,?,?,?,?,?)",
                           [(*key, item["rule_id"], item["action"], item["rows"], item["cells"])
                            for item in table["applied_rules"]])
        for index, relation in enumerate(report["relationships"]):
            db.execute("INSERT INTO detected_relationships VALUES (?,?,?)", (run_id, index, canonical(relation)))
        db.execute("INSERT INTO processing_reports VALUES (?,?)", (run_id, report_path))
        db.execute("UPDATE pipeline_runs SET status=?,finished_at=?,report_path=?,progress=? WHERE run_id=?",
                   (report["status"], report["finished_at"], report_path, "complete", run_id))


def recover_interrupted_runs(db):
    for pending in db.execute("SELECT run_id,progress FROM pipeline_runs WHERE status IN ('PENDING','RUNNING')"):
        try:
            owner = json.loads(pending["progress"])
            process = psutil.Process(owner["pid"])
            alive = abs(process.create_time() - owner["created"]) < 1
        except (ValueError, KeyError, TypeError, psutil.NoSuchProcess):
            alive = False
        except psutil.AccessDenied:
            alive = True
        if not alive:
            db.execute("UPDATE pipeline_runs SET status='FAILED',finished_at=?,error=? WHERE run_id=?",
                       (timestamp(), "Processing was interrupted", pending["run_id"]))
            db.execute("UPDATE import_collections SET status='FAILED' WHERE run_id=? AND status='RUNNING'",
                       (pending["run_id"],))


def process_dataset(file_path, config_path=None, *, root=None, progress=None, source_names=None, observe=None,
                    scoring_domain="auto"):
    """Process one or several local files. Source names are optional display names."""
    root = Path(root or ROOT).resolve()
    config = read_config(config_path)
    if not isinstance(scoring_domain, str) or scoring_domain not in {"auto", *DOMAIN_NAMES}:
        raise ValueError("Lĩnh vực chấm điểm không hợp lệ")
    scoring = load_policies(Path(config_path).with_name("scoring") if config_path else None)
    reference_date = timestamp()[:10]
    paths = [Path(file_path)] if isinstance(file_path, (str, os.PathLike)) else list(map(Path, file_path))
    if not paths:
        raise ValueError("At least one input file is required")
    names = list(source_names) if source_names is not None else [path.name for path in paths]
    if len(names) != len(paths) or any(not name or name != Path(name).name for name in names):
        raise ValueError("Invalid input display names")
    start = time.perf_counter()
    process = psutil.Process()
    peak_rss = process.memory_info().rss
    stages = []
    timings = defaultdict(float)

    @contextmanager
    def timed(stage):
        started_at = time.perf_counter()
        try:
            yield
        finally:
            timings[stage] += time.perf_counter() - started_at

    def step(name, fraction):
        nonlocal peak_rss
        peak_rss = max(peak_rss, process.memory_info().rss)
        stages.append({"name": name, "percent": fraction, "elapsed_seconds": round(time.perf_counter() - start, 3)})
        if progress:
            progress(name, fraction)

    step("Đọc thông tin tệp", 3)
    files, total_bytes = collect_inputs(paths, names, source_names is not None, config["limits"]["input_bytes"])
    identity = sorted((item["dataset_id"], item["file_hash"] or "", item["file_name"]) for item in files)
    dataset_id = fingerprint(identity)[:32]
    version = fingerprint(identity)
    cache_key = fingerprint([version, config, SCORE_CONTRACT_VERSION, scoring_domain,
                             scoring["fingerprint"], reference_date,
                             sorted(item["file_name"] for item in files)])
    run_id, started, collection_id = uuid.uuid4().hex, timestamp(), uuid.uuid4().hex[:16]
    name = " + ".join(names)
    request_owner = {"pid": os.getpid(), "created": process.create_time()}
    cached_result = None
    with database(root) as db:
        recover_interrupted_runs(db)
        candidates = db.execute(
            "SELECT report_path FROM pipeline_runs WHERE cache_key=? AND status='SUCCESS' ORDER BY finished_at DESC",
            (cache_key,),
        ).fetchall()
    for cached in candidates:
        cached_result = valid_cache(root, cached["report_path"])
        if cached_result:
            step("Dùng kết quả đã lưu", 100)
            if "usage_recommendations" not in cached_result:
                cached_result["usage_recommendations"] = build_usage_catalog(cached_result, root)
            result = cached_import(root, cached_result, files, collection_id, started)
            record_score_history(root, result)
            return result
    with database(root) as db:
        db.execute("INSERT OR IGNORE INTO datasets VALUES (?,?,?)", (dataset_id, name, started))
        db.execute("INSERT OR IGNORE INTO dataset_versions VALUES (?,?,?)", (dataset_id, version, canonical(files)))
        db.execute("INSERT INTO pipeline_runs(run_id,dataset_id,version,cache_key,status,started_at,progress) "
                   "VALUES (?,?,?,?,?,?,?)", (run_id, dataset_id, version, cache_key, "PENDING", started,
                                               canonical(request_owner)))

    base = Path(collection_id) / run_id
    errors = [{"file_name": info["file_name"], **issue} for info in files for issue in info["issues"]]
    report = {"collection_id": collection_id, "dataset_id": dataset_id, "dataset_name": name, "version": version,
              "run_id": run_id, "ingestion_timestamp": started,
              "started_at": started, "total_bytes": total_bytes, "inputs": files,
              "relationships": [], "tables": [], "manifest": [], "errors": errors,
              "stages": stages,
              "versions": {"pipeline": config["version"], "metadata": config["metadata_version"],
                           **{group: config[group]["version"] for group in ("cleaning", "validation", "semantic", "domain")}},
              "configuration_fingerprint": fingerprint(config), "disk_free_bytes": shutil.disk_usage(root).free,
              "data_trust_score": profiling.metric(), "scoring_domain": scoring_domain, "reference_date": reference_date}
    log = logging.getLogger(f"dts.pipeline.{run_id}")
    log.setLevel(logging.INFO)
    log.propagate = False
    (root / "logs").mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(root / "logs/pipeline.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)

    def artifact(path, known_hash=None):
        relative = path.relative_to(root).as_posix()
        report["manifest"].append({"path": relative, "size": path.stat().st_size, "sha256": known_hash or file_hash(path)})
        return relative

    def publish(overview=None):
        if observe:
            observe({"collection_id": collection_id, "files": [public_input(info) for info in files],
                     **({"overview": overview} if overview is not None else {})})

    def add_issue(info, location, exc):
        issue = {"location": location, "error_type": type(exc).__name__, "message": str(exc)[:350]}
        info["issues"].append(issue)
        errors.append({"file_name": info["file_name"], **issue})

    try:
        record_import(root, report)
        publish()
        with database(root) as db:
            db.execute("UPDATE pipeline_runs SET status='RUNNING' WHERE run_id=?", (run_id,))
        step("Lưu Bronze nguyên bản", 12)
        for info in files:
            if not info["file_hash"]:
                continue
            suffix = Path(info["file_name"]).suffix.lower()
            suffix = suffix if re.fullmatch(r"\.[a-z0-9]{1,12}", suffix) else ""
            bronze = storage_base(root, collection_id, info["dataset_id"]) / "original" / ("source" + suffix)
            try:
                if shutil.disk_usage(root).free < info["file_size"] * 3 + RESERVE:
                    raise ValueError("Không đủ dung lượng đĩa cho Bronze và vùng xử lý")
                with timed("ingestion"):
                    store_bronze(Path(info["input_path"]), bronze, info["file_hash"])
                info["bronze_path"] = artifact(bronze, info["file_hash"])
                info["ingestion_timestamp"] = started
                info["file_format"], options = inspect_input(bronze, config["inference"])
                info.update(options, processing_status="STAGING")
            except (OSError, ValueError) as exc:
                add_issue(info, info["file_name"], exc)
                info["processing_status"] = "FAILED"
            publish()
        temp_root = root / "data/temporary"
        temp_root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=f"dts-{run_id[:6]}-", dir=temp_root) as work:
            scratch = Path(work)
            with closing(analytical_db(scratch, config["limits"])) as db:
                tables = []
                step("Nhận diện bảng, schema và ngữ nghĩa", 24)
                for index, info in enumerate(files):
                    if info["processing_status"] == "FAILED":
                        continue
                    input_scratch = scratch / f"input_{index}"
                    input_scratch.mkdir()

                    def on_member(path, name, parent, documentation):
                        checksum = file_hash(path)
                        info["extracted_files"].append({"member": name, "parent": parent,
                                                         "file_size": path.stat().st_size, "file_hash": checksum,
                                                         "role": "documentation" if documentation else "input",
                                                         "path": artifact(path, checksum)})

                    staged = []
                    accounting = {"members": 0, "bytes": 0, "index": 0, "archive_structure": []}
                    try:
                        with timed("ingestion"):
                            staged.extend(stage_inputs(
                                root / info["bronze_path"], info["file_name"], input_scratch, config,
                                extracted=storage_base(root, collection_id, info["dataset_id"]) / "extracted",
                                on_member=on_member, on_issue=lambda location, exc: add_issue(info, location, exc),
                                accounting=accounting,
                            ))
                    except Exception as exc:
                        add_issue(info, info["file_name"], exc)
                    if accounting["archive_structure"]:
                        info["archive_structure"] = accounting["archive_structure"]
                    if not staged and not info["issues"]:
                        add_issue(info, info["file_name"], ValueError("Không có bảng hợp lệ"))
                    for table in staged:
                        table_id = f"table_{len(tables) + 1:03d}"
                        try:
                            frame = pl.scan_parquet(table.stage)
                            with timed("schema_detection"):
                                sample = bounded_sample(frame, table.stage, config)
                                fields = infer_schema(frame, table.columns, sample, config["inference"])
                                derive_semantics(fields, sample, config["semantic"])
                            with timed("profiling"):
                                profile = profiling.profile(db, table.stage, fields, sample, config)
                                profile["structural_validation"] = header_validation(fields, sample)
                        except Exception as exc:
                            add_issue(info, table.name, exc)
                            info["table_list"].append({"table_name": table.name, "status": "FAILED"})
                            continue
                        member = next((item for item in info["extracted_files"] if item["member"] == table.origin), {})
                        profile["file"] = {**public_input(info), **table.options, "file_format": table.format,
                                           "table_origin": table.origin, "component_path": member.get("path"),
                                           "component_file_hash": member.get("file_hash"),
                                           "file_size": member.get("file_size", info["file_size"])}
                        events = Events(db, scratch / f"events_{table_id}", info["dataset_id"], run_id, table_id, table.name)
                        tables.append({"id": table_id, "name": table.name, "bronze": table.stage,
                                       "dataset_id": info["dataset_id"], "profile": profile, "sample": sample,
                                       "events": events, "original_name": table.origin})
                        info["table_list"].append({"table_id": table_id, "table_name": table.name,
                                                   "rows": profile["row_count"], "columns": profile["column_count"],
                                                   "file_format": table.format, "status": "PROFILED", **table.options})
                    info["number_of_sheets"] = max(
                        (table.options.get("number_of_sheets", 0) for table in staged), default=0
                    ) or None
                    if not any(table.get("table_id") for table in info["table_list"]):
                        info["processing_status"] = "FAILED"
                    else:
                        info["processing_status"] = "PARTIAL_SUCCESS" if info["issues"] else "PROFILED"
                    publish()
                if not tables:
                    raise ValueError("No input table could be processed")
                step("Tìm quan hệ và kiểm tra Bronze", 39)
                report["relationships"] = candidate_relationships(db, tables, config)
                configure_scoring(tables, report["relationships"], config, scoring, name, scoring_domain, root)
                report["relationship_status"] = (("Possible Relationship" if report["relationships"] else
                                                  "No Relationship Detected") if len(tables) > 1 else "Unknown")
                with timed("validation"):
                    validation.configured_constraints(tables, "bronze", "bronze", config)
                    for table in tables:
                        validation.evaluate(table, table["bronze"], table["sample"], table["events"], "bronze", config)
                        validation.add_quality(db, table["profile"], table["events"].finish(), "phase='bronze'",
                                               quality_evidence(table, config, "bronze"))
                publish_bronze(root, report, tables, artifact, publish)
                step("Làm sạch và kiểm tra dữ liệu", 54)
                for table in tables:
                    frame = pl.scan_parquet(table["bronze"])
                    table["transformed"] = scratch / f"transformed_{table['id']}.parquet"
                    with timed("cleaning"):
                        clean(frame, table["profile"]["schema"], table["events"], config).sink_parquet(
                            table["transformed"], engine="streaming", row_group_size=config["limits"]["batch_rows"])
                with timed("validation"):
                    validation.configured_constraints(tables, "transformed", "transformed", config)
                    for table in tables:
                        validation.evaluate(table, table["transformed"], table["sample"], table["events"],
                                            "transformed", config)
                step("Lưu Silver và Quarantine", 72)
                for table in tables:
                    file = table["id"] + ".parquet"
                    table_base = Path(collection_id) / table["dataset_id"] / run_id
                    silver = root / "data/silver" / table_base / file
                    quarantine = root / "data/quarantine" / table_base / (table["id"] + "_rejected.parquet")
                    table["silver"] = silver
                    table["quarantine"] = quarantine
                    with timed("silver_writing"):
                        table["quarantine_rows"] = split(db, table, table["events"].finish(), silver, quarantine,
                                                           table["dataset_id"], run_id)
                step("Đối chiếu metadata và lưu truy vết", 87)
                with timed("validation"):
                    validation.configured_constraints(tables, "silver", "silver", config)
                for table in tables:
                    report["tables"].append(finish_table(db, table, config, root, base, report, artifact, timed, scoring))
                report["metadata"]["silver"] = export_metadata(
                    root, report, "silver", [(t["id"], t["dataset_id"], t["name"], t["silver_profile"]) for t in tables],
                    artifact,
                )
        failed_inputs = failed_score_inputs(report, files, scoring, config, root)
        report["trust_score_evaluation"] = score_collection(
            report["tables"], report["relationships"], scoring, collection_id, len(failed_inputs),
        )
        report["trust_score_evaluation"]["input_results"] = failed_inputs
        overall = report["trust_score_evaluation"].get("final", {}).get("score")
        report["data_trust_score"] = profiling.metric(overall)
        report["status"] = "PARTIAL_SUCCESS" if errors else "SUCCESS"
        report["usage_recommendations"] = build_usage_catalog(report, root)
        report["finished_at"] = timestamp()
        report["duration_seconds"] = round(time.perf_counter() - start, 3)
        report["rss_sample_peak_bytes"] = peak_rss
        report["timings_seconds"] = {name: round(value, 6) for name, value in timings.items()}
        for info in files:
            if info["processing_status"] == "PROFILED":
                info["processing_status"] = "SUCCESS"
            for table in info["table_list"]:
                if table["status"] == "PROFILED":
                    table["status"] = "SUCCESS"
            manifest(root, collection_id, info, artifact)
        report["inputs"] = [public_input(info) for info in files]
        persist_scores(root, report, scoring, artifact)
        report["exports"] = export_summary(root, report, artifact)
        stages.append({"name": "Hoàn tất", "percent": 100, "elapsed_seconds": report["duration_seconds"]})
        report_path = root / "reports/processing" / base / "report.json"
        report["report_path"] = report_path.relative_to(root).as_posix()
        write_json(report_path, report)
        finish_history(root, report, report["report_path"])
        record_import(root, report)
        log.info("%s %s tables=%d", run_id, report["status"], len(report["tables"]))
    except (Exception, KeyboardInterrupt) as exc:
        log.error("%s FAILED %s", run_id, type(exc).__name__)
        remove_incomplete_run(root, run_id)
        for directory in set(OUTPUTS) | set(SCOPED_OUTPUTS):
            target = (root / directory / collection_id).resolve()
            if target.is_relative_to(root / directory) and target.is_dir():
                shutil.rmtree(target)
        report.update(status="FAILED", finished_at=timestamp(), tables=[],
                      manifest=[item for item in report["manifest"] if item["path"].startswith("data/bronze/")],
                      duration_seconds=round(time.perf_counter() - start, 3))
        errors.append({"error_type": type(exc).__name__, "message": str(exc)[:500]})
        for info in files:
            info["processing_status"] = "FAILED"
            for table in info["table_list"]:
                table["status"] = "FAILED"
            manifest(root, collection_id, info, artifact)
        report["inputs"] = [public_input(info) for info in files]
        report.pop("metadata", None)
        report.pop("exports", None)
        failed_inputs = failed_score_inputs(report, files, scoring, config, root)
        report["trust_score_evaluation"] = score_collection([], [], scoring, collection_id, len(failed_inputs))
        report["trust_score_evaluation"]["input_results"] = failed_inputs
        if not failed_inputs:
            report["trust_score_evaluation"]["status"] = "FAILED"
        persist_scores(root, report, scoring, artifact)
        score_path = root / "reports/processing" / base / "trust_score.json"
        write_json(score_path, report["trust_score_evaluation"])
        report["exports"] = {"trust_score": artifact(score_path)}
        report["data_trust_score"] = profiling.metric()
        report["usage_recommendations"] = build_usage_catalog(report, root)
        stages.append({"name": "Xử lý thất bại", "percent": 100, "elapsed_seconds": report["duration_seconds"]})
        report_path = root / "reports/processing" / base / "report.json"
        report["report_path"] = report_path.relative_to(root).as_posix()
        write_json(report_path, report)
        with database(root) as db:
            db.execute("UPDATE pipeline_runs SET status='FAILED',finished_at=?,report_path=?,error=? WHERE run_id=?",
                       (report["finished_at"], report["report_path"], str(exc)[:500], run_id))
            db.execute("INSERT OR REPLACE INTO processing_reports VALUES (?,?)", (run_id, report["report_path"]))
        record_import(root, report)
        if isinstance(exc, KeyboardInterrupt):
            raise
    finally:
        log.removeHandler(handler)
        handler.close()
    if progress:
        progress(stages[-1]["name"], 100)
    return report


def publish_bronze(root, report, tables, artifact, publish):
    items, profiles = [], []
    for table in tables:
        profile = table["profile"]
        path = (root / "metadata/bronze" / report["collection_id"] / table["dataset_id"] /
                report["run_id"] / (table["id"] + ".json"))
        write_json(path, dict(profile, run_id=report["run_id"], collection_id=report["collection_id"],
                              dataset_id=table["dataset_id"], table_name=table["name"]))
        table["bronze_metadata"] = artifact(path)
        profiles.append((table["id"], table["dataset_id"], table["name"], profile))
        items.append({"id": table["id"], "dataset_id": table["dataset_id"], "name": table["name"],
                      "bronze_rows": profile["row_count"], "column_count": profile["column_count"],
                      "schema": profile["schema"], "quality": profile["quality"], "bronze_metadata": table["bronze_metadata"],
                      "preview": {"headers": profile["column_names"], "rows": preview(table["bronze"])}})
    report["metadata"] = {"bronze": export_metadata(root, report, "bronze", profiles, artifact)}
    publish({"tables": items, "relationships": report["relationships"]})


def quality_evidence(table, config, layer):
    table_id = table["id"]
    fields = table["profile"]["schema"]
    evidence = {rule["condition"] for rule in validation.enabled(config, "validation")
                if rule["condition"] not in {"primary_key", "foreign_key", "confirmed_business"}}
    for rule in validation.enabled(config, "domain"):
        if any(field["semantic_type"] == rule["semantic"] and
               field["semantic_confidence"] >= rule["confidence_threshold"] for field in fields):
            evidence.add(rule["condition"])
    for rule in validation.enabled(config, "validation"):
        condition = rule["condition"]
        params = rule["parameters"]
        if condition == "primary_key" and {table_id, table["name"]}.intersection(params.get("tables", {})):
            evidence.add(condition)
        if condition == "foreign_key" and any(ref["source_table"] in {table_id, table["name"]}
                                               for ref in params.get("references", [])):
            evidence.add(condition)
        if condition == "confirmed_business" and any(check["table"] in {table_id, table["name"]}
                                                      for check in params.get("checks", [])):
            evidence.add(condition)
    outliers = validation.describe_outliers(table, config)
    for fit in outliers.values():
        evidence.add("domain_threshold" if fit["method"] == "domain" else "outlier")
    if "invalid_cast" in evidence and any(field["inferred_dtype"] in {"Date", "Datetime"} for field in fields):
        evidence.add("invalid_date")
    if layer == "bronze":
        table["profile"]["outlier_thresholds"] = outliers
    return evidence


def failed_score_inputs(report, files, bundle, config, root):
    results = []
    if not bundle["thresholds"]["blockers"]["unreadable_dataset"]:
        return results
    for item in files:
        issues = item["issues"]
        for issue in issues:
            scope = f"input_{len(results) + 1:03}"
            domain = "general" if report["scoring_domain"] == "auto" else report["scoring_domain"]
            ctx = {"snapshot_id": f"{report['run_id']}/{scope}/final", "snapshot": "final",
                   "dataset_id": item["dataset_id"], "scope": "input", "table_id": scope}
            location = issue.get("location", item["file_name"])
            member = next((value["path"] for value in item["extracted_files"] if value["member"] == location), None)
            saved = member or (item.get("bronze_path") if location == item["file_name"] else None)
            evidence = rejected_structure(root / saved if saved else None, config, ctx["snapshot_id"], scope)
            empty = issue.get("message", "").strip().lower() in {"empty input file", "empty delimited file", "empty parquet table"}
            problem = blocker("EMPTY_DATASET" if empty else "UNREADABLE_DATASET", location,
                              "Kiểm tra định dạng và khả năng đọc tệp nguồn.", evidence=issue)
            results.append({"id": scope, "dataset_id": item["dataset_id"], "name": item["file_name"],
                            "final": evaluate(bundle, domain, evidence.records, ctx, [problem]),
                            "_scoring_records": {"final": evidence.records}})
    return results


def finish_table(db, table, config, root, base, report, artifact, timed, scoring):
    table_id = table["id"]
    collection_id, dataset_id = report["collection_id"], table["dataset_id"]
    silver, quarantine = table["silver"], table["quarantine"]
    bronze_profile = table["profile"]
    frame = pl.scan_parquet(silver)
    rows = pq.ParquetFile(silver).metadata.num_rows
    with timed("profiling"):
        sample = bounded_sample(frame, silver, config)
        current = frame.collect_schema()
        fields = [dict(field, staged_dtype=str(current[field["normalized_column_name"]]))
                  for field in bronze_profile["schema"]]
        silver_profile = profiling.profile(db, silver, fields, sample, config)
    silver_profile["file"] = {"file_name": silver.name, "file_size": silver.stat().st_size,
                              "file_format": "parquet", "file_hash": file_hash(silver), "dataset_id": dataset_id}
    silver_profile["outlier_thresholds"] = bronze_profile["outlier_thresholds"]
    table["silver_profile"] = silver_profile
    src = table["events"].finish()
    silver_ids = f"source_row_id IN (SELECT {sql_name(ROW_ID)} FROM {scan(silver)})"
    validation.add_quality(
        db, silver_profile, src,
        f"phase='silver' OR (phase='transformed' AND error_type NOT IN "
        f"('primary_key','foreign_key','confirmed_business') AND {silver_ids})",
        quality_evidence(table, config, "silver"),
    )
    paths = {"silver": artifact(silver, silver_profile["file"]["file_hash"]), "quarantine": artifact(quarantine),
             "bronze_metadata": table["bronze_metadata"]}
    silver_metadata = root / "metadata/silver" / collection_id / dataset_id / report["run_id"] / (table_id + ".json")
    write_json(silver_metadata, dict(silver_profile, run_id=report["run_id"], collection_id=collection_id,
                                     dataset_id=dataset_id, table_name=table["name"]))
    paths["silver_metadata"] = artifact(silver_metadata)
    result = root / "reports/validation" / base / (table_id + ".csv")
    event_file = root / "reports/validation" / base / (table_id + ".parquet")
    copy_result(
        db, f"SELECT e.* REPLACE (CASE WHEN q.{sql_name(ROW_ID)} IS NOT NULL "
        f"THEN 'quarantine/' || substr(e.transformed_ref,8) ELSE e.transformed_ref END AS transformed_ref) "
        f"FROM {src} e LEFT JOIN {scan(quarantine)} q ON e.source_row_id=q.{sql_name(ROW_ID)} "
        f"ORDER BY phase,source_row_id,rule_id,column_name", event_file,
    )
    copy_result(db, f"SELECT * FROM {scan(event_file)} WHERE phase<>'cleaning' OR error_type='cast_failed'",
                result, csv=True)
    paths["validation"] = artifact(result)
    paths["row_events"] = artifact(event_file)
    quarantine_log = quarantine.with_name(table_id + "_errors.json")
    quarantine_errors(event_file, quarantine, quarantine_log)
    paths["quarantine_errors"] = artifact(quarantine_log)
    changes = db.execute(
        f"SELECT rule_id,action_taken,count(DISTINCT source_row_id),"
        f"count(DISTINCT (source_row_id,column_name)) FILTER (column_name IS NOT NULL) "
        f"FROM {scan(event_file)} GROUP BY rule_id,action_taken ORDER BY rule_id,action_taken"
    ).fetchall()
    rules = [{"rule_id": rule_id, "action": action, "rows": count, "cells": cells}
             for rule_id, action, count, cells in changes]
    column_mapping = {
        field["normalized_column_name"]: field["original_column_name"] for field in bronze_profile["schema"]
    }
    renamed = sum(old != new for new, old in column_mapping.items())
    if renamed:
        rule = next((rule for rule in validation.enabled(config, "cleaning") if rule["condition"] == "column_names"), None)
        if rule:
            rules.append({"rule_id": rule["rule_id"], "action": rule["action"], "rows": 0,
                          "cells": 0, "columns": renamed, "version": rule["version"]})
    issues, changed_cells, changed_rows = db.execute(
        f"SELECT count(*) FILTER (phase<>'cleaning' OR error_type='cast_failed'), "
        f"count(DISTINCT (source_row_id,column_name)) FILTER (action_taken IN ('CAST','NORMALIZE')), "
        f"count(DISTINCT source_row_id) FILTER (action_taken IN ('CAST','NORMALIZE')) FROM {scan(event_file)}"
    ).fetchall()[0]
    lineage_path = root / "reports/processing" / base / (table_id + "_lineage.json")
    write_json(lineage_path, {
        "collection_id": collection_id, "dataset_id": dataset_id, "run_id": report["run_id"], "table_id": table_id,
        "source_file_hash": bronze_profile["file"]["file_hash"], "silver_file_hash": silver_profile["file"]["file_hash"],
        "quarantine_file_hash": file_hash(quarantine), "source_row_id": "1-based ordinal in the parsed table",
        "source_table": bronze_profile["file"]["table_origin"], "source_sheet": bronze_profile["file"].get("sheet"),
        "source_component_path": bronze_profile["file"].get("component_path"),
        "source_component_hash": bronze_profile["file"].get("component_file_hash"),
        "input_schema": bronze_profile["schema"], "output_schema": silver_profile["schema"], "rules": rules,
        "column_mapping": column_mapping,
        "versions": report["versions"], "row_events": paths["row_events"], "changed_cells": changed_cells,
        "changed_rows": changed_rows, "quarantine_rows": table["quarantine_rows"],
        "started_at": report["started_at"], "finished_at": timestamp(), "status": "SUCCESS",
        "row_identity_verified": True,
    })
    paths["lineage"] = artifact(lineage_path)
    lineage = {"processing_timestamp": report["started_at"], "dataset_version": report["version"]}
    with timed("scoring"):
        trust, records = score_table(
            db, table, bronze_profile, silver_profile, config, scoring, report, lineage,
            {"transformation_history": paths["lineage"], "input_output_mapping": column_mapping},
        )
    preview_path = root / "reports/processing" / base / (table_id + "_preview.json")
    write_json(preview_path, {
        "bronze": {"headers": bronze_profile["column_names"], "rows": preview(table["bronze"])},
        "silver": {"headers": silver_profile["column_names"], "rows": preview(silver)},
    })
    paths["preview"] = artifact(preview_path)
    metrics = compare(bronze_profile, silver_profile)
    return {
        "id": table_id, "dataset_id": dataset_id, "name": table["name"], "status": "SUCCESS",
        "schema": bronze_profile["schema"], "bronze_rows": bronze_profile["row_count"], "silver_rows": rows,
        "column_count": bronze_profile["column_count"], "modified_rows": changed_rows, "modified_cells": changed_cells,
        "quarantine_rows": table["quarantine_rows"], "validation_issue_count": issues,
        "artifacts": paths, "metrics": metrics, "applied_rules": rules,
        "trust_score_evaluation": trust, "_scoring_records": records,
        "comparison": differences(metrics, changed_cells, changed_rows, table["quarantine_rows"]),
    }

