from itertools import chain

import pytest

from scoring.domain_classifier import classify
from scoring.metadata_adapter import Evidence
from scoring.manual_review import REVIEW_DEFINITIONS
from scoring.policy_loader import load_policies
from scoring.rule_engine import METHODS, evaluate as evaluate_rule
from scoring.scoring_engine import blocker, evaluate, group_records, merge_records


def policy_sample():
    rules = {
        "X.test": {"rule_id": "X.test", "name": "test", "metadata_required": ["test"],
                   "method": "ratio", "version": "1", "automation": "AUTO",
                   "enabled": True, "score_min": 0, "score_max": 100},
        "Y.test": {"rule_id": "Y.test", "name": "other", "metadata_required": ["other"],
                   "method": "ratio", "version": "1", "automation": "AUTO",
                   "enabled": True, "score_min": 0, "score_max": 100},
    }
    dims = [{"criterion_id": key, "criterion_name": key, "source_weight": weight, "rules": [f"{key}.test"]}
            for key, weight in [("X", 80), ("Y", 20)]]
    return {"policies": {"general": {"version": "1", "display_name": "General", "dimensions": dims}},
            "rules": rules, "rules_version": "1", "fingerprint": "fixture", "thresholds": {}}


@pytest.mark.parametrize(
    "data,other,blocked,status,expected",
    [
        (100, 100, False, "ASSESSED", (100, 100, 100, 100, 100, 100)),
        (90, None, False, "PROVISIONAL", (72, 80, 90, None, 72, 92)),
        (None, None, False, "INSUFFICIENT_EVIDENCE", (0, 0, None, None, 0, 100)),
        (100, 100, True, "BLOCKED", (100, 100, 100, None, 100, 100)),
    ],
)
def test_score_states(data, other, blocked, status, expected):
    evidence = Evidence("test", "table")
    evidence.count("test", data, 100)
    evidence.count("other", other, 100)
    blockers = [blocker("TEST", "table", "Test blocker")] if blocked else []
    result = evaluate(policy_sample(), "general", evidence.records, {}, blockers)
    assert result["status"] == status
    got = (result["supported_points"], result["coverage"], result["assessed_score"], result["score"],
           result["score_bounds"]["min"], result["score_bounds"]["max"])
    for value, target in zip(got, expected, strict=True):
        assert value is None if target is None else value == pytest.approx(target)
    assert bool(result["blockers"]) == blocked


def test_only_not_applicable_weight_is_redistributed():
    evidence = Evidence("test", "table")
    evidence.count("test", 90, 100)
    evidence.put("other", state="NOT_APPLICABLE", reason="Outside the documented scope.")
    result = evaluate(policy_sample(), "general", evidence.records, {})
    x, y = (dim["rules"][0] for dim in result["dimensions"])
    assert (x["effective_weight"], y["effective_weight"]) == (100, 0)
    assert result["score"] == pytest.approx(90)
    evidence.put("test", state="NOT_APPLICABLE", reason="Outside the documented scope.")
    empty = evaluate(policy_sample(), "general", evidence.records, {})
    assert empty["status"] == "INSUFFICIENT_EVIDENCE"
    assert empty["score"] is None


def test_formula_examples_and_declared_document_absence():
    inv = METHODS["inverse_ratio"][0]
    assert inv({"numerator": 500, "denominator": 10000}, {}, {}) == 95
    assert inv({"numerator": 100, "denominator": 1000}, {}, {}) == 90
    assert inv({"numerator": 0, "denominator": 0}, {}, {}) is None
    tvd = METHODS["distribution_distance"][0]
    assert tvd({"observed": {"a": 0.75, "b": 0.25}, "reference": {"a": 0.5, "b": 0.5}}, {}, {}) == 75
    assert METHODS["expected_count"][0]({"actual": 10, "expected": 0}, {}, {}) is None
    config = load_policies()
    rule = config["rules"]["G.dataset_title"]
    evidence = Evidence("test", "table")
    evidence.put("title", source="document", verified_absence=True)
    assert evaluate_rule(rule, evidence.records, {}, 3)["score"] == 0
    assert evaluate_rule(rule, {}, {}, 3)["score"] is None


