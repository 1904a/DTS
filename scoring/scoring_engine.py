"""Evaluate policy weights, blockers, snapshot comparison and collections."""

from collections import Counter, defaultdict
from math import fsum

from . import rule_engine
from .metadata_adapter import Evidence, record_basis, weakest_basis

SCORE_CONTRACT_VERSION = "2.1"


def blocker(code, table, description, count=None, column=None, evidence=None):
    return {"blocker_id": code, "severity": "CRITICAL", "description": description,
            "affected_table": table, "affected_column": column, "affected_rows": count,
            "evidence": evidence, "suggested_action": description}


def detect_blockers(evidence, ctx, checks, settings):
    found = []
    flags = settings["blockers"]
    table = ctx["table_id"]
    if flags["empty_dataset"] and evidence.value("row_count") == 0:
        found.append(blocker("EMPTY_DATASET", table, "Bổ sung bản ghi hợp lệ cho bảng.", 0, evidence="row_count"))
    primary = evidence.value("primary_key")
    if flags["primary_key"] and primary and primary["numerator"] < primary["denominator"]:
        for condition, description in (
            ("null_rows", "Sửa các dòng thiếu giá trị khóa chính đã xác nhận."),
            ("duplicate_rows", "Sửa các dòng trùng khóa chính đã xác nhận."),
        ):
            if primary.get(condition):
                found.append(blocker("PRIMARY_KEY_" + condition.upper(), table, description,
                                     primary[condition], primary.get("columns"), primary))
    checksum = evidence.value("source_checksum")
    if flags["checksum"] and ctx.get("require_source_integrity") and checksum and (
            rule_engine.checksum(checksum, {}, settings) == 0):
        found.append(blocker("SOURCE_CHECKSUM_MISMATCH", table, "Đối chiếu lại tệp với checksum nguồn đã xác minh.",
                             evidence="source_checksum"))
    if flags["mandatory_constraint"]:
        found.extend(blocker("MANDATORY_CONSTRAINT", table, "Sửa vi phạm ràng buộc bắt buộc đã khai báo.",
                             count, column, key) for key, column, count in checks)
    return found


def evaluate(bundle, domain, records, ctx, blockers=()):
    policy = bundle["policies"][domain]
    total = fsum(dim["source_weight"] for dim in policy["dimensions"])
    dimensions = []
    for dim in policy["dimensions"]:
        source_weight = dim["source_weight"]
        normalized = 100 * source_weight / total
        original = normalized / len(dim["rules"])
        rules = [rule_engine.evaluate(bundle["rules"][rid], records, bundle["thresholds"], original)
                 for rid in dim["rules"]]
        dimensions.append({**dim, "normalized_weight": normalized, "rules": rules})
    return {**ctx, "domain": domain, "domain_name": policy["display_name"], "policy_version": policy["version"],
            "rule_version": bundle["rules_version"], "policy_fingerprint": bundle["fingerprint"],
            "warnings": ["Có phép đo dựa vào kiểu hoặc ngữ nghĩa suy luận từ dữ liệu."]
            if any(item.get("is_estimated") for item in records.values()) else [],
            **summarize(dimensions, blockers)}


def evidence_coverage(rules, denominator=100):
    tiers = {key: 0.0 for key in ("direct", "conditional", "attested", "user", "unknown")}
    if denominator:
        for key in tiers:
            tiers[key] = 100 * fsum(rule["effective_weight"] for rule in rules
                                   if rule["evidence_basis"] == key) / denominator
    return tiers


