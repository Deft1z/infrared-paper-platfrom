from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator

from infrared_extraction.ingest import ingest_paper
from infrared_extraction.planning.paper_map import (
    normalize_paper_map_result,
    prepare_paper_map,
    validate_and_publish_paper_map,
    validate_paper_map,
)

from test_ingest import make_paper


def valid_map(paper_id: str, evidence_ids: list[str]) -> dict:
    return {
        "schema_version": "1.0",
        "paper_id": paper_id,
        "scope": "original_experiment",
        "source_state": "original_experiment",
        "scope_evidence_ids": [evidence_ids[0]],
        "domains": {
            "material_growth": True,
            "material_characterization": False,
            "device_fabrication": True,
            "device_performance": False,
        },
        "entities": {
            "samples": [{
                "temp_id": "S01", "aliases": ["sample A"],
                "description": "MBE-grown HgCdTe sample", "evidence_ids": [evidence_ids[1]],
                "entity_status": "explicit",
                "object_type": "material_sample", "inclusion_status": "include",
                "source_state": "original_experiment", "source_state_evidence_ids": [evidence_ids[1]],
            }],
            "devices": [{
                "temp_id": "D01", "aliases": ["device A"],
                "description": "Device made from sample A", "evidence_ids": [evidence_ids[1]],
                "entity_status": "implicit",
                "object_type": "detector", "inclusion_status": "include",
                "source_state": "original_experiment", "source_state_evidence_ids": [evidence_ids[1]],
                "sample_link": {"status": "linked", "sample_temp_id": "S01", "evidence_ids": [evidence_ids[1]]},
            }],
        },
        "relations": [{
            "subject_id": "D01", "predicate": "fabricated_on", "object_id": "S01",
            "evidence_ids": [evidence_ids[1]], "confidence": 0.9,
        }],
        "tasks": [
            {
                "task_id": "T01", "task_type": "material_growth", "entity_ids": ["S01"],
                "target_tables": ["material.Sample_Master", "material.MBE_Growth"],
                "evidence_ids": [evidence_ids[1]], "rationale": "Growth is reported.", "status": "recommended",
            },
            {
                "task_id": "T02", "task_type": "device_fabrication", "entity_ids": ["D01"],
                "target_tables": ["device.Device_Master"], "evidence_ids": [evidence_ids[1]],
                "rationale": "A device is reported.", "status": "recommended",
            },
        ],
        "unresolved": [],
    }


