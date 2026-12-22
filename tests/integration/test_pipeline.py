import json
import sqlite3
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import openpyxl
import polars as pl
import pytest
import yaml
import xlwt

from pipeline.inputs import ROW_ID
from pipeline.orchestrator import process_dataset
from pipeline.storage import ROOT, file_hash


def csv_source(tmp_path):
    file = tmp_path / "orders.csv"
    file.write_text(
        "Order ID,Amount,Date,Email\n001,5.20,2024-02-01,a@example.org\n"
        "002,3.10,01/02/2024,b@example.org\n002,3.10,01/02/2024,b@example.org\n"
        "003,0.02,2024-02-03,\n", encoding="utf-8",
    )
    return file


def copy_config(tmp_path):
    cfg = tmp_path / "rules"
    cfg.mkdir()
    for path in (ROOT / "configs").glob("*.yaml"):
        (cfg / path.name).write_bytes(path.read_bytes())
    return cfg


def test_pipeline_cache_lineage_and_versioning(tmp_path):
    source = csv_source(tmp_path)
    root = tmp_path / "workspace"
    first = process_dataset(source, root=root)
    assert first["status"] == "SUCCESS", first["errors"]
    assert file_hash(source) == file_hash(root / first["inputs"][0]["bronze_path"])
    assert process_dataset(source, root=root)["run_id"] == first["run_id"]
    assert process_dataset(source, root=root)["status"] == "CACHED"
    table = first["tables"][0]
    final = table["trust_score_evaluation"]["final"]
    assert final["status"] == "PROVISIONAL"
    assert final["domain"] == "general"
    rules = {rule["rule_id"]: rule for dim in final["dimensions"] for rule in dim["rules"]}
    assert rules["Q.missing_ratio"]["score"] == pytest.approx(93.75)
    assert rules["Q.duplicate_ratio"]["score"] == 75
    assert rules["Q.schema_error_ratio"]["evidence_state"] == "UNKNOWN"
    assert rules["Q.schema_error_ratio"]["effective_weight"] == pytest.approx(30 / 5)
    assert sum(item["effective_weight"] for item in rules.values()) == pytest.approx(100)
    assert "data_trust_score" not in table["comparison"]
    assert rules["Q.missing_ratio"]["evidence_layer"] == "silver"
    assert rules["Q.structural_error_ratio"]["evidence_layer"] == "bronze"
    score_export = json.loads((root / first["exports"]["trust_score"]).read_text(encoding="utf-8"))
    assert {"bronze", "silver", "comparison"}.isdisjoint(score_export["tables"][0])
    assert score_export["final"]["score"] == final["score"] == first["data_trust_score"]["value"]
    assert final["snapshot_id"].endswith("/final")
    with sqlite3.connect(root / "database/pipeline.db") as index:
        assert index.execute("SELECT layer FROM scoring_runs").fetchall() == [("final",)]
        assert index.execute("SELECT count(*) FROM scoring_history").fetchone()[0] == 3
    silver_path = root / table["artifacts"]["silver"]
    silver = pl.read_parquet(silver_path)
    assert silver["order_id"].to_list() == ["001", "002", "002", "003"]
    assert silver.schema["amount"].is_decimal()
    assert silver["date"][1] == "01/02/2024"
    lineage = json.loads((root / table["artifacts"]["lineage"]).read_text(encoding="utf-8"))
    assert lineage["row_identity_verified"]
    assert lineage["silver_file_hash"] == file_hash(silver_path)
    cfg = copy_config(tmp_path)
    rules = yaml.safe_load((cfg / "cleaning_rules.yaml").read_text(encoding="utf-8"))
    duplicate = next(rule for rule in rules["rules"] if rule["rule_id"] == "exact_duplicate")
    duplicate["action"] = "QUARANTINE"
    (cfg / "cleaning_rules.yaml").write_text(yaml.safe_dump(rules), encoding="utf-8")
    second = process_dataset(source, cfg / "pipeline.yaml", root=root)
    assert second["status"] == "SUCCESS", second["errors"]
    assert second["run_id"] != first["run_id"]
    assert silver_path.exists()
    table = second["tables"][0]
    assert table["bronze_rows"] == table["silver_rows"] + table["quarantine_rows"] == 4
    assert pl.read_parquet(root / table["artifacts"]["silver"])[ROW_ID].to_list() == [1, 2, 4]
    dropped = pl.read_parquet(root / table["artifacts"]["quarantine"])
    assert dropped[ROW_ID].to_list() == [3]
    assert dropped["rules"].to_list() == [["exact_duplicate"]]
    assert dropped["original_record"].struct.field("order_id").to_list() == ["002"]
    silver_path.unlink()
    assert process_dataset(source, root=root)["run_id"] != first["run_id"]


