"""Explicit composite key selection through the actual local dashboard."""
import json
import threading
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest
import yaml

from dashboard import Dashboard
from pipeline.orchestrator import process_dataset
from pipeline.storage import ROOT, read_config


def test_dashboard_key_checks(tmp_path):
    with Dashboard(0, tmp_path, None) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        base = f"http://127.0.0.1:{server.server_port}"
        def get(path):
            with urlopen(base+path, timeout=10) as response:
                return json.load(response)
        def post(path, payload=b"", **headers):
            if isinstance(payload, dict):
                payload=json.dumps(payload).encode()
            with urlopen(Request(base+path, data=payload, method="POST",
                                 headers={"X-DTS-Token":server.token,**headers}), timeout=20) as response:
                return json.load(response)
        try:
            job="/api/jobs/"+post("/api/jobs")["job_id"]
            files=[
                ("primary.csv", b"order_id,sequence,amount\nA,1,10\nA,2,20\nB,1,30\n"),
                ("badkeys.csv", b"order_id,sequence,amount\nA,1,10\nA,1,20\nB,,30\nC,2,40\n"),
                ("child.csv", b"parent_order,parent_sequence,value\nA,1,x\nB,1,y\nX,9,z\nA,,q\n")]
            for name, body in files:
                post(job+"/upload", body, **{"X-Filename":name})
            post(job+"/start", {"scoring_domain":"finance"})
            deadline=time.monotonic()+30
            while time.monotonic()<deadline:
                state=get(job)
                if state["report"] or state["error"]:
                    break
                time.sleep(.05)
            assert state["status"]=="SUCCESS", state
            report=state["report"]; tables={t["name"]:t for t in report["tables"]}
            route="/api/collections/"+report["collection_id"]
            checks=route+"/key-checks"
            baseline=get(route)
            assert get(checks)=={"checks":[]}
            def verify(name,cols,**extra):
                return post(checks, {"run_id":report["run_id"],"table_id":tables[name]["id"],"columns":cols,**extra})
            primary=verify("primary.csv",["order_id","sequence"])
            assert (primary["status"],primary["rows"],primary["missing_rows"],primary["duplicate_rows"],
                    primary["duplicate_groups"],primary["passed_rows"])==("pass",3,0,0,0,3)
            assert primary["config_rule"]["parameters"]["tables"]=={"primary.csv":["order_id","sequence"]}
            assert "Kết quả cũ không đổi" in primary["config_note"]
            single=verify("primary.csv",["order_id"])
            assert (single["status"],single["missing_rows"],single["duplicate_rows"],single["duplicate_groups"],
                    single["passed_rows"])==("fail",0,2,1,1)
            bad=verify("badkeys.csv",["order_id","sequence"])
            assert (bad["status"],bad["missing_rows"],bad["duplicate_rows"],bad["duplicate_groups"],bad["passed_rows"])==("fail",1,2,1,1)
            relation=verify("child.csv",["parent_order","parent_sequence"],target_table_id=tables["primary.csv"]["id"],target_columns=["order_id","sequence"])
            assert (relation["kind"],relation["status"],relation["missing_rows"],relation["matched_complete_rows"],
                    relation["orphan_rows"])==("foreign","fail",1,2,1)
            assert relation["target_key"]["passed_rows"]==3
            for columns in ([],["order_id","order_id"],["__dts_row_id"],["does-not-exist"]):
                with pytest.raises(HTTPError) as failure:
                    verify("primary.csv",columns)
                assert failure.value.code==400
            with pytest.raises(HTTPError) as failure:
                post(checks,{"run_id":"invalid","table_id":tables["primary.csv"]["id"],"columns":["order_id"]})
            assert failure.value.code==400
            history=get(checks)["checks"]
            assert [x["check_id"] for x in history]==[relation["check_id"],bad["check_id"],single["check_id"],primary["check_id"]]
            assert get(route)==baseline
            # Changing the saved Bronze component invalidates its SHA; never
            # quietly read a replacement while claiming the old snapshot.
            raw=tmp_path/baseline["inputs"][0]["bronze_path"]
            original=raw.read_bytes()
            raw.write_bytes(original.replace(b"10",b"99"))
            try:
                with pytest.raises(HTTPError) as failure:
                    verify("primary.csv",["order_id","sequence"])
                assert failure.value.code==400
            finally:
                raw.write_bytes(original)
        finally:
            server.shutdown()
            worker.join(timeout=5)


def test_config_rule_supports_composite_in_fresh_pipeline(tmp_path):
    root=tmp_path/"workspace"; root.mkdir()
    cfg=tmp_path/"configs"
    import shutil
    shutil.copytree(ROOT/"configs",cfg)
    # Same shape emitted by the key verification export. A new configured run
    # enforces a confirmed tuple; it must count every offending row.
    path=cfg/"validation_rules.yaml"
    config=yaml.safe_load(path.read_text())
    rule=next(x for x in config["rules"] if x["rule_id"]=="confirmed_key")
    rule["parameters"]["tables"]={"data.csv":["order_id","sequence"]}
    path.write_text(yaml.safe_dump(config),encoding="utf-8")
    raw=tmp_path/"data.csv"
    raw.write_text("order_id,sequence,amount\nA,1,10\nA,1,20\nB,,30\nC,2,40\n")
    report=process_dataset(raw,cfg/"pipeline.yaml",root=root,scoring_domain="finance")
    assert report["status"]=="SUCCESS",report["errors"]
    table=report["tables"][0]
    import polars as pl
    events=pl.read_parquet(root/table["artifacts"]["row_events"])
    violating=events.filter((pl.col("phase")=="bronze")&(pl.col("error_type")=="primary_key"))
    assert violating["source_row_id"].n_unique()==3
    # Configured rule really reaches scoring-layer evidence; not just schema UI.
    final=report["trust_score_evaluation"]["final"]
    rules={item["rule_id"]:item for dim in final["dimensions"] for item in dim["rules"]}
    assert rules["B1.primary_key_integrity"]["score"]==pytest.approx(25)
