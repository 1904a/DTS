"""Classify metadata features using a configurable bilingual dictionary."""

import re
import unicodedata

from .policy_loader import DOMAIN_NAMES


def tokens(value):
    text = unicodedata.normalize("NFC", str(value))
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    return " ".join(re.findall(r"[^\W_]+", text.casefold()))


def classify(features, config, override="auto"):
    if override != "auto" and override not in DOMAIN_NAMES:
        raise ValueError("Lĩnh vực chấm điểm không hợp lệ")
    normalized = {kind: [f" {tokens(item)} " for item in values if item] for kind, values in features.items()}
    ranked = []
    for domain, words in config["keywords"].items():
        if domain == "general" or domain not in DOMAIN_NAMES:
            continue
        matches = [{"keyword": word, "features": sources} for word in words
                   if (sources := [kind for kind, values in normalized.items()
                                   if any(f" {tokens(word)} " in value for value in values)])]
        diversity = len({kind for match in matches for kind in match["features"]})
        confidence = min(1.0, 0.2 * len(matches) + 0.1 * diversity)
        ranked.append({"domain": domain, "confidence_score": confidence, "matched_features": matches,
                       "feature_types": diversity})
    ranked.sort(key=lambda item: (-item["confidence_score"], item["domain"]))
    best = ranked[0] if ranked else {"domain": "general", "confidence_score": 0,
                                     "matched_features": [], "feature_types": 0}
    runner_score = ranked[1]["confidence_score"] if len(ranked) > 1 else 0
    selected = (best["domain"] if best["confidence_score"] >= config["min_confidence"]
                and best["confidence_score"] - runner_score >= config["minimum_margin"]
                and len(best["matched_features"]) >= config["min_matches"]
                and best["feature_types"] >= config["min_feature_types"] else "general")
    return {"predicted_domain": selected, "confidence_score": best["confidence_score"],
            "matched_features": best["matched_features"], "alternative_domains": ranked[1:] if selected != "general" else ranked,
            "selected_policy": selected if override == "auto" else override, "selection_mode": override}
