import json

import pytest

from infrared_extraction.ingest import ingest_paper
from infrared_extraction.llm import SequenceProvider
from infrared_extraction.workflow import run_paper_workflow

from test_extraction import field, valid_result
from test_ingest import make_paper
from test_planning import valid_map


@pytest.mark.parametrize(("missing_parent", "blocked_task", "expected"), [
    (True, False, "NEEDS_REVIEW"),
    (False, True, "NEEDS_REVIEW"),
    (False, False, "COMPLETED"),
])
def test_finalize_checks_paper_wide_issues_after_task_validation(tmp_path, missing_parent, blocked_task, expected):
    paper = make_paper(tmp_path)
    article_path = paper / "article.json"
    article = json.loads(article_path.read_text(encoding="utf-8"))
    article["paragraphs"] = article["paragraphs"][:2]
    article["paragraphs"][1]["paragraph"] = "The sample was grown by MBE at a thermocouple reading of 185 °C."
    article_path.write_text(json.dumps(article), encoding="utf-8")
    run = tmp_path / "run"
    ingest_paper(paper, run)
    ids = [json.loads(line)["evidence_id"] for line in (run / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()]
    plan = valid_map("paper-001", ids)
    plan["entities"]["devices"] = []
    plan["relations"] = []
    plan["domains"]["device_fabrication"] = False
    plan["tasks"] = plan["tasks"][:1]
    if blocked_task:
        plan["tasks"].append({**plan["tasks"][0], "task_id": "T02", "target_tables": ["material.MBE_Growth"],
                              "status": "blocked_by_ambiguity"})
    (run / "paper_map.json").write_text(json.dumps(plan), encoding="utf-8")

    # Resume a previously validated task so its local review status cannot mask
    # the independent paper-wide decision in finalize().
    result = valid_result("paper-001", ids[1])
    master = result["records"][0]
    temperature = {**field(185, ids[1]), "raw_value": "185 °C", "raw_unit": "°C", "normalized_unit": "°C"}
    growth = {**master, "record_temp_id": "R02", "target_table": "material.MBE_Growth",
              "fields": {"Sub_Temp_TC_C": temperature}}
    result["records"] = [growth] if missing_parent else [master, growth]
    task_dir = run / "tasks/T01_material_growth"
    task_dir.mkdir(parents=True)
    (task_dir / "result.json").write_text(json.dumps(result), encoding="utf-8")
    (task_dir / "validation.json").write_text(json.dumps({"valid": True, "publication_ready": True}), encoding="utf-8")

    workflow = run_paper_workflow(paper, run, SequenceProvider([]), resume=True)
    state = json.loads((run / "workflow_state.json").read_text(encoding="utf-8"))
    assert state["tasks"]["T01"]["status"] == "VALID" and state["requires_task_review"] is False
    assert state["quantitative_coverage"]["covered_count"] == 1 and state["quantitative_coverage"]["coverage_rate"] == 1
    assert state["candidate_reconciliation"]["unresolved_count"] == int(missing_parent)
    assert state["candidate_reconciliation"]["cross_task_fk_issue_count"] == int(missing_parent)
    assert workflow.status == expected
