"""Translate pipeline artifacts into inputs for the independent scoring engine."""

import csv
import json
from pathlib import PurePosixPath

import duckdb
import polars as pl

from scoring.domain_classifier import classify
from scoring.domain_rules import technical_columns
from scoring.evidence_collector import collect, registered_evidence
from scoring.metadata_adapter import Evidence
from scoring.scoring_engine import blocker, detect_blockers, evaluate, merge_records

from .inputs import inspect_input
from .storage import scan, sql_name
from .validation import enabled


def uploaded_descriptor(profile, component, root):
    declarations, field_docs, references = {}, {}, []
    for item in profile["file"].get("extracted_files", []):
        member = item["member"]
        name = PurePosixPath(member).name.casefold()
        if item.get("role") != "documentation" or not (
                name == "datapackage.json" or name.endswith(".metadata.json")):
            continue
        path = root / item["path"]
        try:
            if path.stat().st_size > 1024 * 1024:
                continue
            descriptor = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if not isinstance(descriptor, dict):
            continue
        directory = member.rsplit("/", 1)[0]
        resource = {}
        if name == "datapackage.json":
            resources = descriptor.get("resources")
            if not isinstance(resources, list):
                continue
            for candidate in resources:
                if isinstance(candidate, dict) and isinstance(candidate.get("path"), str):
                    candidate_name = candidate["path"].removeprefix("./")
                    if component == directory + "/" + candidate_name:
                        resource = candidate
                        break
            if not resource:
                continue
        elif member[:-len(".metadata.json")] != component:
            continue
        references.append(member)
        details = {**descriptor, **resource}
        for key in ("title", "description", "homepage", "sources", "licenses", "owner_name", "publisher", "identifier",
                    "scheme", "usage_example", "data_dictionary"):
            if details.get(key):
                declarations.setdefault("persistent_identifier" if key == "identifier" else key, details[key])
        if isinstance(resource.get("path"), str):
            declarations["descriptor.path"] = resource["path"]
        if isinstance(details.get("schema"), dict):
            declared = details["schema"]
            declarations["documented_schema"] = declared
            if "missingValues" in declared:
                declarations["documented_missing_values"] = declared["missingValues"]
            raw_fields = declared.get("fields")
            fields = {field["name"]: field for field in (raw_fields if isinstance(raw_fields, list) else [])
                      if isinstance(field, dict) and isinstance(field.get("name"), str)}
            for field in profile["schema"]:
                original = field["original_column_name"]
                if original in fields:
                    field_docs[field["normalized_column_name"]] = fields[original]
    return {"source": "uploaded_descriptor:" + " + ".join(references),
            "metadata": declarations, "column_metadata": field_docs} if references else {}


