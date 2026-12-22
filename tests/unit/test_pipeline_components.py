import json
from hashlib import sha256

import duckdb
import polars as pl
import pytest

from pipeline.cleaning import marker_mask, outlier_bounds, safe_expression
from pipeline.ingestion import detect_format
from pipeline.inputs import ROW_ID, inspect_input, names_for
from pipeline.lineage import Events
from pipeline.orchestrator import valid_cache
from pipeline.profiling import duplicate_candidates, profile, scan
from pipeline.quarantine import split
from pipeline.relationships import candidate_relationships
from pipeline.schema_detection import infer_schema
from pipeline.semantic_detection import derive_semantics
from pipeline.storage import file_hash, read_config
from pipeline.validation import configured_constraints, evaluate


@pytest.fixture
def config():
    return read_config()


def test_file_encoding_delimiter_and_hash(tmp_path, config):
    path = tmp_path / "text.bin"
    data = "h;v\nhello;8\n".encode("utf-16")
    path.write_bytes(data)
    fmt, options = inspect_input(path, config["inference"])
    assert (fmt, options["delimiter"], options["encoding"]) == ("csv", ";", "utf-16")
    assert file_hash(path) == sha256(data).hexdigest()
    parquet = tmp_path / "source.bin"
    pl.DataFrame({"id": [1]}).write_parquet(parquet)
    assert detect_format(parquet) == "parquet"
    path.write_bytes(b"\x00\x00")
    with pytest.raises(ValueError):
        inspect_input(path, config["inference"])


def test_schema_semantics_missing_and_safe_cast(config):
    frame = pl.DataFrame({"email": ["one@test.invalid", "two@test.invalid"], "id": ["0001", "0002"],
                          "integer": ["123", "9999999999999999999999999999"]})
    fields = infer_schema(frame.lazy(), names_for(frame.columns), frame, config["inference"])
    derive_semantics(fields, frame, config["semantic"])
    assert [f["semantic_type"] for f in fields[:2]] == ["Email", "Identifier"]
    assert fields[1]["inferred_dtype"] == "String"
    _, invalid, _ = safe_expression(frame.lazy(), fields[2], config["inference"])
    assert frame.select(invalid).to_series().to_list() == [False, True]
    blanks = pl.DataFrame({"v": [None, " ", " N/A ", "ok"]})
    assert blanks.select(marker_mask(pl.col("v"), {"markers": ["", "n/a"]})).to_series().to_list() == [
        False, True, True, False
    ]


@pytest.mark.parametrize("method", ["iqr", "z_score", "modified_z_score", "domain"])
def test_outlier_bounds(config, method):
    sample = pl.DataFrame({"amount": [4, 5, 6, 4, 5, 6, 4, 5, 6, 500]})
    fields = [{"inferred_dtype": "Integer", "semantic_type": "Price", "inference_confidence": 1,
               "normalized_column_name": "amount"}]
    rule = {"parameters": {"method": method, "min": 0, "max": 30, "factor": 1.5},
            "applicable_types": ["Integer"], "confidence_threshold": .9}
    low, high = outlier_bounds(sample, fields, rule)["amount"]
    assert low < 5 < high < 500


def test_metadata_duplicates_and_relationships(tmp_path, config):
    path = tmp_path / "first.parquet"
    parent = pl.DataFrame({ROW_ID: [1, 2], "parent_id": ["01", "02"]})
    parent.write_parquet(path)
    fields = infer_schema(parent.lazy(), names_for(["parent_id"]), parent, config["inference"])
    derive_semantics(fields, parent, config["semantic"])
    child_path = tmp_path / "second.parquet"
    child = pl.DataFrame({ROW_ID: [1, 2, 3], "parent_id": ["01", "01", "02"]})
    child.write_parquet(child_path)
    children = [dict(fields[0])]
    with duckdb.connect() as db:
        prof = profile(db, path, fields, parent, config)
        child_prof = profile(db, child_path, children, child, config)
        assert child_prof["quality"]["duplicate_row_count"]["value"] == 1
        assert child_prof["statistics"]["parent_id"]["mean"]["status"] == "not_applicable"
        assert db.execute(duplicate_candidates(scan(child_path), ['"parent_id"']) +
                          "SELECT count(*) FROM candidates").fetchall() == [(2,)]
        matches = candidate_relationships(db, [
            {"id": "parent", "name": "parent", "profile": prof, "bronze": path},
            {"id": "child", "name": "child", "profile": child_prof, "bronze": child_path},
        ], config)
        assert len(matches) == 1 and matches[0]["relationship_type"] == "One-to-Many"


def test_cache_manifest_and_versioned_lineage_quarantine(tmp_path, config):
    datum = tmp_path / "datum.txt"
    datum.write_bytes(b"first")
    report = tmp_path / "manifest.json"
    report.write_text(json.dumps({"manifest": [{"path": "datum.txt", "size": 5}]}), encoding="utf-8")
    assert valid_cache(tmp_path, "manifest.json")
    datum.write_bytes(b"modified")
    assert valid_cache(tmp_path, "manifest.json") is None

    path = tmp_path / "stage.parquet"
    source = pl.DataFrame({ROW_ID: [1, 2, 3], "amount": ["7", "-1", "15"]})
    source.write_parquet(path)
    with duckdb.connect() as db:
        events = Events(db, tmp_path / "events", "dataset", "run", "table", "example.csv")
        fields = infer_schema(source.lazy(), names_for(["amount"]), source, config["inference"])
        derive_semantics(fields, source, config["semantic"])
        table = {"name": "example.csv", "id": "table", "events": events, "bronze": path, "transformed": path,
                 "profile": {"row_count": 3, "column_names": ["amount"], "schema": fields}}
        config["validation"]["rules"].append({"rule_id": "domain_confirmed", "condition": "confirmed_business",
                                              "parameters": {"checks": [{"table": "table", "column": "amount", "min": 0}]},
                                              "severity": "ERROR", "action": "QUARANTINE", "version": "3"})
        configured_constraints([table], "transformed", "transformed", config)
        evaluate(table, path, source, events, "bronze", config)
        ledger = pl.read_parquet(tmp_path / "events" / "000000.parquet")
        assert ledger.select("source_row_id", "rule_version", "original_ref").row(0) == (2, "3", "bronze/table/2/amount")
        silver, quarantine = tmp_path / "silver.parquet", tmp_path / "quarantine.parquet"
        assert split(db, table, events.finish(), silver, quarantine, "dataset", "run") == 1
        assert pl.read_parquet(quarantine)[ROW_ID].to_list() == [2]
        assert set(pl.read_parquet(silver)[ROW_ID].to_list()) == {1, 3}