def test_zip_multisheet_and_relationship(tmp_path):
    root = tmp_path / "workspace"
    workbook = openpyxl.Workbook()
    first = workbook.active
    first.title = "Customers"
    first.append(["Customer ID", "Age"])
    first.append(["001", 23])
    first.append(["002", 56])
    second = workbook.create_sheet("Visits")
    second.append(["Customer ID", "Amount"])
    second.append(["001", 1.25])
    second.append(["001", 4.56])
    second.append(["002", 7.00])
    stream = BytesIO()
    workbook.save(stream)
    bundle = tmp_path / "bundle.zip"
    documentation = {"README.md": "# About this bundle\n", "folder/data_documentation.MARKDOWN": "| A | B |\n|---|---|\n"}
    with ZipFile(bundle, "w") as archive:
        archive.writestr("folder/book.xlsx", stream.getvalue())
        archive.writestr("folder/log.ndjson", '{"code":"z","flag":true}\n{"code":"x","flag":false}\n')
        for name, text in documentation.items():
            archive.writestr(name, text)
    report = process_dataset(bundle, root=root)
    assert report["status"] == "SUCCESS", report["errors"]
    assert len(report["tables"]) == 3
    assert not report["errors"]
    kept = {entry["member"].removeprefix("bundle.zip/"): (root / entry["path"]).read_bytes()
            for entry in report["inputs"][0]["extracted_files"] if entry["role"] == "documentation"}
    assert kept == {name: text.encode("utf-8") for name, text in documentation.items()}
    assert any(relation["relationship_type"] == "One-to-Many"
               and relation["matching_ratio"] == 1 and not relation["confirmed"]
               for relation in report["relationships"])


def test_partial_failure_retains_bronze(tmp_path):
    source = csv_source(tmp_path)
    empty = tmp_path / "empty.csv"
    empty.touch()
    root = tmp_path / "workspace"
    result = process_dataset([source, empty], root=root)
    assert result["status"] == "PARTIAL_SUCCESS", result["errors"]
    assert len(result["tables"]) == 1
    assert (root / result["inputs"][1]["bronze_path"]).exists()
    failed = process_dataset(empty, root=root)
    assert failed["status"] == "FAILED"
    assert not (root / "data/silver" / failed["dataset_id"] / failed["run_id"]).exists()
    with sqlite3.connect(root / "database/pipeline.db") as db:
        assert db.execute("SELECT count(*) FROM pipeline_runs WHERE status='FAILED'").fetchone()[0] == 1


def test_scoring_excludes_encoding_for_parquet(tmp_path):
    source = tmp_path / "items.parquet"
    pl.DataFrame({"name": ["apple", "orange"], "quantity": [2, 3]}).write_parquet(source)
    report = process_dataset(source, root=tmp_path / "workspace", scoring_domain="healthcare")
    assert report["status"] == "SUCCESS", report["errors"]
    final = report["tables"][0]["trust_score_evaluation"]["final"]
    rules = {rule["rule_id"]: rule for dim in final["dimensions"] for rule in dim["rules"]}
    assert rules["H3.encoding"]["evidence_state"] == "NOT_APPLICABLE"
    assert rules["H3.encoding"]["effective_weight"] == 0
    assert rules["H3.encoding"]["score"] is None
    assert sum(item["effective_weight"] for item in rules.values()) == pytest.approx(100)
    assert final["score"] is None


