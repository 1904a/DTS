"""Identify probable semantics with explicit evidence and configurable thresholds."""

import re


def derive_semantics(fields, sample, settings):
    for field in fields:
        name = field["normalized_column_name"]
        values = [str(value).strip() for value in sample[name].to_list()
                  if value is not None and str(value).strip()]
        best = (0.0, 0)
        result = {"semantic_type": "Unknown", "semantic_confidence": 0,
                  "semantic_evidence": {"sample_values": len(values)}}
        for rule in settings["rules"]:
            named = any(re.search(pattern, name) for pattern in rule.get("names", []))
            allowed = rule.get("types", [])
            if not values or (allowed and field["inferred_dtype"] not in allowed):
                continue
            pattern = rule.get("pattern")
            ratio = sum(bool(re.fullmatch(pattern, value)) for value in values) / len(values) if pattern else 1
            confidence = (0.28 + 0.72 * ratio) if named else 0.95 * ratio if rule.get("value_only") else 0
            rank = (confidence, rule.get("priority", 0))
            if rank > best and confidence >= settings["threshold"]:
                best = rank
                result = {"semantic_type": rule["type"], "semantic_confidence": round(confidence, 4),
                          "semantic_evidence": {"sample_values": len(values), "name_match": named,
                                                "value_match_ratio": round(ratio, 4),
                                                "inferred_dtype": field["inferred_dtype"],
                                                "sample_distinct_ratio": len(set(values)) / len(values)}}
        if field["inference_evidence"].get("leading_zero_count") and result["semantic_type"] == "Unknown":
            result = {"semantic_type": "Identifier", "semantic_confidence": 0.95,
                      "semantic_evidence": field["inference_evidence"]}
        field.update(result)