def configure(tables, relations, config, bundle, dataset_name, override, root):
    lookup = {alias: table for table in tables for alias in (table["id"], table["name"])}
    refs = [ref for rule in enabled(config, "validation") if rule["condition"] == "foreign_key"
            for ref in rule["parameters"].get("references", [])
            if ref["source_table"] in lookup and ref["target_table"] in lookup]
    for ref in refs:
        origin, target = lookup[ref["source_table"]], lookup[ref["target_table"]]
        links = {"source_table_id": origin["id"], "target_table_id": target["id"],
                 "source_column": ref["source_column"], "target_column": ref["target_column"]}
        match = next((item for item in relations if all(item.get(k) == v for k, v in links.items())), None)
        if match is None:
            match = {**links, "source_table": origin["name"], "target_table": target["name"],
                     "relationship_type": "Configured Reference", "confidence_score": 1.0}
            relations.append(match)
        match["confirmed"] = True
        match["confirmation_source"] = "pipeline.validation.configuration"
    for table in tables:
        table["scoring_lookup"] = lookup
        profile = table["profile"]
        uploaded = uploaded_descriptor(profile, table["original_name"], root)
        registry = registered_evidence(bundle, profile, table["name"])
        fields = profile["schema"]
        related = [item for item in relations if table["id"] in (item["source_table_id"], item["target_table_id"])]
        table["domain_classification"] = classify({
            "dataset_name": [dataset_name], "table_name": [table["name"].split("/")[-1]],
            "column_name": [field["normalized_column_name"] for field in fields],
            "semantic_type": [field["semantic_type"] for field in fields if field["semantic_type"] != "Unknown"],
            "description": [registry.get("metadata", {}).get("description")
                            or uploaded.get("metadata", {}).get("description")],
            "data_pattern": [item for field in fields for item in field.get("inference_evidence", {}).get("sample_type_counts", {})],
            "relationships": [item[key] for item in related for key in ("source_column", "target_column")],
        }, bundle["thresholds"]["classifier"], override)
        pack = bundle["domain_packs"][table["domain_classification"]["selected_policy"]]
        registry = registry or registered_evidence({"evidence": pack}, profile, table["name"])
        declared = uploaded.get("metadata", {}).get("documented_schema", {})
        descriptions = {name: item["description"].strip() for name, item in uploaded.get("column_metadata", {}).items()
                        if isinstance(item.get("description"), str) and item["description"].strip()}
        if (pack["descriptor_checks"]["dictionary_from_descriptions"] and descriptions
                and all(field["normalized_column_name"] in descriptions for field in fields)):
            uploaded["metadata"].setdefault("data_dictionary", descriptions)
        table["scoring_entry"] = {
            **uploaded, **registry,
            "metadata": {**uploaded.get("metadata", {}), **registry.get("metadata", {})},
            "_uploaded_metadata": sorted(set(uploaded.get("metadata", {})) - set(registry.get("metadata", {}))),
            "_uploaded_source": uploaded.get("source"),
            "_declared_columns": technical_columns(pack, declared, fields, bundle["thresholds"]["formats"]),
        }


def rejected_structure(path, config, snapshot_id, scope):
    evidence = Evidence(snapshot_id, scope)
    if not path or not path.is_file():
        return evidence
    try:
        fmt, options = inspect_input(path, config["inference"])
        if fmt not in {"csv", "tsv"}:
            return evidence
        with path.open(encoding=options["encoding"], newline="") as stream:
            records = csv.reader(stream, delimiter=options["delimiter"], strict=True)
            first = next(records, None)
            if first is None:
                return evidence
            width = len(first)
            parsed, malformed = (0 if options["has_header"] else 1), 0
            while True:
                try:
                    row = next(records)
                except StopIteration:
                    break
                except csv.Error:
                    malformed += 1
                    continue
                if row and len(row) != width:
                    malformed += 1
                else:
                    parsed += 1
        evidence.count("structural_rows", malformed, parsed + malformed, source="source.full_delimited_validation")
        if malformed:
            evidence.put("file_format", False, original=fmt, source="source.full_delimited_validation")
    except (OSError, ValueError, csv.Error):
        pass
    return evidence


def confirmed_checks(db, table, path, layer, config):
    counts = {}
    names = {table["id"], table["name"]}
    for rule in enabled(config, "validation"):
        params = rule["parameters"]
        if rule["condition"] == "primary_key":
            for alias, keys in params.get("tables", {}).items():
                if alias not in names:
                    continue
                keys = [keys] if isinstance(keys, str) else keys
                partition = ", ".join(map(sql_name, keys))
                missing = " OR ".join(f"{col} IS NULL OR trim(try_cast({col} AS VARCHAR))=''"
                                      for col in map(sql_name, keys))
                missing_rows, repeated, total = db.execute(
                    f"SELECT count(*) FILTER (WHERE missing), count(*) FILTER (WHERE n>1 AND NOT missing), count(*) "
                    f"FROM (SELECT ({missing}) missing, count(*) OVER (PARTITION BY {partition}) n FROM {scan(path)})"
                ).fetchone()
                counts["primary_key"] = {"numerator": total - missing_rows - repeated, "denominator": total,
                                         "columns": keys, "null_rows": missing_rows, "duplicate_rows": repeated}
        elif rule["condition"] == "foreign_key":
            current = counts.setdefault("reference_keys", {"numerator": 0, "denominator": 0})
            for ref in params.get("references", []):
                target = table["scoring_lookup"].get(ref["target_table"])
                if ref["source_table"] not in names or not target:
                    continue
                source_col, target_col = map(sql_name, [ref["source_column"], ref["target_column"]])
                passed, checked = db.execute(
                    f"SELECT count(b.matched), count(*) FROM {scan(path)} a LEFT JOIN "
                    f"(SELECT DISTINCT CAST({target_col} AS VARCHAR) key_value, 1 matched FROM {scan(target[layer])}) b "
                    f"ON CAST(a.{source_col} AS VARCHAR)=b.key_value WHERE a.{source_col} IS NOT NULL"
                ).fetchone()
                current["numerator"] += passed
                current["denominator"] += checked
    return {key: value for key, value in counts.items() if value["denominator"]}