def test_configured_weights_and_required_rule_definitions():
    config = load_policies()
    for domain, policy in config["policies"].items():
        result = evaluate(config, domain, {}, {})
        rules = list(chain.from_iterable(dim["rules"] for dim in result["dimensions"]))
        assert sum(rule["original_weight"] for rule in rules) == pytest.approx(100)
        assert all(rule["evidence_state"] == "UNKNOWN" for rule in rules)
        for dim in result["dimensions"]:
            assert all(rule["original_weight"] == pytest.approx(dim["normalized_weight"] / len(dim["rules"]))
                       for rule in dim["rules"])
    assert set(config["policies"]) == {"general", "healthcare", "finance"}
    assert len(config["rules"]) == 54
    assert set(config["rules"]) == set(REVIEW_DEFINITIONS)


def test_finance_timeliness_contributes_at_the_new_weight():
    config = load_policies()
    evidence = Evidence("test", "table")
    evidence.put("age_days", 200)
    evidence.count("period_gaps", 1, 4)
    evidence.count("cadence", 2, 4)
    result = evaluate(config, "finance", evidence.records, {})
    assert result["policy_version"] == "1.1"
    assert [item["criterion_id"] for item in result["dimensions"]] == ["B1", "B2", "B3", "B4", "B5", "B6"]
    timeliness = result["dimensions"][2]
    assert [rule["score"] for rule in timeliness["rules"]] == [100, 75, 50]
    assert timeliness["score"] == pytest.approx(75)
    assert result["coverage"] == pytest.approx(36.4)
    assert result["supported_points"] == pytest.approx(27.3)


def test_general_policy_allocates_metadata_across_four_dimensions():
    config = load_policies()
    evidence = Evidence("test", "table")
    evidence.put("title", "Dataset")
    evidence.put("dataset_version", "revision")
    evidence.count("cell_missing", 5, 100)
    evidence.put("authorization_evidence", True)
    result = evaluate(config, "general", evidence.records, {})
    assert result["policy_version"] == "1.3"
    assert [(dim["criterion_id"], dim["source_weight"], len(dim["rules"])) for dim in result["dimensions"]] == [
        ("G", 25, 4), ("L", 20, 5), ("Q", 30, 5), ("C", 25, 5),
    ]
    shares = [25 / 4, 20 / 5, 30 / 5, 25 / 5]
    assert result["coverage"] == pytest.approx(sum(shares))
    assert result["supported_points"] == pytest.approx(sum(shares) - shares[2] * 0.05)
    assert result["score"] is None


def test_classifier_checks_diversity_margin_and_override():
    settings = load_policies()["thresholds"]["classifier"]
    assert classify({"column_name": ["patient_id"]}, settings)["selected_policy"] == "general"
    result = classify({"table_name": ["bệnh viện"], "column_name": ["patient", "diagnosis", "treatment"]}, settings)
    assert result["selected_policy"] == "healthcare"
    mixed = classify({"table_name": ["patient_transaction"], "column_name": ["diagnosis", "treatment", "balance", "account"]},
                     settings)
    assert mixed["selected_policy"] == "general"
    assert classify({}, settings, "finance")["selected_policy"] == "finance"
    assert classify({"table_name": ["orders"], "column_name": ["order", "product", "customer"]},
                    {**settings, "keywords": {**settings["keywords"], "ecommerce": ["order", "orders", "product", "customer"]}}
                    )["selected_policy"] == "general"
    with pytest.raises(ValueError):
        classify({}, settings, "research")


