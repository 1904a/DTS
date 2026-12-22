"""Persist audit artifacts and index evaluated evidence in the workspace database."""

from pathlib import Path

from pipeline.storage import canonical, database, fingerprint, write_json

DDL = """
CREATE TABLE IF NOT EXISTS scoring_policies (
    policy_hash TEXT, domain TEXT, policy_version TEXT, rule_version TEXT,
    payload TEXT, PRIMARY KEY(policy_hash, domain)
);
CREATE TABLE IF NOT EXISTS scoring_runs (
    snapshot_id TEXT PRIMARY KEY, run_id TEXT, collection_id TEXT, dataset_id TEXT, scope_id TEXT,
    layer TEXT, domain TEXT, status TEXT, score REAL, coverage REAL, cache_key TEXT, artifact TEXT
);
CREATE INDEX IF NOT EXISTS scoring_runs_cache ON scoring_runs(cache_key);
CREATE TABLE IF NOT EXISTS criterion_scores (
    snapshot_id TEXT, criterion_id TEXT, payload TEXT, PRIMARY KEY(snapshot_id, criterion_id)
);
CREATE TABLE IF NOT EXISTS rule_scores (
    snapshot_id TEXT, rule_id TEXT, payload TEXT, PRIMARY KEY(snapshot_id, rule_id)
);
CREATE TABLE IF NOT EXISTS scoring_evidence (
    snapshot_id TEXT, metadata_name TEXT, payload TEXT, PRIMARY KEY(snapshot_id, metadata_name)
);
CREATE TABLE IF NOT EXISTS scoring_blockers (
    snapshot_id TEXT, blocker_index INT, payload TEXT, PRIMARY KEY(snapshot_id, blocker_index)
);
CREATE TABLE IF NOT EXISTS scoring_history (
    collection_id TEXT, run_id TEXT, recorded_at TEXT, status TEXT, cached_from TEXT,
    PRIMARY KEY(collection_id,run_id)
);
"""


def record_history(root, report):
    with database(root) as db:
        db.executescript(DDL)
        db.execute("INSERT OR REPLACE INTO scoring_history VALUES(?,?,?,?,?)",
                   (report["collection_id"], report["run_id"], report["finished_at"], report["status"],
                    report.get("cached_from_collection_id")))


def remove_incomplete_run(root, run_id):
    with database(root) as db:
        db.executescript(DDL)
        snapshots = "SELECT snapshot_id FROM scoring_runs WHERE run_id=?"
        for table in ("criterion_scores", "rule_scores", "scoring_evidence", "scoring_blockers"):
            db.execute(f"DELETE FROM {table} WHERE snapshot_id IN ({snapshots})", (run_id,))
        db.execute("DELETE FROM scoring_runs WHERE run_id=?", (run_id,))
        db.execute("DELETE FROM scoring_history WHERE run_id=?", (run_id,))


def persist(root, report, bundle, artifact):
    collection = report["trust_score_evaluation"]
    units = [
        (table["dataset_id"], table["id"], table["trust_score_evaluation"], table.pop("_scoring_records"))
        for table in report["tables"]
    ]
    for group in collection["groups"]:
        group_key = Path(group["id"]).name
        units.append((report["dataset_id"], group_key, group, group.pop("_scoring_records")))
    for item in collection.get("input_results", []):
        units.append((item["dataset_id"], item["id"], item, item.pop("_scoring_records")))
    table_index = {table["id"]: table for table in report["tables"]}
    with database(root) as db:
        db.executescript(DDL)
        for domain, policy in bundle["policies"].items():
            db.execute("INSERT OR IGNORE INTO scoring_policies VALUES(?,?,?,?,?)",
                       (bundle["fingerprint"], domain, policy["version"], bundle["rules_version"], canonical(policy)))
        for dataset_id, scope_id, unit, evidence in units:
            base = root / "scores" / report["collection_id"] / dataset_id / report["run_id"] / scope_id
            records = evidence["final"]
            result = unit["final"]
            snapshot_id = result["snapshot_id"]
            path = base / "final_score.json"
            write_json(path, result)
            score_artifacts = {"final": artifact(path)}
            key = fingerprint([report["version"], snapshot_id, records, result["policy_version"],
                               result["rule_version"], bundle["fingerprint"], report["reference_date"]])
            db.execute("INSERT OR REPLACE INTO scoring_runs VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                       (snapshot_id, report["run_id"], report["collection_id"], dataset_id, scope_id, "final",
                        result["domain"], result["status"], result["score"], result["coverage"], key,
                        score_artifacts["final"]))
            db.executemany("INSERT OR REPLACE INTO criterion_scores VALUES(?,?,?)",
                           [(snapshot_id, dim["criterion_id"], canonical(dim)) for dim in result["dimensions"]])
            db.executemany("INSERT OR REPLACE INTO rule_scores VALUES(?,?,?)",
                           [(snapshot_id, rule["rule_id"], canonical(rule))
                            for dim in result["dimensions"] for rule in dim["rules"]])
            db.executemany("INSERT OR REPLACE INTO scoring_evidence VALUES(?,?,?)",
                           [(snapshot_id, name, canonical(item)) for name, item in records.items()])
            db.executemany("INSERT OR REPLACE INTO scoring_blockers VALUES(?,?,?)",
                           [(snapshot_id, i, canonical(item)) for i, item in enumerate(result["blockers"])])
            for name, body in {"metadata_mapping": evidence, "missing_evidence": result["missing_evidence"],
                               "scoring_explanation": result["issues"]}.items():
                path = base / f"{name}.json"
                write_json(path, body)
                score_artifacts[name] = artifact(path)
            unit["score_artifacts"] = score_artifacts
            if scope_id in table_index:
                table_index[scope_id]["artifacts"].update(
                    {f"scoring_{name}": relative for name, relative in score_artifacts.items()})
        db.execute("INSERT OR REPLACE INTO scoring_history VALUES(?,?,?,?,?)",
                   (report["collection_id"], report["run_id"], report["finished_at"], report["status"], None))
