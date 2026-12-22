"""Deterministic scoring methods and one result schema for all rules."""

from math import isfinite
from .metadata_adapter import record_basis, weakest_basis
import re

def numeric(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and isfinite(value)


def ratio(value, rule, _):
    if not isinstance(value, dict):
        return None
    n, d = value.get(rule.get("numerator", "numerator")), value.get(rule.get("denominator", "denominator"))
    return 100 * n / d if numeric(n) and numeric(d) and 0 <= n <= d and d > 0 else None


def inverse_ratio(value, rule, settings):
    result = ratio(value, rule, settings)
    return None if result is None else 100 - result


def expected_count(value, _, __):
    n, d = value.get("actual"), value.get("expected")
    return 100 * max(0, 1 - abs(n - d) / d) if numeric(n) and numeric(d) and n >= 0 and d > 0 else None


def threshold(value, rule, settings):
    if isinstance(value, dict) and numeric(value.get("actual")) and numeric(value.get("expected")):
        return 100 * int(value["actual"] <= value["expected"])
    return next((item["score"] for item in settings[rule["threshold"]]
                 if item["max"] is None or value <= item["max"]), None) if numeric(value) else None


def in_range(value, rule, _):
    bounds = rule["range"]
    return 100 * int(bounds.get("min", -float("inf")) <= value <= bounds.get("max", float("inf"))) if numeric(value) else None


def boolean(value, _, __):
    return 100 * int(value) if isinstance(value, bool) else None


def evidence_based(value, rule, settings):
    return ratio(value, rule, settings) if isinstance(value, dict) else boolean(value, rule, settings)


def presence(value, _, __):
    if isinstance(value, str):
        return 100 * int(bool(value.strip()))
    if isinstance(value, (dict, tuple, list)):
        return 100 * int(bool(value))
    return 100 if numeric(value) or value is True else 0 if value is False else None


def checksum(value, _, __):
    if isinstance(value, str):
        return 100 if re.fullmatch(r"[0-9a-fA-F]{64}", value) else None
    if not isinstance(value, dict):
        return None
    local, source = value.get("local"), value.get("expected")
    if not all(isinstance(item, str) and re.fullmatch(r"[0-9a-fA-F]{64}", item) for item in (local, source)):
        return None
    return 100 * int(local.casefold() == source.casefold())


def distribution_distance(value, rule, settings):
    if "numerator" in value:
        return ratio(value, rule, settings)
    observed, reference = value.get("observed"), value.get("reference")
    if not isinstance(observed, dict) or not isinstance(reference, dict):
        return None
    if any(not numeric(x) or x < 0 for values in (observed, reference) for x in values.values()):
        return None
    if not all(abs(sum(values.values()) - 1) < 1e-8 for values in (observed, reference)):
        return None
    distance = sum(abs(observed.get(key, 0) - reference.get(key, 0)) for key in observed.keys() | reference.keys()) / 2
    return 100 * (1 - distance)


METHODS = {
    "ratio": (ratio, "100 × passed / checked"),
    "inverse_ratio": (inverse_ratio, "100 × (1 − affected / checked)"),
    "threshold": (threshold, "Điểm theo ngưỡng đã cấu hình"),
    "range": (in_range, "100 nếu nằm trong khoảng đã khai báo, 0 nếu ngoài khoảng"),
    "boolean": (boolean, "100 nếu đạt, 0 nếu vi phạm"),
    "presence": (presence, "100 nếu có, 0 nếu đã xác minh thiếu"),
    "distribution_distance": (distribution_distance, "100 × (1 − TVD) hoặc 100 × số hợp lệ / số kiểm tra"),
    "evidence_based": (evidence_based, "Kết quả xác minh đạt/vi phạm hoặc 100 × số đạt / số kiểm tra"),
    "custom": (expected_count, "100 × max(0, 1 − |actual − expected| / expected)"),
    "expected_count": (expected_count, "100 × max(0, 1 − |actual − expected| / expected)"),
    "checksum": (checksum, "Kiểm tra SHA-256 hoặc so khớp checksum nguồn đã xác minh"),
}


def evaluate(rule, records, settings, original_weight):
    name = rule["metadata_required"][0]
    evidence = records.get(name, {})
    value = evidence.get("normalized_value")
    state = evidence.get("evidence_state", "UNKNOWN")
    method, formula = METHODS[rule["method"]]
    expected = (settings.get(rule.get("threshold")) if rule["method"] == "threshold" else rule.get("range"))
    if isinstance(value, dict) and "expected" in value:
        expected = value["expected"]
    score = None
    if not rule["enabled"]:
        state, reason = "NOT_APPLICABLE", "Quy tắc đã được tắt trong chính sách."
    elif state == "NOT_APPLICABLE":
        reason = evidence["reason"]
    else:
        eligible = state == "AVAILABLE" and all(records.get(key, {}).get("evidence_state") == "AVAILABLE"
                                               for key in rule["metadata_required"])
        if eligible and (value is not None or evidence.get("verified_absence")):
            score = 0 if evidence.get("verified_absence") and rule["method"] in {"presence", "evidence_based"} else (
                method(value, rule, settings) if value is not None else None)
        if score is None:
            state = "UNKNOWN"
            reason = evidence.get("reason") or f"Thiếu bằng chứng hợp lệ cho {name}."
        else:
            state = "ASSESSED"
            score = max(rule["score_min"], min(rule["score_max"], score))
            reason = f"{rule['name']} đạt {score:.6g}/100 theo phép đo {name}."
    affected = None
    if state == "ASSESSED" and isinstance(value, dict) and "numerator" in value:
        if rule["method"] == "inverse_ratio":
            affected = value["numerator"]
        elif rule["method"] in {"ratio", "distribution_distance", "evidence_based"}:
            affected = value["denominator"] - value["numerator"]
        if affected is not None:
            reason += f" Có {affected} trên {value['denominator']} đơn vị không đạt."
    recommendation = None
    if state == "UNKNOWN":
        recommendation = f"Bổ sung bằng chứng {name} trong phạm vi áp dụng."
    elif state == "ASSESSED" and score < 100:
        recommendation = f"Kiểm tra và xử lý các trường hợp vi phạm {name}."
    basis = (weakest_basis(record_basis(records[key]) for key in rule["metadata_required"])
             if state == "ASSESSED" else "not_applicable" if state == "NOT_APPLICABLE" else "unknown")
    if state == "ASSESSED" and rule["automation"] == "EXTERNAL" and basis == "direct":
        basis = "attested"
    return {"rule_id": rule["rule_id"], "rule_version": rule["version"], "metadata_name": rule["name"],
            "metadata_required": rule["metadata_required"], "metadata_value": value, "expected_value": expected,
            "formula": formula, "original_weight": original_weight, "score": score, "evidence_state": state,
            "evidence_source": evidence.get("source"), "evidence_layer": evidence.get("selected_layer"),
            "affected_count": affected, "evidence_basis": basis,
            "score_basis": ("user_declaration" if evidence.get("source") == "user_form" else "evidence")
            if state == "ASSESSED" else None,
            "explanation": reason, "recommendation": recommendation, "automation": rule["automation"]}