class PlanningTests(unittest.TestCase):
    def _run(self, tmp: Path) -> tuple[Path, list[str]]:
        paper = make_paper(tmp)
        run = tmp / "run"
        ingest_paper(paper, run)
        ids = [json.loads(line)["evidence_id"] for line in (run / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()]
        return run, ids

    def test_prepare_keeps_complete_evidence_and_qualified_tables(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            run, ids = self._run(Path(directory))
            request_path, prompt_path = prepare_paper_map(run)
            request = json.loads(request_path.read_text(encoding="utf-8"))
            self.assertEqual([item["evidence_id"] for item in request["evidence_blocks"]], ids)
            self.assertIn("material.Equipment", request["target_tables"])
            self.assertIn("device.Equipment", request["target_tables"])
            prompt = prompt_path.read_text(encoding="utf-8")
            self.assertIn("篇内抽取规划智能体", prompt)
            self.assertIn("task_tables", prompt)
            self.assertIn("device.Performance_IV", prompt)

    def test_semantic_validation_rejects_cross_task_table_and_unknown_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            run, ids = self._run(Path(directory))
            data = valid_map("paper-001", ids)
            data["tasks"][0]["target_tables"].append("device.Performance_IV")
            data["tasks"][0]["evidence_ids"] = ["EV-does-not-exist"]
            issues = validate_paper_map(data, run)
            self.assertIn("TABLE_TASK_MISMATCH", {issue.code for issue in issues})
            self.assertIn("UNKNOWN_EVIDENCE_ID", {issue.code for issue in issues})

    def test_planner_table_selection_survives_normalization_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            run, ids = self._run(Path(directory))
            plan = valid_map("paper-001", ids)
            for targets, expected in [
                (["material.Sample_Master"], ["material.Sample_Master"]),
                (["sample_master", "MBE_Growth"], ["material.Sample_Master", "material.MBE_Growth"]),
                ([], []),
                (["device.Performance_IV"], ["device.Performance_IV"]),
            ]:
                with self.subTest(targets=targets):
                    plan["tasks"][0]["target_tables"] = targets
                    normalized, _ = normalize_paper_map_result(plan)
                    self.assertEqual(normalized["tasks"][0]["target_tables"], expected)
                    errors = [issue for issue in validate_paper_map(normalized, run) if issue.severity == "error"]
                    self.assertEqual(bool(errors), not expected or "device.Performance_IV" in expected)

    def test_valid_response_publishes_map_report_and_review(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            run, ids = self._run(tmp)
            response = tmp / "response.json"
            response.write_text(json.dumps(valid_map("paper-001", ids)), encoding="utf-8")
            paper_map, report, review = validate_and_publish_paper_map(response, run)
            self.assertTrue(paper_map.is_file())
            self.assertTrue(json.loads(report.read_text(encoding="utf-8"))["valid"])
            self.assertEqual(json.loads(paper_map.read_text(encoding="utf-8"))["source_state"], "original_experiment")
            self.assertIn("Device made from sample A", review.read_text(encoding="utf-8"))

    def test_field_value_contract_requires_evidence_for_assertion(self) -> None:
        root = Path(__file__).resolve().parents[1]
        schema = json.loads((root / "contracts/runtime/field_value.schema.json").read_text(encoding="utf-8"))
        validator = Draft202012Validator(schema)
        value = {
            "status": "asserted", "raw_value": "185 C", "raw_unit": "C",
            "normalized_value": 185, "normalized_unit": "degC", "evidence_ids": [], "confidence": 0.9,
        }
        self.assertTrue(list(validator.iter_errors(value)))

    def test_missing_entity_or_link_provenance_is_never_borrowed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            run, ids = self._run(Path(directory))
            plan = valid_map("paper-001", ids)
            sample = plan["entities"]["samples"][0]
            del sample["source_state"]
            device = plan["entities"]["devices"][0]
            del device["source_state_evidence_ids"]
            del device["sample_link"]["evidence_ids"]
            normalized, _ = normalize_paper_map_result(plan)
            self.assertEqual(normalized["source_state"], "original_experiment")
            self.assertEqual(normalized["entities"]["samples"][0]["source_state"], "uncertain")
            device = normalized["entities"]["devices"][0]
            self.assertEqual((device["source_state"], device["source_state_evidence_ids"]), ("uncertain", []))
            self.assertEqual(device["sample_link"], {"status": "uncertain", "sample_temp_id": None, "evidence_ids": []})
            self.assertFalse(any(issue.severity == "error" for issue in validate_paper_map(normalized, run)))
            device["source_state"] = "original_experiment"
            self.assertTrue(any(issue.severity == "error" for issue in validate_paper_map(normalized, run)))

    def test_provider_aliases_are_normalized_before_paper_map_validation(self) -> None:
        raw = {
            "schema_version": "1.0", "paper_id": "paper-001",
            "scope": {"paper_type": "review", "scope_evidence_ids": ["EV-001"]},
            "domains": ["growth", "performance"],
            "entities": {
                "samples": [{
                    "temp_id": "S1", "aliases": "HgCdTe", "description": "sample",
                    "evidence_ids": ["EV-001"], "entity_status": "current_paper",
                }],
                "devices": [{
                    "temp_id": "D1", "aliases": ["detector"], "description": "device",
                    "evidence_ids": ["EV-001"], "entity_status": "comparison",
                    "sample_link": {"sample_id": "S1", "confidence": "strong", "evidence_ids": ["EV-001"]},
                }],
            },
            "relations": [{
                "subject_id": "D1", "predicate": "fabricated_from", "object_id": "S1",
                "evidence_ids": ["EV-001"], "confidence": "strong",
            }],
            "tasks": [{
                "task_id": "T1", "task_type": "growth", "entity_ids": ["S1"],
                "target_tables": [], "evidence_ids": ["EV-001"], "rationale": "growth", "status": "planned",
            }],
            "unresolved": [],
        }
        normalized, repairs = normalize_paper_map_result(raw)
        self.assertEqual(normalized["scope"], "review_or_background")
        self.assertEqual(normalized["source_state"], "review_background")
        self.assertEqual(normalized["entities"]["samples"][0]["temp_id"], "S01")
        self.assertEqual(normalized["entities"]["devices"][0]["sample_link"]["sample_temp_id"], "S01")
        self.assertEqual(normalized["relations"][0]["predicate"], "fabricated_on")
        self.assertEqual(normalized["relations"][0]["confidence"], 0.9)
        self.assertEqual(normalized["tasks"][0]["task_id"], "T01")
        self.assertEqual(normalized["tasks"][0]["status"], "recommended")
        self.assertGreaterEqual(len(repairs), 5)


if __name__ == "__main__":
    unittest.main()