def snapshot_evidence(db, table, profile, layer, config, bundle, report, lineage):
    path = table[layer]
    classification = table["domain_classification"]
    entry = table["scoring_entry"]
    ctx = {"scope": "table", "snapshot": layer, "table_id": table["id"], "dataset_id": table["dataset_id"],
           "snapshot_id": f"{report['run_id']}/{table['id']}/{layer}", "reference_date": report["reference_date"],
           "domain_classification": classification, "source_name": table["original_name"],
           "require_source_integrity": entry.get("confirmed") is True and entry.get("require_source_integrity") is True,
           "violation_count": profile["quality"]["invalid_count"]["value"]}
    try:
        local = {**ctx, "lineage": lineage, "confirmed_checks": confirmed_checks(db, table, path, layer, config)}
        evidence, violations = collect(path, profile, config, bundle["mapping"], bundle["thresholds"], local, entry)
    except (ValueError, OSError, pl.exceptions.PolarsError, duckdb.Error, TypeError) as exc:
        return {}, [], f"Lỗi kỹ thuật khi thu thập metadata {layer}: {type(exc).__name__}: {str(exc)[:200]}"
    blockers = detect_blockers(evidence, ctx, violations, bundle["thresholds"])
    for rule in enabled(config, "validation"):
        if rule["condition"] != "confirmed_business" or not bundle["thresholds"]["blockers"]["mandatory_constraint"]:
            continue
        source = table["events"].finish()
        count = db.execute(f"SELECT count(DISTINCT source_row_id) FROM {source} "
                           "WHERE phase=? AND rule_id=? AND severity='CRITICAL'", [layer, rule["rule_id"]]).fetchone()[0]
        if count:
            blockers.append(blocker("MANDATORY_CONSTRAINT", table["id"], "Sửa quy tắc bắt buộc trong data contract.",
                                    count, evidence=rule["rule_id"]))
    for dimension in bundle["policies"][classification["selected_policy"]]["dimensions"]:
        for rule_id in dimension["rules"]:
            for name in bundle["rules"][rule_id]["metadata_required"]:
                if name not in evidence.records:
                    evidence.put(name, source="evidence_collection", reason=f"Chưa có nguồn phù hợp cho {name}.")
    return evidence.records, blockers, None


def score_table(db, table, bronze, silver, config, bundle, report, lineage, transformation):
    raw, raw_blockers, raw_error = snapshot_evidence(
        db, table, bronze, "bronze", config, bundle, report, lineage,
    )
    clean, clean_blockers, clean_error = snapshot_evidence(
        db, table, silver, "silver", config, bundle, report, {**lineage, **transformation},
    )
    records = merge_records(raw, clean)
    classification = table["domain_classification"]
    ctx = {"scope": "table", "snapshot": "final", "table_id": table["id"], "dataset_id": table["dataset_id"],
           "snapshot_id": f"{report['run_id']}/{table['id']}/final", "reference_date": report["reference_date"],
           "domain_classification": classification, "source_name": table["original_name"]}
    blockers = [dict(item, evidence_layer=layer) for layer, findings in
                (("bronze", raw_blockers), ("silver", clean_blockers)) for item in findings]
    final = evaluate(bundle, classification["selected_policy"], records, ctx, blockers)
    if raw_error or clean_error:
        final.update(status="FAILED", score=None, final_trust_score=None, conditional_score=None)
        final["warnings"].extend(error for error in (raw_error, clean_error) if error)
    return {"final": final}, {"final": records, "bronze": raw, "silver": clean}