def test_domain_scores_follow_new_policy_and_cache_separately(tmp_path):
    source = csv_source(tmp_path)
    root = tmp_path / "workspace"
    expected = {
        "general": ([25, 20, 30, 25], 19),
        "healthcare": ([26.4, 25.4, 25.1, 23.1], 18),
        "finance": ([22.9, 13.3, 36.4, 8.4, 8.4, 10.6], 17),
    }
    runs = set()
    for domain, (weights, size) in expected.items():
        report = process_dataset(source, root=root, scoring_domain=domain)
        assert report["status"] == "SUCCESS", report["errors"]
        assert report["scoring_domain"] == report["trust_score_evaluation"]["final"]["domain"] == domain
        runs.add(report["run_id"])
        final = report["trust_score_evaluation"]["final"]
        assert final["status"] == "PROVISIONAL", final["warnings"]
        assert [item["source_weight"] for item in final["dimensions"]] == weights
        assert sum(len(item["rules"]) for item in final["dimensions"]) == size
        assert sum(item["effective_weight"] for item in final["dimensions"]) == pytest.approx(100)
    assert len(runs) == len(expected)
    cached = process_dataset(source, root=root, scoring_domain="finance")
    assert cached["status"] == "CACHED"
    assert cached["trust_score_evaluation"]["final"]["domain"] == "finance"


def test_archive_path_is_rejected(tmp_path):
    archive = tmp_path / "unsafe.zip"
    with ZipFile(archive, "w") as bundle:
        bundle.writestr("../out.csv", "a\n1\n")
    result = process_dataset(archive, root=tmp_path / "workspace")
    assert result["status"] == "FAILED"
    assert any("Unsafe ZIP member path" in error["message"] for error in result["errors"])
    assert not (tmp_path / "out.csv").exists()


def test_mixed_zip_automatically_scores_each_table(tmp_path):
    source = tmp_path / "mixed.zip"
    with ZipFile(source, "w") as archive:
        archive.writestr("hospital_patients.csv", "patient_id,diagnosis,treatment\n001,A01,PlanA\n002,B02,PlanB\n")
        archive.writestr("product_orders.csv", "order_id,product,customer,shipment\n01,Book,A,Mail\n02,Pen,B,Mail\n")
    result = process_dataset(source, root=tmp_path / "workspace")
    assert result["status"] == "SUCCESS", result["errors"]
    overall = result["trust_score_evaluation"]
    assert overall["domain_counts"] == {"healthcare": 1, "general": 1}
    assert overall["dataset_group_count"] == 0
    assert "final" not in overall
    assert all(table["trust_score_evaluation"]["final"]["status"] == "PROVISIONAL" for table in result["tables"])


def test_descriptor_and_verified_contract_have_separate_evidence(tmp_path):
    archive = tmp_path / "bundle.zip"
    with ZipFile(archive, "w") as bundle:
        bundle.writestr("products.csv", "product_id,price\n001,3.5\n001,-1.1\n")
        bundle.writestr("datapackage.json", json.dumps({
            "title": "Declared product catalog", "resources": [{"path": "products.csv", "schema": {"fields": [
                {"name": "product_id", "type": "string", "description": "Product identifier"},
                {"name": "price", "type": "decimal", "description": "Listed price"},
            ]}}],
            "source_verified": True, "verified_evidence": {"source_verified": {"verified": True, "value": True}},
        }))
    config = copy_config(tmp_path)
    rules = config / "scoring"
    rules.mkdir()
    (rules / "evidence.json").write_text(json.dumps({"datasets": {file_hash(archive): {
        "source": "contract-fixture", "confirmed": True, "contract": {
            "expected_row_count": 4, "primary_key": ["product_id"],
            "columns": {"price": {"min": 0, "mandatory": True}},
        },
    }}}), encoding="utf-8")
    root = tmp_path / "workspace"
    general = process_dataset(archive, config / "pipeline.yaml", root=root, scoring_domain="general")
    assert general["status"] == "SUCCESS", general["errors"]
    table = general["tables"][0]
    assert len(general["tables"]) == 1
    final = table["trust_score_evaluation"]["final"]
    outcome = {rule["rule_id"]: rule for dim in final["dimensions"] for rule in dim["rules"]}
    assert outcome["G.dataset_title"]["score"] == 100
    assert outcome["G.data_dictionary"]["score"] == 100
    assert outcome["L.source_verified"]["evidence_state"] == "UNKNOWN"
    assert final["status"] == "BLOCKED", final["warnings"]
    assert {item["blocker_id"] for item in final["blockers"]} == {
        "PRIMARY_KEY_DUPLICATE_ROWS", "MANDATORY_CONSTRAINT",
    }
    evidence = json.loads((root / table["artifacts"]["scoring_metadata_mapping"]).read_text(encoding="utf-8"))
    assert evidence["bronze"]["declared_minimum"]["normalized_value"]["numerator"] == 1
    assert evidence["bronze"]["expected_row_count"]["normalized_value"] == {"expected": 4, "actual": 2}
    assert evidence["bronze"]["title"]["source"].startswith("uploaded_descriptor:")


