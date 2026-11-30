import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from infrared_extraction.llm import ReplayProvider
from infrared_extraction.tracing import collect_run_trace
from infrared_extraction.workflow.run_control import bind_run, measure_activity, run_graph


def test_sqlite_recovers_committed_stages_and_skips_completed_run(tmp_path):
    pytest.importorskip("langgraph.checkpoint.sqlite")
    counts = []
    names = ("prepare_corpus", "plan_paper", "extract_tasks", "finalize")
    stages = {name: lambda label=name: counts.append(label) for name in names}
    assert run_graph(tmp_path, "paper-run", stages, False, True, retry_failed=False) == ["extract_tasks"]
    assert counts == list(names[:2])
    assert run_graph(tmp_path, "paper-run", stages, True, False, retry_failed=False) == []
    assert run_graph(tmp_path, "paper-run", stages, True, False, retry_failed=False) == []
    assert counts == list(names)
    with sqlite3.connect(tmp_path / "langgraph.sqlite") as connection:
        assert connection.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0] >= 5


def test_failed_node_restarts_after_last_completed_checkpoint(tmp_path):
    pytest.importorskip("langgraph.checkpoint.sqlite")
    completed = []
    def interrupted():
        raise RuntimeError("simulated interruption")
    stages = {"prepare_corpus": lambda: completed.append("prepare"), "plan_paper": lambda: completed.append("plan"),
              "extract_tasks": interrupted, "finalize": lambda: completed.append("finish")}
    with pytest.raises(RuntimeError, match="simulated interruption"):
        run_graph(tmp_path, "paper-run", stages, False, False, retry_failed=False)
    stages["extract_tasks"] = lambda: completed.append("extract")
    run_graph(tmp_path, "paper-run", stages, True, False, retry_failed=False)
    assert completed == ["prepare", "plan", "extract", "finish"]


def test_changed_source_refuses_to_reuse_checkpoint(tmp_path):
    source, destination = tmp_path / "paper", tmp_path / "run"
    source.mkdir()
    destination.mkdir()
    (source / "source.md").write_text("First sample.", encoding="utf-8")
    opts = {"engine": "langgraph", "providers": [ReplayProvider({})], "options": {}}
    project = Path(__file__).resolve().parents[1]
    initial = bind_run(source, destination, project, resume=False, **opts)
    assert initial == bind_run(source, destination, project, resume=True, **opts)
    (source / "source.md").write_text("Different sample.", encoding="utf-8")
    with pytest.raises(ValueError, match="package_sha256"):
        bind_run(source, destination, project, resume=True, **opts)
    assert json.loads((destination / "run_binding.json").read_text(encoding="utf-8")) == initial


def test_normal_cli_resumes_in_another_process_without_duplicate_model_usage(tmp_path):
    pytest.importorskip("langgraph.checkpoint.sqlite")
    import pymupdf
    from infrared_extraction.ingest import ingest_paper
    from test_ingest import make_paper
    from test_planning import valid_map
    from test_extraction import valid_result

    source = make_paper(tmp_path)
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((42, 50), "Methods. HgCdTe was grown by MBE.")
        doc.new_page().insert_text((42, 50), "Growth conditions. Device structure.")
        (source / "paper.pdf").write_bytes(doc.tobytes())
    probe, run = tmp_path / "ingested", tmp_path / "run"
    ingest_paper(source, probe)
    ids = [json.loads(line)["evidence_id"] for line in (probe / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()]
    ready = {"T00": valid_map("paper-001", ids), "T01": valid_result("paper-001", ids[1]),
             "T02": {"schema_version": "1.0", "paper_id": "paper-001", "task_id": "T02", "task_type": "device_fabrication",
                     "records": [], "entity_revision_proposals": [], "unresolved": []}}
    for task, value in ready.items():
        (tmp_path / f"{task}.json").write_text(json.dumps(value), encoding="utf-8")
    root = Path(__file__).resolve().parents[1]
    args = [sys.executable, "run.py", str(source), str(run), "--engine", "langgraph", "--no-prescreen", "--provider", "replay",
            "--paper-map-response", str(tmp_path / "T00.json"), "--task-response", f"T01={tmp_path / 'T01.json'}",
            "--task-response", f"T02={tmp_path / 'T02.json'}"]
    def launch(*options):
        subprocess.run([*args, *options], cwd=root, check=True, capture_output=True, timeout=90)
        return json.loads((run / "run_report.json").read_text(encoding="utf-8"))

    paused = launch("--pause-after-plan")
    assert paused["status"] == "PAUSED" and paused["execution"]["next_nodes"] == ["extract_tasks"]
    assert [c["response_key"] for c in paused["calls"]] == ["T00"]
    finished = launch("--resume")
    assert finished["run_id"] == paused["run_id"] and not finished["execution"]["next_nodes"]
    assert sorted(c["response_key"] for c in finished["calls"]) == ["T00", "T01", "T02"]
    assert finished["summary"]["total_tokens"] == 0 and len(finished["messages"]) == 4
    assert finished["summary"]["workflow_pause_ms"] > 0
    repeated = launch("--resume")
    assert [c["id"] for c in repeated["calls"]] == [c["id"] for c in finished["calls"]]
    assert len(repeated["messages"]) == 4
    assert repeated["summary"] == finished["summary"]
    assert repeated["execution"]["resume_count"] == 1


def test_pause_excluded_from_active_time_and_unknown_usage_not_counted_as_zero(tmp_path):
    with measure_activity(tmp_path, "session", "start", "a") as session:
        with measure_activity(tmp_path, "stage", "plan_paper", "a"):
            pass
        session["status"] = "PAUSED"
    with measure_activity(tmp_path, "session", "resume", "b"):
        pass
    (tmp_path / "api_usage.jsonl").write_text(json.dumps(
        {"id": "x", "kind": "remote", "agent": "T00", "usage": {"prompt_tokens": 9}}) + "\n", encoding="utf-8")
    report = collect_run_trace(tmp_path)
    assert report["summary"]["workflow_active_ms"] >= 0
    assert report["summary"]["workflow_pause_ms"] >= 0
    agent, = report["agents"]
    assert agent["elapsed_ms"] >= 0 and agent["model_duration_ms"] is None
    assert agent["timing_scope"] == "planning_stage"
    assert agent["total_tokens"] is None and agent["observed_total_tokens"] == 9