def summarize(dimensions, blockers):
    rules = [rule for dim in dimensions for rule in dim["rules"]]
    applicable = [rule for rule in rules if rule["evidence_state"] != "NOT_APPLICABLE"]
    applicable_weight = fsum(rule["original_weight"] for rule in applicable)
    for rule in rules:
        weight = 100 * rule["original_weight"] / applicable_weight if (
            applicable_weight and rule["evidence_state"] != "NOT_APPLICABLE") else 0.0
        rule["effective_weight"] = weight
        rule["contribution"] = None if rule["evidence_state"] != "ASSESSED" else weight * rule["score"] / 100
        rule["lost_points"] = None if rule["contribution"] is None else weight - rule["contribution"]
    for dim in dimensions:
        assessed = [rule for rule in dim["rules"] if rule["evidence_state"] == "ASSESSED"]
        effective = fsum(rule["effective_weight"] for rule in dim["rules"])
        contribution = fsum(rule["contribution"] for rule in assessed)
        assessed_weight = fsum(rule["effective_weight"] for rule in assessed)
        dim_complete = bool(assessed) and not any(rule["evidence_state"] == "UNKNOWN" for rule in dim["rules"])
        dim_direct = all(rule["evidence_basis"] == "direct" for rule in assessed)
        dim.update(effective_weight=effective, supported_points=contribution,
                   score=100 * contribution / assessed_weight if assessed_weight else None,
                   assessed_score=100 * contribution / assessed_weight if assessed_weight else None,
                   coverage=100 * assessed_weight / effective if effective else 0,
                   evidence_coverage=evidence_coverage(dim["rules"], effective),
                   status=("NOT_APPLICABLE" if not effective else
                           ("ASSESSED" if dim_direct else "CONDITIONAL") if dim_complete else
                           "PROVISIONAL" if assessed else "INSUFFICIENT_EVIDENCE"))
    assessed = [rule for rule in applicable if rule["evidence_state"] == "ASSESSED"]
    coverage = min(100, fsum(rule["effective_weight"] for rule in assessed))
    supported = min(100, fsum(rule["contribution"] for rule in assessed))
    complete = bool(assessed) and len(assessed) == len(applicable)
    direct_complete = complete and all(rule["evidence_basis"] == "direct" for rule in assessed)
    status = ("BLOCKED" if blockers else ("ASSESSED" if direct_complete else "CONDITIONAL") if complete
              else "PROVISIONAL" if assessed else "INSUFFICIENT_EVIDENCE")
    missing = [{"rule_id": item["rule_id"], "metadata_name": item["metadata_name"],
                "metadata_required": item["metadata_required"], "weight": item["effective_weight"],
                "reason": item["explanation"]} for item in applicable if item["evidence_state"] == "UNKNOWN"]
    issues = sorted([dict(rule_id=item["rule_id"], metadata_name=item["metadata_name"],
                          affected_count=item["affected_count"], lost_points=item["lost_points"],
                          explanation=item["explanation"], recommendation=item["recommendation"])
                     for item in assessed if item["lost_points"] > 0],
                    key=lambda item: -item["lost_points"])
    recommendations = [{"rule_id": item["blocker_id"], "task": item["suggested_action"],
                        "potential_points": None, "severity": item["severity"]} for item in blockers]
    recommendations.extend(sorted([
        {"rule_id": item["rule_id"], "task": item["recommendation"],
         "potential_points": item["lost_points"], "severity": "WARNING"} for item in issues
    ] + [
        {"rule_id": item["rule_id"], "task": "Bổ sung " + ", ".join(item["metadata_required"]),
         "potential_points": item["weight"], "severity": "EVIDENCE"} for item in missing
    ], key=lambda item: -item["potential_points"]))
    return {"status": status, "score": supported if direct_complete and not blockers else None,
            "final_trust_score": supported if direct_complete and not blockers else None,
            "conditional_score": supported if complete and not direct_complete and not blockers else None,
            "evidence_coverage": evidence_coverage(applicable), "supported_points": supported,
            "coverage": coverage, "assessed_score": 100 * supported / coverage if coverage else None,
            "score_bounds": {"min": supported, "max": min(100, supported + (100 - coverage))},
            "dimensions": dimensions, "missing_evidence": missing, "blockers": list(blockers),
            "recommendations": recommendations, "issues": issues}


SOURCE_METADATA = {
    "checksum", "source_checksum", "sha256", "original_filename", "filename", "file_format",
    "file_encoding", "decoded_units", "size_bytes", "file_size_bytes", "media_type", "structural_rows",
    "declared_precision",
}


def merge_records(bronze, silver):
    """Choose one observation per criterion input without counting the same rows twice."""
    merged = {}
    for key in sorted(bronze.keys() | silver.keys()):
        raw, clean = bronze.get(key), silver.get(key)
        if key in SOURCE_METADATA:
            record, layer = raw, "bronze"
        elif clean and clean["evidence_state"] == "AVAILABLE":
            record, layer = clean, "silver"
        elif raw and raw["evidence_state"] == "AVAILABLE":
            record, layer = raw, "bronze"
        elif raw and raw["evidence_state"] == "UNKNOWN":
            record, layer = raw, "bronze"
        else:
            record, layer = (clean, "silver") if clean else (raw, "bronze")
        if record:
            merged[key] = {**record, "selected_layer": layer}
    return merged