def test_finance_rule_pack_measures_declared_constraints_without_verifying_the_source(tmp_path):
    archive = tmp_path / "ledger.zip"
    descriptor = {"resources": [{"path": "ledger.csv", "schema": {"primaryKey": "transaction_id", "fields": [
        {"name": "transaction_id", "type": "string", "constraints": {"unique": True, "mandatory": True}},
        {"name": "amount", "type": "decimal", "constraints": {"minimum": 0, "maximum": 50, "precision": 2}},
        {"name": "contact", "type": "string", "format": "email"},
        {"name": "status", "type": "string", "constraints": {"enum": ["open", "closed"]}},
    ]}}]}
    with ZipFile(archive, "w") as bundle:
        bundle.writestr("ledger.csv", "transaction_id,amount,contact,status\n"
                        "TX01,1.25,a@example.org,open\nTX02,-1.00,b@example.org,open\n"
                        "TX02,99.999,broken,other\nTX03,10.50,c@example.org,closed\n")
        bundle.writestr("datapackage.json", json.dumps(descriptor))
    report = process_dataset(archive, root=tmp_path / "workspace", scoring_domain="finance")
    assert report["status"] == "SUCCESS", report["errors"]
    final = report["trust_score_evaluation"]["final"]
    assert final["blockers"] == []
    rules = {rule["rule_id"]: rule for dim in final["dimensions"] for rule in dim["rules"]}
    for key in ("B2.minimum", "B2.maximum", "B2.precision", "B2.categorical_distribution",
                "B5.unique_ratio", "B6.field_formats"):
        assert rules[key]["score"] == pytest.approx(75)
        assert "uploaded_descriptor:" in rules[key]["evidence_source"]
    assert rules["B1.primary_key_integrity"]["evidence_state"] == "UNKNOWN"
    assert rules["B2.precision"]["evidence_layer"] == "bronze"


def test_healthcare_rule_pack_loads_confirmed_contract_by_hash(tmp_path):
    source = tmp_path / "measurements.csv"
    source.write_text("sample,count\nA,5\nB,10\n", encoding="utf-8")
    config = copy_config(tmp_path)
    scoring = config / "scoring"
    scoring.mkdir()
    pack_path = scoring / "healthcare.rules.yaml"
    pack = yaml.safe_load((ROOT / "configs/scoring/healthcare.rules.yaml").read_text(encoding="utf-8"))
    pack["datasets"] = {file_hash(source): {"source": "fixture contract", "confirmed": True,
                        "contract": {"expected_row_count": 4, "columns": {"count": {"min": 0}}}}}
    pack_path.write_text(yaml.safe_dump(pack), encoding="utf-8")
    report = process_dataset(source, config / "pipeline.yaml", root=tmp_path / "workspace", scoring_domain="healthcare")
    assert report["status"] == "SUCCESS", report["errors"]
    final = report["trust_score_evaluation"]["final"]
    rules = {rule["rule_id"]: rule for dim in final["dimensions"] for rule in dim["rules"]}
    assert rules["H2.expected_row_count"]["score"] == 50
    assert rules["H2.expected_row_count"]["evidence_source"] == "fixture contract"
    assert rules["H1.minimum"]["score"] == 100


