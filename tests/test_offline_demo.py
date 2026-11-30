import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from jsonschema import validate


def test_public_demo_traces_a_sample_field_back_to_its_source_pdf(tmp_path):
    pytest.importorskip("langgraph.checkpoint.sqlite")
    root = Path(__file__).resolve().parents[1]
    for response, schema in [("planning_response", "extraction_plan"), ("growth_response", "sparse_claim_result")]:
        example = root / "examples/offline_demo" / (response + ".json")
        contract = root / "contracts/runtime" / (schema + ".schema.json")
        validate(json.loads(example.read_text(encoding="utf-8")), json.loads(contract.read_text(encoding="utf-8")))
    destination = tmp_path / "example"
    subprocess.run([sys.executable, str(root / "examples/offline_demo/run_demo.py"), str(destination)],
                   cwd=tmp_path, check=True, timeout=120)
    paused = json.loads((destination / "paused.json").read_text(encoding="utf-8"))
    run = destination / "run"
    html = (run / "35_tables.html").read_text(encoding="utf-8")
    data = json.loads(re.search(r'<script type="application/json" id="runData">(.*?)</script>',
                                html, re.DOTALL).group(1))
    trace = data["trace"]
    assert paused["status"] == "PAUSED"
    assert [c["response_key"] for c in paused["calls"]] == ["T00"]
    stages = [event["to"] for event in data["events"]]
    assert "EXTRACTION_PLAN_PREPARING" in stages and "EXTRACTION_PLAN_RUNNING" in stages
    assert not any(stage.startswith("PAPER_MAP") for stage in stages)
    assert next(item for item in data["artifacts"] if item["id"] == "T00")["type"] == "篇内抽取规划"
    assert next(item for item in trace["agents"] if item["agent"] == "T00")["task_name"] == "篇内抽取规划"
    assert trace["run_id"] == paused["run_id"]
    assert [c["response_key"] for c in trace["calls"]] == ["T00", "T01"]
    request = json.loads((run / "tasks/T01_material_growth/request.json").read_text(encoding="utf-8"))
    assert request["target_tables"] == ["material.Sample_Master"]
    assert list(request["table_contracts"]) == ["material.Sample_Master"]
    assert trace["summary"]["api_attempts"] == 0
    assert sum(c["kind"] == "replay" for c in trace["calls"]) == 2
    assert Path(trace["corpus"]["source_dir"]) == destination / "demo-cedar"
    assert {f["relative_path"] for f in trace["corpus"]["files"]} == {"article.json", "article.pdf"}
    assert data["projection"]["stats"]["table_count"] == 35
    assert data["projection"]["stats"]["field_count"] == 538
    table = "material.Sample_Master"
    assert data["projection"]["tables"][table]["rows"][0]["Growth_Method"] == "MBE"
    evidence = data["links"][table][0]["fields"]["Growth_Method"]
    assert evidence["raw"] == "molecular beam epitaxy (MBE)"
    anchor = data["pdf"]["anchors"][evidence["ids"][0]]
    assert anchor["page"] == 1
    assert anchor["rects"] and anchor["value_rects"][evidence["raw"]]
