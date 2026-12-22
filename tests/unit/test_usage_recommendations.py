import json
from copy import deepcopy
from pathlib import Path

from pipeline.usage_recommendations import _table_uses, build_usage_catalog


def col(name, dtype, unique, missing=0, semantic="Unknown"):
    return (dict(normalized_column_name=name, staged_dtype=dtype, semantic_type=semantic, unique_count=unique), missing)


def profile(columns, rows=30, duplicates=0):
    return dict(row_count=rows, schema=[c for c,_ in columns],
                quality=dict(duplicate_row_count=dict(value=duplicates,status="exact"), columns={
                   c["normalized_column_name"]: {"missing_count":{"value":m,"status":"exact"}} for c,m in columns}))


def test_scoped_purposes_and_guardrails():
    p=profile([col("user_id","String",15,semantic="Identifier"),
               col("product_id","String",8,semantic="Identifier"),
               col("rating","Int64",5),col("price","Float64",25),
               col("cost","Float64",20),col("event_time","Datetime(time_unit='ns')",28),
               col("comment","String",12,missing=15)])
    r={u["id"]:u for u in _table_uses({},p)}
    assert r["descriptive"]["verdict"]=="candidate"
    assert r["classification"]["verdict"]=="needs_review"
    assert r["regression"]["verdict"]=="needs_review"
    assert r["time_series"]["verdict"]=="needs_review" and "cadence" in r["time_series"]["reason"]
    assert r["text_analysis"]["verdict"]=="needs_review" and "15/30" in r["text_analysis"]["evidence"][0]
    assert r["clustering"]["verdict"]=="candidate"
    assert r["recommender"]["verdict"]=="needs_review"
    assert not any("user_id" in e for e in r["descriptive"]["evidence"])
    assert _table_uses({"trust_score_evaluation":{"final":{"status":"BLOCKED"}}},p)==[]
    p["quality"]["duplicate_row_count"]["status"]="sample_estimate"
    assert _table_uses({},p)==[]


def test_profile_scope_and_no_raw_access(tmp_path):
    root=tmp_path
    path=root/"metadata/silver/p.json";path.parent.mkdir(parents=True)
    table={"id":"t","dataset_id":"d","name":"synthetic.csv","silver_rows":30,"artifacts":{"silver_metadata":str(path.relative_to(root))}}
    report={"run_id":"r","status":"SUCCESS","tables":[table],"relationships":[]}
    p=profile([col("price","Float64",30)])
    p.update(run_id="r",dataset_id="d",table_name="synthetic.csv")
    path.write_text(json.dumps(p))
    before=deepcopy(report)
    out=build_usage_catalog(report,root)
    assert out["status"]=="candidate_with_checks"
    assert report==before
    p["run_id"]="other";path.write_text(json.dumps(p))
    assert build_usage_catalog(report,root)["status"]=="insufficient_evidence"
    table["artifacts"]["silver_metadata"]="untrusted.json"
    (root/"untrusted.json").write_text(json.dumps(p))
    assert build_usage_catalog(report,root)["tables"]==[]


def test_join_and_recommender_hints_are_measured_and_scoped(tmp_path):
    root=tmp_path
    report={"run_id":"r","status":"SUCCESS","tables":[],"relationships":[]}
    for tid,cols in (("orders",[col("order_id","String",30,semantic="Identifier"),col("user_id","String",20,semantic="Identifier")]),
                     ("items",[col("order_id","String",20,semantic="Identifier"),col("product_id","String",10,semantic="Identifier")]),
                     ("payments",[col("order_id","String",20,semantic="Identifier"),col("amount","Float64",28)])):
        path=root/f"metadata/silver/{tid}.json";path.parent.mkdir(parents=True,exist_ok=True)
        p=profile(cols);p.update(run_id="r",dataset_id="d",table_name=tid)
        path.write_text(json.dumps(p))
        report["tables"].append(dict(id=tid,dataset_id="d",name=tid,silver_rows=30,
            artifacts=dict(silver_metadata=str(path.relative_to(root)))))
    for tid in ("items","payments"):
        report["relationships"].append(dict(source_table_id=tid,target_table_id="orders",
            source_column="order_id",target_column="order_id",matching_ratio=1,relationship_type="One-to-Many",
            detection_evidence=dict(distinct_value_overlap=20,source_distinct_ratio=2/3,target_distinct_ratio=1)))
    u=build_usage_catalog(report,root)["multi_table"]
    assert any(len(x["table_ids"])==3 and "Chưa đo mức nhân dòng" in x["reason"] for x in u)
    assert any(x["id"]=="recommender" and x["verdict"]=="needs_review" for x in u)
    report["tables"][0]["trust_score_evaluation"]={"final":{"status":"BLOCKED"}}
    assert build_usage_catalog(report,root)["multi_table"]==[]
