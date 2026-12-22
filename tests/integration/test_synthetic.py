import json
from pathlib import Path

import duckdb
import polars as pl
import pytest

from pipeline.orchestrator import process_dataset
from pipeline.storage import file_hash
from tests.evaluate import confirmed_config
from tests.generators.generate import generate


@pytest.mark.parametrize("domain", ["general", "healthcare"])
def test_synthetic_e2e_without_truth(tmp_path, monkeypatch, domain):
    fixture = generate(tmp_path / "data", 200, domain=domain,
                       rates={"missing_values": .05, "outliers": .05, "ambiguous_dates": .05,
                              "padded_identifiers": .05})
    root = tmp_path / "work"
    original_open = Path.open
    truth_names = {"expected_schema.json", "expected_relationships.json", "expected_results.json",
                   "injected_errors.json", "generation_config.yaml"}

    def guarded_open(self, *args, **kwargs):
        if self.name in truth_names:
            raise AssertionError(f"Pipeline attempted to access test truth: {self.name}")
        return original_open(self, *args, **kwargs)

    with monkeypatch.context() as context:
        context.setattr(Path, "open", guarded_open)
        report = process_dataset(fixture["corrupted"], root=root)
        assert report["status"] == "SUCCESS", report["errors"]
        reused = process_dataset(fixture["corrupted"], root=root)
        assert reused["status"] == "CACHED" and reused["run_id"] == report["run_id"]
    if domain == "general":
        assert report["relationships"] == []
    else:
        assert len(report["tables"]) == 5
    for file, source in zip(fixture["corrupted"], report["inputs"], strict=True):
        assert file_hash(file) == file_hash(root / source["bronze_path"])
    for table in report["tables"]:
        assert table["bronze_rows"] == table["silver_rows"] + table["quarantine_rows"]
        assert table["quarantine_rows"] == 0
        files = table["artifacts"]
        silver = pl.read_parquet(root / files["silver"])
        assert silver["__dts_row_id"].n_unique() == table["silver_rows"]
        with duckdb.connect() as db:
            assert db.execute("SELECT count(*) FROM read_parquet(?)", [str(root / files["silver"])]).fetchall() == [
                (table["silver_rows"],)
            ]
        for key in ("bronze_metadata", "silver_metadata", "lineage"):
            assert json.loads((root / files[key]).read_text(encoding="utf-8"))
        assert silver["event_date"].cast(pl.String).is_in(["01/02/2024"]).any()
        assert silver[silver.columns[1]][0].startswith("000")
        money = "revenue" if domain == "general" else "amount"
        assert silver[money].is_null().any() and silver[money].cast(pl.Float64, strict=False).max() > 999_000_000
    confirmed = confirmed_config(tmp_path / "confirmed", domain)
    versioned = process_dataset(fixture["corrupted"], confirmed, root=root)
    assert versioned["status"] == "SUCCESS", versioned["errors"]
    assert versioned["run_id"] != report["run_id"]


def test_corrupt_file_does_not_crash(tmp_path):
    fault = tmp_path / "corrupt.parquet"
    fault.write_bytes(b"PAR1broken")
    output = process_dataset(fault, root=tmp_path / "workspace")
    assert output["status"] == "FAILED"
    assert output["tables"] == []
    assert output["errors"]

