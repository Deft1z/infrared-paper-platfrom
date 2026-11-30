import json

from infrared_extraction.planning.paper_map import build_deterministic_paper_map, validate_paper_map


def route(directory, entries):
    blocks = [{"paper_id": "fixture", "source_type": "paragraph", "section": "Results",
               "evidence_id": f"EV-{i}", **entry} for i, entry in enumerate(entries, 1)]
    (directory / "evidence_blocks.jsonl").write_text(
        "\n".join(json.dumps(block, ensure_ascii=False) for block in blocks), encoding="utf-8"
    )
    result = build_deterministic_paper_map(directory)
    assert not [issue for issue in validate_paper_map(result, directory) if issue.severity == "error"]
    return result


def test_no_scientific_route_from_filename_heading_or_background(tmp_path):
    plan = route(tmp_path, [
        {"text": "This is a calibration handbook.", "section": "MBE growth of HgCdTe samples"},
        {"text": "HgCdTe films grown by MBE were measured.", "section": "References"},
        {"text": "Previously reported photodiode responsivity values were collected."},
        {"text": "An array of suggestions improves software performance."},
        {"text": "已有研究报道了这种探测器的响应率。"},
        {"text": "Simulated photodiode dark current was derived using a model."},
    ])
    assert plan["entities"] == {"samples": [], "devices": []}
    assert not plan["tasks"] and not any(plan["domains"].values())
    assert plan["scope"] == "uncertain" and plan["scope_evidence_ids"] == []
    assert plan["unresolved"] and plan["unresolved"][0]["evidence_ids"] == []


def test_distinct_evidence_per_role_without_claiming_sample_device_link(tmp_path):
    plan = route(tmp_path, [
        {"text": "A HgCdTe film was grown by liquid phase epitaxy."},
        {"text": "The responsivity of the photodiode was measured at 77 K."},
        {"text": "器件的侧壁经刻蚀与钝化处理。"},
        {"table_rows": [["Sample", "Hall mobility"], ["Cedar-7", "234"]], "text": ""},
    ])
    assert {task["task_type"]: task["evidence_ids"] for task in plan["tasks"]} == {
        "material_growth": ["EV-1"], "material_characterization": ["EV-4"],
        "device_fabrication": ["EV-3"], "device_performance": ["EV-2"],
    }
    assert {task["task_type"]: set(task["target_tables"]) for task in plan["tasks"]} == {
        "material_growth": {"material.Sample_Master"},
        "material_characterization": {"material.Electrical_Properties"},
        "device_fabrication": {"device.Etching_Process", "device.Passivation"},
        "device_performance": {"device.Performance_Spectral"},
    }
    for group in plan["entities"].values():
        assert len(group) == 1
        assert group[0]["inclusion_status"] == "unresolved"
        assert group[0]["source_state"] == "uncertain"
        assert group[0]["source_state_evidence_ids"] == []
        assert group[0]["aliases"] == []
    assert plan["relations"] == []
    link = plan["entities"]["devices"][0]["sample_link"]
    assert link["status"] == "uncertain" and link["sample_temp_id"] is None and not link["evidence_ids"]
    assert plan["unresolved"] and all(task["status"] == "optional" for task in plan["tasks"])


def test_a_specific_performance_clue_does_not_trigger_fabrication_or_material(tmp_path):
    plan = route(tmp_path, [{"text": "The HgCdTe photodiode dark current was measured at 80 K."}])
    assert plan["entities"]["samples"] == []
    assert [(task["task_type"], task["target_tables"]) for task in plan["tasks"]] == [
        ("device_performance", ["device.Performance_IV"]),
    ]
    assert plan["scope"] == "uncertain" and plan["unresolved"]


def test_method_subtable_needs_a_parameter_clue_in_the_same_block(tmp_path):
    plan = route(tmp_path, [
        {"text": "This film was grown by MBE with a Hg/Te flux ratio of 50."},
        {"text": "The other sample was grown by LPE."},
    ])
    [growth] = plan["tasks"]
    assert growth["target_tables"] == ["material.MBE_Growth", "material.Sample_Master"]
    assert growth["evidence_ids"] == ["EV-1", "EV-2"]