def group_records(members, scope):
    records = [member["_scoring_records"]["final"] for member in members]
    evidence = Evidence(f"{scope}/final", scope)
    for key in sorted(set().union(*(item.keys() for item in records))):
        values = [item.get(key, {}) for item in records]
        active = [item for item in values if item.get("evidence_state") != "NOT_APPLICABLE"]
        if key == "reference_keys":
            # In a confirmed group, only origin tables contribute foreign-key observations.
            active = [item for item in active if item.get("evidence_state") == "AVAILABLE"]
            if not active:
                continue
        if not active:
            evidence.put(key, state="NOT_APPLICABLE", reason="Không áp dụng ở mọi bảng thành phần.")
            continue
        if any(item.get("evidence_state") != "AVAILABLE" for item in active):
            continue
        measured = [item["normalized_value"] for item in active]
        basis = weakest_basis(record_basis(item) for item in active)
        if all(isinstance(value, dict) and {"numerator", "denominator"} <= value.keys() for value in measured):
            evidence.count(key, fsum(value["numerator"] for value in measured),
                           fsum(value["denominator"] for value in measured), source="confirmed_group.sum_of_counts", basis=basis)
        elif all(isinstance(value, dict) and {"expected", "actual"} <= value.keys() for value in measured):
            evidence.put(key, {name: sum(value[name] for value in measured) for name in ("actual", "expected")},
                         source="confirmed_group.sum_of_counts", basis=basis)
        elif all(value == measured[0] for value in measured):
            evidence.put(key, measured[0], source="confirmed_group.consistent_evidence", basis=basis)
        elif all(type(value) is bool for value in measured):
            evidence.put(key, all(measured), source="confirmed_group.all", basis=basis)
    return evidence.records


def collection(tables, relationships, bundle, collection_id, unreadable=0):
    by_id = {table["id"]: table for table in tables}
    adjacency = defaultdict(set)
    for relation in relationships:
        left, right = relation["source_table_id"], relation["target_table_id"]
        if (relation.get("confirmed") and left in by_id and right in by_id
                and by_id[left]["trust_score_evaluation"]["final"]["domain"]
                == by_id[right]["trust_score_evaluation"]["final"]["domain"]):
            adjacency[left].add(right)
            adjacency[right].add(left)
    checked, groups = set(), []
    for table_id in sorted(adjacency):
        if table_id in checked:
            continue
        pending, ids = [table_id], set()
        while pending:
            current = pending.pop()
            if current not in ids:
                ids.add(current)
                pending.extend(adjacency[current] - ids)
        checked |= ids
        if len(ids) < 2:
            continue
        members = [by_id[key] for key in sorted(ids)]
        scope = collection_id + "/group_" + str(len(groups) + 1)
        domain = members[0]["trust_score_evaluation"]["final"]["domain"]
        ctx = {"dataset_id": scope, "snapshot": "final", "snapshot_id": f"{scope}/final", "scope": "dataset"}
        finals = [member["trust_score_evaluation"]["final"] for member in members]
        blockers = [item for result in finals for item in result["blockers"]]
        records = group_records(members, scope)
        final = evaluate(bundle, domain, records, ctx, blockers)
        if any(result["status"] == "FAILED" for result in finals):
            final.update(status="FAILED", score=None, final_trust_score=None, conditional_score=None)
        group = {"id": scope, "table_ids": sorted(ids), "final": final, "_scoring_records": {"final": records}}
        groups.append(group)
    status = Counter(table["trust_score_evaluation"]["final"]["status"] for table in tables)
    domains = Counter(table["trust_score_evaluation"]["final"]["domain"] for table in tables)
    summary = {"contract_version": SCORE_CONTRACT_VERSION, "table_count": len(tables),
               "dataset_group_count": len(groups), "domain_count": len(domains),
               "domain_counts": dict(domains), "status_counts": dict(status), "unreadable_inputs": unreadable,
               "score_distribution": [result["score"] for table in tables
                                      if (result := table["trust_score_evaluation"]["final"])["score"] is not None],
               "groups": groups}
    if len(tables) == 1 and unreadable == 0:
        summary["final"] = tables[0]["trust_score_evaluation"]["final"]
    elif len(groups) == 1 and len(groups[0]["table_ids"]) == len(tables) and unreadable == 0:
        summary["final"] = groups[0]["final"]
    return summary
