import json
from collections import Counter

from infrared_extraction.workflow.runner import build_execution_map


MASTER = "material.Sample_Master"
CHILD = "material.MBE_Growth"


def sample(number, inclusion="include"):
    return {"temp_id": f"S{number:02d}", "inclusion_status": inclusion,
            "evidence_ids": [f"EV-name-{number}"], "source_state_evidence_ids": [f"EV-origin-{number}"]}


def task(number, owners, tables, *, blocked=False):
    return {"task_id": f"T{number:02d}", "task_type": "material_growth", "entity_ids": owners,
            "target_tables": tables, "evidence_ids": [f"EV-step-{number}"], "rationale": "实验段",
            "status": "blocked_by_ambiguity" if blocked else "recommended"}


def execution_tasks(tmp_path, samples, tasks):
    refs = [eid for s in samples for eid in s["evidence_ids"] + s["source_state_evidence_ids"]]
    refs += [eid for t in tasks for eid in t["evidence_ids"]]
    (tmp_path / "evidence_blocks.jsonl").write_text(
        "\n".join(json.dumps({"evidence_id": eid, "text": eid}) for eid in dict.fromkeys(refs)),
        encoding="utf8",
    )
    plan = {"entities": {"samples": samples, "devices": []}, "tasks": tasks}
    return build_execution_map(tmp_path, plan)["tasks"]


def test_partially_overlapping_master_tasks_keep_all_children_and_explicit_sources(tmp_path):
    result = execution_tasks(tmp_path, [sample(i) for i in (1, 2, 3)], [
        task(1, ["S01", "S02"], [MASTER]), task(2, ["S02", "S03"], [MASTER, CHILD]),
    ])
    parent_tasks = [t for t in result if MASTER in t["target_tables"]]
    assert Counter(eid for t in parent_tasks for eid in t["entity_ids"]) == {"S01": 1, "S02": 1, "S03": 1}
    remaining = next(t for t in parent_tasks if "S03" in t["entity_ids"])
    assert remaining["evidence_ids"] == ["EV-step-2"]
    assert remaining["planning_task_id"] == "T02"
    child = next(t for t in result if CHILD in t["target_tables"])
    assert child["entity_ids"] == ["S02", "S03"] and child["evidence_ids"] == ["EV-step-2"]
    assert len({t["task_id"] for t in result}) == len(result)


def test_generated_master_batches_use_only_their_own_entities_and_evidence(tmp_path):
    samples = [sample(i) for i in range(1, 6)] + [sample(6, "context_only"), sample(7, "exclude")]
    result = execution_tasks(tmp_path, samples, [])
    assert [t["entity_ids"] for t in result] == [["S01", "S02", "S03"], ["S04", "S05"]]
    for t in result:
        assert t["target_tables"] == [MASTER]
        assert "planning_task_id" not in t
        assert t["evidence_ids"] == [
            ev for s in samples if s["temp_id"] in t["entity_ids"] for ev in s["evidence_ids"] + s["source_state_evidence_ids"]
        ]


def test_batch_and_its_split_master_retain_the_original_planning_task_id(tmp_path):
    owners = [f"S{i:02d}" for i in range(1, 6)]
    original_task = task(2, owners, [MASTER, CHILD])
    result = execution_tasks(tmp_path, [sample(i) for i in range(1, 6)], [
        task(1, ["S01"], [MASTER]), original_task,
    ])
    derived = {t["task_id"]: t for t in result if t.get("planning_task_id") == "T02"}
    assert set(derived) == {"T02-B01", "T02-B02", "T03"}
    assert derived["T03"]["target_tables"] == [MASTER]
    assert derived["T03"]["entity_ids"] == ["S02", "S03"]
    assert original_task["entity_ids"] == owners and "planning_task_id" not in original_task


def test_blocked_master_and_blocked_only_child_do_not_become_runnable_master_tasks(tmp_path):
    result = execution_tasks(tmp_path, [sample(i) for i in (1, 2, 3)], [
        task(1, ["S01"], [MASTER], blocked=True), task(2, ["S01", "S03"], [MASTER, CHILD]),
        task(3, ["S02"], [CHILD], blocked=True),
    ])
    masters = [t for t in result if MASTER in t["target_tables"] and t["status"] != "blocked_by_ambiguity"]
    assert [t["entity_ids"] for t in masters] == [["S03"]]
    assert any(t["target_tables"] == [CHILD] and t["entity_ids"] == ["S01", "S03"] for t in result)
    assert {t["task_id"] for t in result if t["status"] == "blocked_by_ambiguity"} == {"T01", "T03"}