def test_group_pooling_recomputes_ratio_and_keeps_unknown():
    one, two = Evidence("one", "test"), Evidence("two", "test")
    one.count("test", 1, 10)
    two.count("test", 81, 90)
    one.count("other", 1, 1)
    tables = [{"_scoring_records": {"final": item.records}} for item in (one, two)]
    pooled = group_records(tables, "group")
    assert pooled["test"]["normalized_value"] == {"numerator": 82, "denominator": 100}
    assert "other" not in pooled


def test_merge_uses_source_metadata_and_a_single_observation_per_measure():
    raw, clean = Evidence("test/bronze", "table"), Evidence("test/silver", "table")
    raw.count("test", 50, 100)
    clean.count("test", 40, 40)
    raw.count("other", 5, 10)
    clean.put("other", reason="Unavailable in Silver")
    raw.put("file_format", True, original="csv")
    clean.put("file_format", True, original="parquet")
    clean.put("sha256", "Only the generated snapshot has a checksum")
    merged = merge_records(raw.records, clean.records)
    assert merged["test"]["selected_layer"] == "silver"
    assert merged["test"]["normalized_value"] == {"numerator": 40, "denominator": 40}
    assert merged["other"]["selected_layer"] == "bronze"
    assert merged["file_format"]["original_value"] == "csv"
    assert "sha256" not in merged
    result = evaluate(policy_sample(), "general", merged, {})
    assert result["score"] == pytest.approx(90)



def test_unknown_is_not_zero_and_declared_evidence_is_not_direct():
    config = load_policies()
    rule = config["rules"]["C.pii_protection"]
    assert evaluate_rule({**rule, "missing_evidence_behavior": "zero"}, {}, {}, 5)["score"] is None
    e = Evidence("test", "table")
    e.put("pii_protection", False, source="registry", method="verified_record")
    measured = evaluate_rule(rule, e.records, {}, 5)
    assert measured["score"] == 0 and measured["evidence_basis"] == "attested"
    e.put("pii_protection", source="registry", method="declared_documentation", verified_absence=True)
    absent = evaluate_rule(rule, e.records, {}, 5)
    assert absent["score"] == 0 and absent["evidence_basis"] == "attested"


def test_manual_zero_unknown_clear_and_conditional_total():
    from scoring.manual_review import apply_assessments
    e = Evidence("test", "table")
    e.count("test", 90, 100, source="snapshot.full_scan+declared_contract")
    initial = evaluate(policy_sample(), "general", e.records, {})
    assert initial["evidence_coverage"] == pytest.approx(
        {"direct": 0, "conditional": 80, "attested": 0, "user": 0, "unknown": 20})
    reviewed = apply_assessments(initial, {"Y.test": 0})
    assert reviewed["status"] == "CONDITIONAL"
    assert reviewed["conditional_score"] == pytest.approx(72)
    assert reviewed["score"] is None and reviewed["final_trust_score"] is None
    assert reviewed["manual_assessment_count"] == 1
    assert reviewed["evidence_coverage"]["user"] == pytest.approx(20)
    cleared = apply_assessments(reviewed, {"Y.test": None})
    assert cleared["status"] == "PROVISIONAL"
    assert cleared["conditional_score"] is None
    assert cleared["dimensions"][1]["rules"][0] == initial["dimensions"][1]["rules"][0]
    assert cleared["dimensions"][0]["score"] == pytest.approx(90)
    assert apply_assessments(reviewed, {})["manual_assessment_count"] == 1
    blocked = evaluate(policy_sample(), "general", e.records, {}, [blocker("X", "t", "x")])
    with pytest.raises(ValueError):
        apply_assessments(blocked, {"Y.test": 1})
    assert initial["dimensions"][1]["rules"][0]["score"] is None


def test_group_never_promotes_declared_or_estimated_evidence_to_direct():
    one, two = Evidence("one", "test"), Evidence("two", "test")
    one.count("test", 1, 10)
    two.count("test", 81, 90, basis="conditional")
    pooled = group_records([{"_scoring_records": {"final": e.records}} for e in (one, two)], "group")
    assert pooled["test"]["evidence_basis"] == "conditional"
