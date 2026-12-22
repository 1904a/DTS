"""Reproducible, bounded evaluation; output aggregate evidence only.

Run: python -m tests.targeted_experiments --output experiments/run.json
Optional: --original-report ... --clean-report ... (DTS JSON reports)
          --olist-original-dir ... --olist-clean-dir ... (local extracted CSVs)
No network access. Synthetic data and row-level reports live in temporary workspace.
"""
from __future__ import annotations

import argparse
from collections import Counter
from decimal import Decimal
from importlib.metadata import version
import json
import platform
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb
import psutil

from pipeline.orchestrator import process_dataset
from pipeline.storage import file_hash
from .evaluate import evaluate_fixture
from .generators.generate import generate

RATES = {
    "missing_values": .05,
    "exact_duplicates": .03,
    "invalid_types": .02,
    "whitespace_errors": .03,
    "primary_key_violations": .02,
    "foreign_key_violations": .02,
    "business_rule_violations": .02,
    "duplicate_composite_key": .02,
}
COUNT_METRICS = ("row_count", "missing_count", "duplicate_row_count", "file_size")


def report_summary(report):
    if report["status"] not in {"SUCCESS", "CACHED"}:
        raise ValueError(f"Report is not successful: {report['status']}")
    tables = report["tables"]
    result = {"status": report["status"], "tables": len(tables),
              "bronze_rows": sum(t["bronze_rows"] for t in tables),
              "silver_rows": sum(t["silver_rows"] for t in tables),
              "quarantine_rows": sum(t["quarantine_rows"] for t in tables),
              "input_bytes": report["total_bytes"],
              "elapsed_seconds": report.get("duration_seconds"),
              "sampled_peak_rss_bytes": report.get("rss_sample_peak_bytes"),
              "stage_seconds": report.get("timings_seconds", {}),
              "relationship_candidates": len(report.get("relationships", [])),
              "relationship_confirmed": sum(bool(r.get("confirmed")) for r in report.get("relationships", [])),
              "coverage_by_table": [t["trust_score_evaluation"]["final"]["coverage"]
                                    for t in tables],
              "score_status_counts": dict(Counter(t["trust_score_evaluation"]["final"]["status"]
                                                   for t in tables))}
    for layer in ("bronze", "silver"):
        result[layer] = {}
        for metric in COUNT_METRICS:
            values = [t["metrics"][layer].get(metric, {}) for t in tables]
            if values and all(x.get("value") is not None and x.get("status") == "exact" for x in values):
                result[layer][metric] = sum(x["value"] for x in values)
            else:
                result[layer][metric] = None
    result["row_conservation"] = all(t["bronze_rows"] == t["silver_rows"] + t["quarantine_rows"] for t in tables)
    return result


def synthetic_experiment(root, rows=1000, seed=42):
    fixture = generate(root / "fixture", rows, seed, domain="healthcare", rates=RATES)
    clean_run = process_dataset(fixture["clean"], root=root / "clean")
    dirty_run = process_dataset(fixture["corrupted"], root=root / "dirty")
    for files, report, workspace in (
        (fixture["clean"], clean_run, root / "clean"),
        (fixture["corrupted"], dirty_run, root / "dirty"),
    ):
        if report["status"] != "SUCCESS":
            raise RuntimeError(f"Synthetic pipeline failed: {report['errors']}")
        before = {file_hash(file) for file in files}
        after = {file_hash(workspace / source["bronze_path"]) for source in report["inputs"]}
        if before != after:
            raise AssertionError("Bronze source hashes not preserved")
    metrics, schemas, relationships, _, evaluations = evaluate_fixture(fixture["root"], root / "evaluation", "healthcare")
    return {"seed": seed, "rows_per_fixture_total": rows, "domain": "healthcare",
            "injection_rates": RATES,
            "actual_injected_changes": fixture["expected"]["actual_injections"],
            "clean_fixture": report_summary(clean_run),
            "corrupted_fixture": report_summary(dirty_run),
            "error_detection_by_category": metrics,
            "relationship_detection": relationships,
            "schema_accuracy": {mode: {"columns": len(items),
                  "dtype_accuracy": sum(x["dtype_correct"] for x in items) / len(items),
                  "semantic_accuracy": sum(x["semantic_correct"] for x in items) / len(items)}
                for mode in ("automatic", "configured") if (items := [x for x in schemas if x["mode"] == mode])},
            "evaluation_resources": [{k: v for k, v in x.items() if k != "run_id"} for x in evaluations],
            "bronze_hash_preserved": True}


