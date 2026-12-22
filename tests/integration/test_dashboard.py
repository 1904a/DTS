import json
import re
import threading
import time
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import pytest

from dashboard import Dashboard


@pytest.mark.parametrize("domain,groups,partial_rule,automatic_rule", [
    ("general", 4, "G.dataset_title", "Q.missing_ratio"),
    ("healthcare", 4, "H2.expected_row_count", "H2.dataset_metadata.missing_values"),
    ("finance", 6, "B3.data_age_days", "B1.missing_values"),
])
def test_upload_and_download(tmp_path, domain, groups, partial_rule, automatic_rule):
    with Dashboard(0, tmp_path, None) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            with urlopen(base, timeout=5) as response:
                html = response.read()
                token = re.search(rb'name="dts-token" content="([0-9a-f]+)"', html)[1].decode()
                assert b'open-scoring-metadata' not in html

            def post(url, body=b"", **headers):
                request = Request(base + url, data=body, method="POST",
                                  headers={"X-DTS-Token": token, **headers})
                with urlopen(request, timeout=5) as response:
                    return json.load(response)

            job = "/api/jobs/" + post("/api/jobs")["job_id"]
            post(job + "/upload", b"id,price\n001,3.50\n002,4.20\n", **{"X-Filename": "demo.csv"})
            with urlopen(base + "/api/settings", timeout=5) as response:
                settings = json.load(response)
                choices = settings["scoring_domains"]
                assert [item[0] for item in choices] == ["auto", "general", "healthcare", "finance"]
                assert partial_rule in settings["review_definitions"]
                assert set(settings["review_text_fields"]) == {"G.owner_name", "L.upstream_source", "C.usage_license"}
            headers = {"Content-Type": "application/json"}
            post(job + "/start", json.dumps({"scoring_domain": domain}).encode(), **headers)
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                with urlopen(base + job, timeout=5) as response:
                    state = json.load(response)
                if state["report"] or state["error"]:
                    break
                time.sleep(.05)
            assert state["status"] == "SUCCESS", state
            report = state["report"]
            download = f"/api/downloads/{report['run_id']}/{report['tables'][0]['id']}/silver"
            with urlopen(base + download, timeout=5) as response:
                assert response.read(4) == b"PAR1"
            with urlopen(base + f"/api/downloads/{report['run_id']}/trust_score", timeout=5) as response:
                scoring = json.load(response)
                assert scoring["final"]["domain"] == domain
                assert 0 < scoring["final"]["coverage"] < 100
                assert len(scoring["final"]["dimensions"]) == groups
                assert scoring["final"]["score"] == report["data_trust_score"]["value"]
                assert {"bronze", "silver", "comparison"}.isdisjoint(scoring)
                final = scoring["final"]
                assert final["score"] is None
                choices = {item["rule_id"]: 1 for item in final["missing_evidence"]}
                choices[partial_rule] = 0.5
                if domain == "general":
                    choices["G.owner_name"] = "  Nhóm dữ liệu  "
                    choices["L.upstream_source"] = "Kho dữ liệu nội bộ"
                    choices["C.usage_license"] = "   "
                    choices["C.pii_protection"] = 0
                weights = {item["rule_id"]: item["weight"] for item in final["missing_evidence"]}
                expected = final["supported_points"] + sum(
                    weights[key] * (bool(value.strip()) if isinstance(value, str) else value)
                    for key, value in choices.items()
                )
            route = "/api/collections/" + report["collection_id"]
            review = route + "/score-review"
            payload = {"snapshot_id": final["snapshot_id"], "choices": choices}
            with pytest.raises(HTTPError) as failure:
                post(review, json.dumps({**payload, "choices": {**choices, automatic_rule: 0}}).encode(), **headers)
            assert failure.value.code == 400
            with pytest.raises(HTTPError) as failure:
                invalid = {"G.owner_name": 1} if domain == "general" else {partial_rule: 0.75}
                post(review, json.dumps({**payload, "choices": {**choices, **invalid}}).encode(), **headers)
            assert failure.value.code == 400
            # A partial POST can leave all untouched criteria unknown.
            partial = post(review, json.dumps({**payload, "choices": {partial_rule: 0}}).encode(), **headers)
            partial_result = partial["trust_score_evaluation"]["final"]
            assert partial_result["score"] is None and partial_result["conditional_score"] is None
            assert partial_result["manual_assessment_count"] == 1
            assert partial_result["coverage"] == pytest.approx(final["coverage"] + weights[partial_rule])
            updated = post(review, json.dumps(payload).encode(), **headers)
            reviewed = updated["trust_score_evaluation"]["final"]
            assert reviewed["score"] is None
            assert reviewed["supported_points"] == pytest.approx(expected)
            if domain == "general":
                assert reviewed["conditional_score"] is None
                assert reviewed["status"] == "PROVISIONAL"
                assert [item["rule_id"] for item in reviewed["missing_evidence"]] == ["C.usage_license"]
                assert reviewed["manual_assessment_count"] == len(choices) - 1
            else:
                assert reviewed["conditional_score"] == pytest.approx(expected)
                assert reviewed["status"] == "CONDITIONAL"
                assert reviewed["missing_evidence"] == []
                assert reviewed["manual_assessment_count"] == len(choices)
            rules = {item["rule_id"]: item for dim in reviewed["dimensions"] for item in dim["rules"]}
            if domain == "general":
                assert rules["G.owner_name"]["score"] == 100
                assert rules["G.owner_name"]["manual_text"] == "Nhóm dữ liệu"
                assert rules["L.upstream_source"]["score"] == 100
                assert rules["C.usage_license"]["score"] is None
                assert rules["C.pii_protection"]["score"] == 0
            assert rules[partial_rule]["score"] == 50
            assert rules[partial_rule]["score_basis"] == "manual_assessment"
            assert rules[automatic_rule]["score_basis"] == "evidence"
            assert rules[partial_rule]["evidence_basis"] == "user"
            assert sum(reviewed["evidence_coverage"].values()) == pytest.approx(100)
            with urlopen(base + route, timeout=5) as response:
                assert json.load(response)["trust_score_evaluation"]["final"]["supported_points"] == pytest.approx(expected)
            with urlopen(base + f"/api/downloads/{report['collection_id']}/trust_score", timeout=5) as response:
                assert json.load(response)["final"]["conditional_score"] == reviewed["conditional_score"]
            cleared = post(review, json.dumps({**payload, "choices": {partial_rule: None}}).encode(), **headers)
            cleared_result = cleared["trust_score_evaluation"]["final"]
            assert cleared_result["conditional_score"] is None
            assert cleared_result["manual_assessment_count"] == reviewed["manual_assessment_count"] - 1
            assert partial_rule in {item["rule_id"] for item in cleared_result["missing_evidence"]}
        finally:
            server.shutdown()
            thread.join(timeout=5)

