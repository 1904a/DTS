"""Verify a completed import using its submitted files and on-disk artifacts."""

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile

import duckdb
import polars as pl

from pipeline.inputs import ROW_ID
from pipeline.storage import ROOT, file_hash, scan, sql_name, write_json


def verify(root, report_path, original=None, verify_csv=False):
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if report["status"] not in {"SUCCESS", "PARTIAL_SUCCESS", "CACHED"}:
        raise ValueError("A completed collection is required")
    result = {"collection_id": report["collection_id"], "run_id": report["run_id"], "source_status": report["status"],
              "source_errors": report["errors"], "files": [], "tables": [], "detected_candidates": len(report["relationships"])}
    for artifact in report["manifest"]:
        path = root / artifact["path"]
        assert path.stat().st_size == artifact["size"], artifact["path"]
        if "sha256" in artifact:
            assert file_hash(path) == artifact["sha256"], artifact["path"]
    for info in report["inputs"]:
        manifest = json.loads((root / info["manifest_path"]).read_text(encoding="utf-8"))
        assert manifest["collection_id"] == report["collection_id"]
        assert manifest["dataset_id"] == info["dataset_id"]
        if not info.get("bronze_path"):
            continue
        bronze = root / info["bronze_path"]
        assert file_hash(bronze) == info["file_hash"]
        if original:
            assert file_hash(original) == file_hash(bronze)
        if info["extracted_files"]:
            with ZipFile(bronze) as archive:
                for member in info["extracted_files"]:
                    local = root / member["path"]
                    assert file_hash(local) == member["file_hash"]
                    if member["parent"] == info["file_name"]:
                        relative = member["member"].removeprefix(info["file_name"] + "/")
                        with archive.open(relative, "r") as stream:
                            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
                        assert checksum == member["file_hash"]
        result["files"].append({"dataset_id": info["dataset_id"], "file_hash_verified": True,
                                "extracted_files_verified": len(info["extracted_files"])})
    inputs = {item["dataset_id"]: item for item in report["inputs"]}
    with duckdb.connect() as db:
        for table in report["tables"]:
            paths = {key: root / value for key, value in table["artifacts"].items()}
            b = json.loads(paths["bronze_metadata"].read_text(encoding="utf-8"))
            s = json.loads(paths["silver_metadata"].read_text(encoding="utf-8"))
            lineage = json.loads(paths["lineage"].read_text(encoding="utf-8"))
            assert b["schema"] and s["schema"]
            assert file_hash(paths["silver"]) == lineage["silver_file_hash"]
            assert file_hash(paths["quarantine"]) == lineage["quarantine_file_hash"]
            actual_silver = pl.scan_parquet(paths["silver"]).select(pl.len()).collect().item()
            actual_quarantine = pl.scan_parquet(paths["quarantine"]).select(pl.len()).collect().item()
            row = sql_name(ROW_ID)
            aggregate = db.execute(f"SELECT count(*),count(DISTINCT {row}),min({row}),max({row}) FROM "
                                   f"(SELECT {row} FROM {scan(paths['silver'])} UNION ALL "
                                   f"SELECT {row} FROM {scan(paths['quarantine'])})").fetchall()[0]
            count = b["row_count"]
            assert aggregate == (count, count, 1, count)
            assert count == actual_silver + actual_quarantine
            assert (actual_silver, actual_quarantine) == (s["row_count"], table["quarantine_rows"])
            assert lineage["row_identity_verified"] and lineage["table_id"] == table["id"]
            if verify_csv and b["file"]["file_format"] in {"csv", "tsv"}:
                member = b["file"].get("component_path")
                source = root / (member or inputs[table["dataset_id"]]["bronze_path"])
                with io.TextIOWrapper(source.open("rb"), encoding=b["file"]["encoding"], newline="") as stream:
                    rows = sum(1 for _ in csv.reader(stream, delimiter=b["file"]["delimiter"], strict=True))
                assert rows - int(b["file"].get("has_header", False)) == count
            result["tables"].append({"table_id": table["id"], "bronze_rows": count,
                                     "silver_rows": actual_silver, "quarantine_rows": actual_quarantine,
                                     "verified": True})
    result["total_rows"] = sum(table["bronze_rows"] for table in result["tables"])
    result["status"] = "PASS"
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--original", type=Path)
    parser.add_argument("--verify-csv", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    result = verify(args.root.resolve(), args.report.resolve(), args.original, args.verify_csv)
    if args.output:
        write_json(args.output, result)
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