def reconciliation(connection):
    # Use fixed decimal currency. Comparison reference is the payment table itself,
    # NOT an independent accounting ledger. LEFT JOIN preserves unpaid orders.
    connection.execute("""CREATE TEMP VIEW cohort AS
        SELECT order_id FROM orders WHERE order_status='delivered'""")
    connection.execute("""CREATE TEMP VIEW payment_reference AS
        SELECT cohort.order_id, sum(try_cast(p.payment_value AS DECIMAL(18,2))) amount,
               count(p.order_id) AS payments
        FROM cohort LEFT JOIN payments p USING(order_id) GROUP BY cohort.order_id""")
    connection.execute("""CREATE TEMP VIEW raw_join AS
        SELECT cohort.order_id, sum(try_cast(p.payment_value AS DECIMAL(18,2))) amount
        FROM cohort JOIN items i USING(order_id) JOIN payments p USING(order_id)
        GROUP BY cohort.order_id""")
    connection.execute("""CREATE TEMP VIEW corrected AS
        WITH p AS (SELECT order_id,sum(try_cast(payment_value AS DECIMAL(18,2))) amount FROM payments GROUP BY order_id),
             i AS (SELECT order_id,count(*) item_count FROM items GROUP BY order_id)
        SELECT cohort.order_id,p.amount FROM cohort LEFT JOIN p USING(order_id) LEFT JOIN i USING(order_id)""")
    values = connection.execute("""SELECT count(*),count(*) FILTER(WHERE b.payments=0),
        count(*) FILTER(WHERE b.payments>0 AND r.order_id IS NULL),
        count(*) FILTER(WHERE r.order_id IS NOT NULL AND b.amount IS DISTINCT FROM r.amount),
        coalesce(sum(b.amount),0), coalesce(sum(r.amount),0),
        coalesce(sum(greatest(coalesce(r.amount,0)-coalesce(b.amount,0),0)),0),
        coalesce(sum(greatest(coalesce(b.amount,0)-coalesce(r.amount,0),0)),0)
        FROM payment_reference b LEFT JOIN raw_join r USING(order_id)""").fetchall()[0]
    checks = connection.execute("""SELECT count(*) FROM payment_reference b FULL JOIN corrected c USING(order_id)
          WHERE b.order_id IS NULL OR c.order_id IS NULL OR b.amount IS DISTINCT FROM c.amount""").fetchall()[0][0]
    labels = ("delivered_orders", "without_payment", "paid_orders_omitted_raw", "matched_orders_wrong_raw",
              "reference_amount", "raw_amount", "overstated_amount", "understated_amount")
    result = {k: str(v) if isinstance(v, Decimal) else v for k, v in zip(labels, values, strict=True)}
    result["corrected_order_discrepancies"] = checks
    return result


def toy_join():
    with duckdb.connect() as db:
        db.execute("""CREATE TABLE orders AS SELECT * FROM (VALUES
            ('A','delivered'),('B','delivered'),('C','delivered')) t(order_id,order_status)""")
        db.execute("""CREATE TABLE items AS SELECT * FROM (VALUES
            ('A','1'),('A','2'),('B','1')) t(order_id,item_id)""")
        db.execute("""CREATE TABLE payments AS SELECT * FROM (VALUES
            ('A','60'),('A','40'),('B','50'),('C','100')) t(order_id,payment_value)""")
        return reconciliation(db)


def olist_join(directory):
    directory = directory.resolve(strict=True)
    names = {"orders": "olist_orders_dataset.csv", "items": "olist_order_items_dataset.csv",
             "payments": "olist_order_payments_dataset.csv"}
    with duckdb.connect() as db:
        for table, name in names.items():
            # File parameter sent directly to DuckDB; no path interpolated as SQL.
            file = directory / name
            if not file.is_file():
                raise FileNotFoundError(file)
            db.read_csv(str(file), all_varchar=True).create_view(table)
        # Fail instead of silently changing cohort grain if supplied dataset isn't Olist-like.
        if db.execute("SELECT count(*) != count(DISTINCT order_id) FROM orders").fetchall()[0][0]:
            raise ValueError("Expected unique non-null order_id in orders")
        if db.execute("""SELECT count(*) FROM payments WHERE payment_value IS NULL OR
                          try_cast(payment_value AS DECIMAL(18,2)) IS NULL""").fetchall()[0][0]:
            raise ValueError("Invalid payment value; reference amount not reliable")
        result = reconciliation(db)
        reviews = directory / "olist_order_reviews_dataset.csv"
        if reviews.is_file():
            db.read_csv(str(reviews), all_varchar=True).create_view("reviews")
            result["review_rating_histogram"] = {str(k): n for k, n in db.execute(
                "SELECT review_score,count(*) FROM reviews GROUP BY review_score ORDER BY review_score").fetchall()}
            result["review_text_present"] = db.execute(
                "SELECT count(*) FILTER(WHERE review_comment_message IS NOT NULL AND trim(review_comment_message) <> '') FROM reviews").fetchall()[0][0]
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rows", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--original-report", type=Path)
    parser.add_argument("--clean-report", type=Path)
    parser.add_argument("--olist-original-dir", type=Path)
    parser.add_argument("--olist-clean-dir", type=Path)
    args = parser.parse_args(argv)
    if not 100 <= args.rows <= 10000:
        parser.error("--rows must be between 100 and 10000 for bounded evaluation")
    with TemporaryDirectory(prefix="dts-targeted-experiment-") as temporary:
        result = {"environment": {"python": platform.python_version(), "platform": platform.system(),
                    "machine": platform.machine(), "logical_cpu": psutil.cpu_count(),
                    "libraries": {k: version(k) for k in ("polars", "duckdb", "pyarrow", "Faker")}},
                  "synthetic": synthetic_experiment(Path(temporary), args.rows, args.seed),
                  "toy_join": toy_join()}
        for key, path in (("original_pipeline", args.original_report), ("clean_pipeline", args.clean_report)):
            if path:
                result[key] = report_summary(json.loads(path.read_text(encoding="utf-8")))
        for key, path in (("original_join", args.olist_original_dir), ("clean_join", args.olist_clean_dir)):
            if path:
                result[key] = olist_join(path)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
