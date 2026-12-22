"""Score candidate relationships without treating them as enforced constraints."""

from difflib import SequenceMatcher
from itertools import combinations

from .schema_detection import NUMERIC
from .storage import scan, sql_name


def candidate_relationships(db, tables, config):
    settings = config["relationships"]
    pairs = []
    for left, right in combinations(tables, 2):
        for source, target in [(left, right), (right, left)]:
            for a in source["profile"]["schema"]:
                for b in target["profile"]["schema"]:
                    an, bn = a["normalized_column_name"], b["normalized_column_name"]
                    similarity = SequenceMatcher(None, an, bn).ratio()
                    compatible = a["inferred_dtype"] == b["inferred_dtype"] or {
                        a["inferred_dtype"], b["inferred_dtype"]
                    }.issubset(NUMERIC)
                    if not compatible or similarity < settings["name_similarity"]:
                        continue
                    if not b["candidate_primary_key"] and a["candidate_primary_key"]:
                        continue
                    if not b["candidate_primary_key"] and a["semantic_type"] != "Identifier":
                        continue
                    score = similarity + 0.15 * b["candidate_primary_key"]
                    pairs.append((score, similarity, source, target, a, b))
    results, seen = [], set()
    for _, similarity, source, target, a, b in sorted(pairs, key=lambda item: -item[0])[
        :config["limits"]["relationship_pairs"]
    ]:
        an, bn = a["normalized_column_name"], b["normalized_column_name"]
        identity = frozenset(((source["id"], an), (target["id"], bn)))
        if identity in seen:
            continue
        ac, bc = sql_name(an), sql_name(bn)
        total, orphan, matching_distinct = db.execute(
            f"WITH target AS (SELECT DISTINCT CAST({bc} AS VARCHAR) v FROM {scan(target['bronze'])} "
            f"WHERE {bc} IS NOT NULL) SELECT count(*),count(*) FILTER (t.v IS NULL),"
            f"count(DISTINCT t.v) FROM {scan(source['bronze'])} s "
            f"LEFT JOIN target t ON CAST(s.{ac} AS VARCHAR)=t.v WHERE s.{ac} IS NOT NULL"
        ).fetchall()[0]
        if not total:
            continue
        matching = (total - orphan) / total
        possible = similarity >= .85 and matching_distinct >= 3 and matching >= settings.get("possible_ratio", .5)
        if matching < settings["matching_ratio"] and not possible:
            continue
        seen.add(identity)
        relation = "Many-to-Many candidate"
        if b["candidate_primary_key"]:
            relation = "One-to-One" if a["candidate_primary_key"] else "One-to-Many"
        if matching < settings["matching_ratio"]:
            relation = "Possible Relationship"
        confidence = min(0.99, matching * 0.60 + similarity * 0.25 + b["candidate_primary_key"] * 0.14)
        result = {
            "source_table": source["name"], "source_column": an, "target_table": target["name"],
            "target_column": bn, "relationship_type": relation, "confidence_score": round(confidence, 4),
            "source_table_id": source["id"], "target_table_id": target["id"],
            "source_dataset_id": source.get("dataset_id"), "target_dataset_id": target.get("dataset_id"),
            "matching_ratio": matching, "orphan_record_count": orphan, "confirmed": False,
            "detection_evidence": {"normalized_name_similarity": similarity, "compatible_types": True,
                                   "source_distinct_ratio": a["distinct_ratio"],
                                   "target_distinct_ratio": b["distinct_ratio"], "source_null_count": a["null_count"],
                                   "target_null_count": b["null_count"], "distinct_value_overlap": matching_distinct,
                                   "inclusion_dependency": orphan == 0},
        }
        a["candidate_foreign_key"].append(
            {"target_table": target["name"], "target_column": bn, "confidence_score": result["confidence_score"]}
        )
        results.append(result)
    return results

