from pathlib import Path

from tests.targeted_experiments import olist_join, report_summary, toy_join


def test_join_reconciliation_detects_canceling_order_errors():
    # Raw and reference grand totals coincide by accident; per-order checks reveal failures.
    result = toy_join()
    assert result == {
        "delivered_orders": 3, "without_payment": 0, "paid_orders_omitted_raw": 1,
        "matched_orders_wrong_raw": 1, "reference_amount": "250.00", "raw_amount": "250.00",
        "overstated_amount": "100.00", "understated_amount": "100.00",
        "corrected_order_discrepancies": 0,
    }


def test_olist_query_uses_same_cohort_and_exact_decimal(tmp_path: Path):
    (tmp_path / "olist_orders_dataset.csv").write_text(
        "order_id,order_status\nA,delivered\nB,delivered\nC,canceled\n")
    (tmp_path / "olist_order_items_dataset.csv").write_text(
        "order_id,item_id\nA,1\nA,2\nC,1\n")
    (tmp_path / "olist_order_payments_dataset.csv").write_text(
        "order_id,payment_value\nA,1.10\nA,2.20\nC,5.00\n")
    (tmp_path / "olist_order_reviews_dataset.csv").write_text(
        "review_score,review_comment_message\n5,good\n4,\n")
    result = olist_join(tmp_path)
    assert result["delivered_orders"] == 2
    assert result["without_payment"] == 1
    assert result["reference_amount"] == "3.30"
    assert result["raw_amount"] == "6.60"
    assert result["overstated_amount"] == "3.30"
    assert result["understated_amount"] == "0.00"
    assert result["corrected_order_discrepancies"] == 0
    assert result["review_text_present"] == 1
    assert result["review_rating_histogram"] == {"4": 1, "5": 1}


def test_report_summary_retains_unknown_instead_of_treating_missing_as_zero():
    table = {"bronze_rows": 2, "silver_rows": 2, "quarantine_rows": 0,
             "metrics": {layer: {"row_count": {"status": "exact", "value": 2},
                                   "missing_count": {"status": "insufficient_information", "value": None}}
                         for layer in ("bronze", "silver")},
             "trust_score_evaluation": {"final": {"status": "PROVISIONAL", "coverage": 12.0}}}
    result = report_summary({"status": "SUCCESS", "tables": [table], "total_bytes": 20})
    assert result["row_conservation"] is True
    assert result["bronze"]["missing_count"] is None
    assert result["silver"]["duplicate_row_count"] is None
    assert result["bronze"]["row_count"] == 2