@pytest.mark.parametrize("name, source", [
    ("data.tsv", "col\tvalue\nfoo\t3\nbar\t8\n"),
    ("data.json", '[{"value":21},{"value":42,"other":true}]'),
    ("data.jsonl", '{"value":21}\n{"value":42,"other":true}\n'),
])
def test_text_formats(tmp_path, name, source):
    file = tmp_path / name
    file.write_text(source, encoding="utf-16" if name.endswith(".tsv") else "utf-8")
    result = process_dataset(file, root=tmp_path / "workspace")
    assert result["status"] == "SUCCESS", result["errors"]
    assert result["tables"][0]["silver_rows"] == 2


def test_parquet_and_confirmed_fk(tmp_path):
    child = tmp_path / "child.parquet"
    parent = tmp_path / "parent.parquet"
    pl.DataFrame({"cid": [1, 2, 3], "parent_id": [1, 2, 9]}).write_parquet(child)
    pl.DataFrame({"parent_id": [1, 2]}).write_parquet(parent)
    cfg = copy_config(tmp_path)
    rules = yaml.safe_load((cfg / "validation_rules.yaml").read_text(encoding="utf-8"))
    fk = next(rule for rule in rules["rules"] if rule["condition"] == "foreign_key")
    fk["parameters"]["references"] = [{"source_table": child.name, "source_column": "parent_id",
                                          "target_table": parent.name, "target_column": "parent_id"}]
    fk["action"] = "QUARANTINE"
    (cfg / "validation_rules.yaml").write_text(yaml.safe_dump(rules), encoding="utf-8")
    result = process_dataset([child, parent], cfg / "pipeline.yaml", root=tmp_path / "workspace")
    assert result["status"] == "SUCCESS", result["errors"]
    item = result["tables"][0]
    assert item["quarantine_rows"] == 1
    assert item["metrics"]["bronze"]["foreign_key_violation_count"]["value"] == 1
    assert item["metrics"]["silver"]["foreign_key_violation_count"]["value"] == 0


def test_legacy_excel(tmp_path):
    file = tmp_path / "legacy.xls"
    workbook = xlwt.Workbook()
    sheet = workbook.add_sheet("Items")
    for i, row in enumerate([["Item ID", "Amount"], ["001", 1.75], ["002", 3.5]]):
        for j, value in enumerate(row):
            sheet.write(i, j, value)
    workbook.save(str(file))
    root = tmp_path / "workspace"
    result = process_dataset(file, root=root)
    assert result["status"] == "SUCCESS", result["errors"]
    silver = pl.read_parquet(root / result["tables"][0]["artifacts"]["silver"])
    assert silver["item_id"].to_list() == ["001", "002"]


def test_multiple_quarantine_rules_keep_one_record(tmp_path):
    source = tmp_path / "users.csv"
    source.write_text(
        "id,age,email\n" + "".join(f"{index},{index},user{index}@example.com\n" for index in range(1, 21))
        + "21,-1,bad\n", encoding="utf-8",
    )
    cfg = copy_config(tmp_path)
    rules = yaml.safe_load((cfg / "domain_rules.yaml").read_text(encoding="utf-8"))
    for rule in rules["rules"]:
        if rule["rule_id"] in {"email_format", "valid_age"}:
            rule["action"] = "QUARANTINE"
    (cfg / "domain_rules.yaml").write_text(yaml.safe_dump(rules), encoding="utf-8")
    root = tmp_path / "workspace"
    result = process_dataset(source, cfg / "pipeline.yaml", root=root)
    assert result["status"] == "SUCCESS", result["errors"]
    table = result["tables"][0]
    assert table["quarantine_rows"] == 1
    data = pl.read_parquet(root / table["artifacts"]["quarantine"])
    assert data[ROW_ID].to_list() == [21]
    assert data["rules"].to_list() == [["email_format", "valid_age"]]

