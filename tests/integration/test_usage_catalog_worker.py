import json
from pipeline.orchestrator import process_dataset


def test_new_worker_persists_usage_catalog_and_cached_result(tmp_path):
    raw=tmp_path/"events.csv"
    raw.write_text("event_id,price,cost,status,comment\n"+"".join(f"{i},{i+0.5},{i+1},{'done' if i%2 else 'open'},comment {i}\n" for i in range(30)),encoding="utf-8")
    root=tmp_path/"workspace"
    r=process_dataset(raw,root=root)
    assert r["status"]=="SUCCESS",r["errors"]
    u=r["usage_recommendations"]
    assert u["schema"]=="usage-recommendations-v1" and u["layer"]=="silver"
    assert u["tables"] and any(x["id"]=="descriptive" for x in u["tables"][0]["uses"])
    assert all("comment 0" not in str(x) for x in u["tables"][0]["uses"])
    saved=json.loads((root/r["report_path"]).read_text())
    assert saved["usage_recommendations"]==u
    assert saved["data_trust_score"]==r["data_trust_score"]
    cached=process_dataset(raw,root=root)
    assert cached["status"]=="CACHED" and cached["usage_recommendations"]==u
