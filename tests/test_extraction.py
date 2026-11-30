from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

from infrared_extraction.extraction import build_task, validate_and_publish_task_result
from infrared_extraction.extraction.p0_guardrails import numeric_field_violation
from infrared_extraction.extraction.task_builder import annotate_candidate_provenance, _neighbor_context, validate_task_result
from infrared_extraction.ingest import ingest_paper
from infrared_extraction.quality import build_quantitative_coverage_report
from infrared_extraction.workflow.publication_gate import audit_publication_gate

from test_ingest import make_paper
from test_planning import valid_map


def field(value, evidence_id: str) -> dict:
    return {
        "status": "asserted", "raw_value": str(value), "raw_unit": None,
        "normalized_value": value, "normalized_unit": None,
        "evidence_ids": [evidence_id], "confidence": 0.9,
    }


def valid_result(paper_id: str, evidence_id: str) -> dict:
    return {
        "schema_version": "1.0", "paper_id": paper_id, "task_id": "T01",
        "task_type": "material_growth",
        "records": [{
            "record_temp_id": "R01", "target_table": "material.Sample_Master",
            "owner_entity_id": "S01", "record_status": "partial",
            "applicability_evidence_ids": [evidence_id],
            "fields": {"Growth_Method": field("MBE", evidence_id)},
        }],
        "entity_revision_proposals": [], "unresolved": [],
    }


class ExtractionTaskTests(unittest.TestCase):
    def _prepared(self, tmp: Path) -> tuple[Path, str]:
        paper = make_paper(tmp)
        run = tmp / "run"
        ingest_paper(paper, run)
        ids = [json.loads(line)["evidence_id"] for line in (run / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()]
        (run / "paper_map.json").write_text(json.dumps(valid_map("paper-001", ids)), encoding="utf-8")
        build_task(run, "T01")
        return run, ids[1]

    def test_builder_loads_business_contract_and_exact_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            run, evidence_id = self._prepared(Path(directory))
            request = json.loads((run / "tasks/T01_material_growth/request.json").read_text(encoding="utf-8"))
            self.assertIn("material.Sample_Master", request["table_contracts"])
            self.assertEqual(request["entities"][0]["temp_id"], "S01")
            self.assertIn(evidence_id, {item["evidence_id"] for item in request["evidence_blocks"]})
            prompt = (run / "tasks/T01_material_growth/prompt.md").read_text(encoding="utf-8")
            manifest = json.loads((run / "tasks/T01_material_growth/prompt_manifest.json").read_text(encoding="utf-8"))
            self.assertIn("<role_and_rules>", prompt)
            self.assertIn("<field_contracts>", prompt)
            self.assertIn("<source_evidence>", prompt)
            self.assertIn("applicable_but_not_reported", prompt)
            self.assertNotIn('"x-mysql-type"', prompt)
            self.assertEqual(manifest["target_tables"], ["material.Sample_Master", "material.MBE_Growth"])
            self.assertEqual(len(manifest["prompt_sha256"]), 64)
            modal = json.loads((run / "tasks/T01_material_growth/modal_tasks.json").read_text(encoding="utf-8"))
            self.assertIn("items", modal)

    def test_builder_adds_bounded_same_section_neighbor_context(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            run, evidence_id = self._prepared(Path(directory))
            request = json.loads((run / "tasks/T01_material_growth/request.json").read_text(encoding="utf-8"))
            roles = {item["evidence_id"]: item["task_evidence_role"] for item in request["evidence_blocks"]}
            self.assertEqual(roles[evidence_id], "direct")
            self.assertIn("adjacent_context", roles.values())
            selection = request["task_context"]["evidence_selection"]
            self.assertLessEqual(selection["adjacent_block_count"], 4)
            self.assertLessEqual(selection["adjacent_char_count"], 6000)

    def test_lexical_recall_is_bounded_and_labeled(self) -> None:
        blocks = [
            {"evidence_id": "EV-1", "section": "A", "parser_page_index": 1, "text": "device structure"},
            {"evidence_id": "EV-2", "section": "B", "parser_page_index": 2, "text": "detectors were hybridized to a ROIC"},
        ]
        selected, manifest = _neighbor_context(blocks, {"EV-1"}, "device_fabrication")
        recalled = next(item for item in selected if item["evidence_id"] == "EV-2")
        self.assertEqual(recalled["task_evidence_role"], "lexical_recall")
        self.assertEqual(manifest["lexical_recall_block_count"], 1)

    def test_split_task_receives_numbered_attribution_and_issue_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            run, _ = self._prepared(Path(directory))
            blocks = [json.loads(line) for line in (run / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()]
            ids = [block["evidence_id"] for block in blocks]
            plan = valid_map("paper-001", ids)
            device = plan["entities"]["devices"][0]
            device["source_state_evidence_ids"] = [ids[0]]
            device["sample_link"]["evidence_ids"] = [ids[2]]
            plan["relations"][0]["evidence_ids"] = [ids[3]]
            plan["unresolved"] = [{"issue_id": "U01", "kind": "entity_assignment", "description": "Check the sample label",
                                   "affects": ["T02"], "evidence_ids": [ids[4]]}]
            plan["tasks"][1].update(task_id="T03", planning_task_id="T02")
            (run / "execution_map.json").write_text(json.dumps(plan), encoding="utf-8")
            request_path, prompt_path = build_task(run, "T03")
            request = json.loads(request_path.read_text(encoding="utf-8"))
            prompt = prompt_path.read_text(encoding="utf-8")
            context = json.loads(re.search(r"<entity_context>(.*?)</entity_context>", prompt, re.S)[1])
            sent = json.loads(re.search(r"<source_evidence>(.*?)</source_evidence>", prompt, re.S)[1])["blocks"]
            by_ref = {b["evidence_ref"]: b for b in sent}
            refs = [context["entities"][0]["source_state_evidence_refs"], context["entities"][0]["sample_link"]["evidence_refs"],
                    context["task_context"]["relevant_relations"][0]["evidence_refs"], context["task_context"]["unresolved"][0]["evidence_refs"]]
            for (number,), index in zip(refs, (0, 2, 3, 4), strict=True):
                self.assertEqual(by_ref[number]["task_evidence_role"], "direct")
                self.assertEqual(request["evidence_blocks"][number - 1]["evidence_id"], ids[index])
                self.assertEqual(by_ref[number]["text"], blocks[index]["text"])

    def test_attribution_evidence_survives_crowded_direct_window(self) -> None:
        blocks = [{"evidence_id": f"EV-{i}", "source_type": "table", "text": "bias current"} for i in range(30)]
        blocks.append({"evidence_id": "EV-owner", "source_type": "paragraph", "text": "Specimen name follows."})
        ids = {block["evidence_id"] for block in blocks}
        selected, manifest = _neighbor_context(blocks, ids, "device_performance", attribution_ids=frozenset({"EV-owner"}))
        self.assertIn("EV-owner", {block["evidence_id"] for block in selected})
        self.assertEqual(len(selected), 24)
        self.assertEqual(manifest["omitted_direct_block_count"], 7)

    def test_prompt_assembly_is_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            run, _ = self._prepared(Path(directory))
            first = json.loads((run / "tasks/T01_material_growth/prompt_manifest.json").read_text(encoding="utf-8"))
            build_task(run, "T01")
            second = json.loads((run / "tasks/T01_material_growth/prompt_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(first["prompt_sha256"], second["prompt_sha256"])

    def test_validator_checks_source_for_open_terms_and_rejects_empty_child(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            run, evidence_id = self._prepared(Path(directory))
            result = valid_result("paper-001", evidence_id)
            result["records"][0]["fields"]["Growth_Method"] = field("CVD", evidence_id)
            result["records"].append({
                "record_temp_id": "R02", "target_table": "material.MBE_Growth",
                "owner_entity_id": "S01", "record_status": "partial",
                "applicability_evidence_ids": [], "fields": {},
            })
            codes = {issue.code for issue in validate_task_result(result, run, "T01")}
            self.assertNotIn("MYSQL_FIELD_CONSTRAINT", codes)
            self.assertIn("EVIDENCE_VALUE_NOT_FOUND", codes)
            self.assertIn("METHOD_CHILD_TABLE_MISMATCH", codes)
            self.assertIn("EMPTY_CHILD_RECORD", codes)
            result["records"][0]["fields"]["Composition_x"] = field("invalid numeric value", evidence_id)
            issues = validate_task_result(result, run, "T01")
            self.assertTrue(any(issue.code == "MYSQL_FIELD_CONSTRAINT" and "Composition_x" in issue.path
                                for issue in issues))

    def test_validator_enforces_numeric_sanity_rules(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            run, evidence_id = self._prepared(Path(directory))
            result = valid_result("paper-001", evidence_id)
            result["records"][0]["fields"]["Composition_x"] = field(1.2, evidence_id)
            codes = {issue.code for issue in validate_task_result(result, run, "T01")}
            self.assertIn("NUMERIC_SANITY_RANGE", codes)

    def test_direct_composition_values_in_an_explicit_list_survive_delta_context(self) -> None:
        context = (
            "A cap changed from x=0.20 by delta x=0.01. "
            "In a separate series, x=0.10, 0.29, and O.4 were grown."
        )
        for raw, normalized in (("0.29", 0.29), ("O.4", 0.4)):
            reason = numeric_field_violation(
                "material.Sample_Master", "Composition_x",
                {"status": "asserted", "raw_value": raw, "normalized_value": normalized},
                {"type": "number"}, context,
            )
            self.assertIsNone(reason)

    def test_composition_delta_is_not_accepted_as_an_absolute_x_value(self) -> None:
        reason = numeric_field_violation(
            "material.Sample_Master", "Composition_x",
            {"status": "asserted", "raw_value": "0.21", "normalized_value": 0.21},
            {"type": "number"}, "The cap has x=0.20+0.01 and was inferred as x=0.21.",
        )
        self.assertIn("absolute x may not be inferred", reason or "")

    def test_valid_candidate_retains_evidence_and_separate_publication_gate_checks_completeness(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            run, evidence_id = self._prepared(tmp)
            response = tmp / "response.json"
            response.write_text(json.dumps(valid_result("paper-001", evidence_id)), encoding="utf-8")
            result, report, review = validate_and_publish_task_result(response, run, "T01")
            payload = json.loads(report.read_text(encoding="utf-8"))
            self.assertTrue(payload["valid"])
            self.assertFalse(payload["publication_ready"])
            final_review = audit_publication_gate(run)["records"][0]
            self.assertFalse(final_review["ready"])
            self.assertIn("Composition_x", final_review["missing_required_fields"])
            self.assertTrue(result.is_file())
            self.assertIn("material.Sample_Master", review.read_text(encoding="utf-8"))
            self.assertTrue((run / "tasks/T01_material_growth/claim_bundle.json").is_file())
            claims = (run / "tasks/T01_material_growth/claims.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(claims), 1)

    def test_evidenced_sparse_method_child_is_retained_as_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            run, evidence_id = self._prepared(Path(directory))
            result = valid_result("paper-001", evidence_id)
            result["records"].append({
                "record_temp_id": "R02", "target_table": "material.MBE_Growth",
                "owner_entity_id": "S01",
                "record_status": "applicable_but_not_reported",
                "applicability_evidence_ids": [evidence_id], "fields": {},
            })
            codes = {issue.code for issue in validate_task_result(result, run, "T01")}
            self.assertNotIn("EMPTY_CHILD_RECORD", codes)

    def test_quantitative_coverage_reports_unextracted_values(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            run, evidence_id = self._prepared(tmp)
            response = tmp / "response.json"
            response.write_text(json.dumps(valid_result("paper-001", evidence_id)), encoding="utf-8")
            validate_and_publish_task_result(response, run, "T01")
            report = build_quantitative_coverage_report(run)
            self.assertTrue((run / "quantitative_coverage.json").is_file())
            self.assertIn("coverage_rate", report)

    def test_quantitative_coverage_is_number_level_not_whole_block_level(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            run, evidence_id = self._prepared(tmp)
            table_id = next(
                json.loads(line)["evidence_id"]
                for line in (run / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()
                if json.loads(line).get("source_type") == "table"
            )
            result = valid_result("paper-001", evidence_id)
            result["records"][0]["fields"]["Growth_Method"] = field("MBE", table_id)
            result["records"][0]["fields"]["Growth_Method"]["raw_value"] = 190
            result["records"][0]["fields"]["Growth_Method"]["raw_unit"] = "C"
            task_dir = run / "tasks/T01_material_growth"
            (task_dir / "result.json").write_text(json.dumps(result), encoding="utf-8")
            report = build_quantitative_coverage_report(run)
            mentions = {item["raw_mention"]: item for item in report["mentions"]}
            self.assertTrue(mentions["190 C"]["covered"])
            self.assertFalse(mentions["1 h"]["covered"])

    def test_figure_pixel_only_claim_is_retained_but_not_publishable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            run, evidence_id = self._prepared(Path(directory))
            blocks = [json.loads(line) for line in (run / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()]
            figure = next(item for item in blocks if item["source_type"] == "figure" and item.get("image_path"))
            request_path = run / "tasks/T01_material_growth/request.json"
            request = json.loads(request_path.read_text(encoding="utf-8"))
            request["evidence_blocks"].append(figure)
            request_path.write_text(json.dumps(request), encoding="utf-8")
            result = valid_result("paper-001", evidence_id)
            result["records"][0]["fields"]["Notes"] = field("pixel-only claim", figure["evidence_id"])
            issues = validate_task_result(result, run, "T01")
            pixel = next(item for item in issues if item.code == "FIGURE_PIXEL_EVIDENCE_UNAVAILABLE")
            self.assertEqual(pixel.severity, "warning")

            candidate = valid_result("paper-001", evidence_id)
            candidate["records"][0]["fields"]["Notes"] = field("pixel-only claim", figure["evidence_id"])
            annotate_candidate_provenance(candidate, request)
            value = candidate["records"][0]["fields"]["Notes"]
            self.assertEqual(value["evidence_type"], "figure_estimate")
            self.assertEqual(value["review_status"], "needs_review")

            candidate["records"][0]["fields"]["Notes"]["evidence_type"] = "derived"
            annotate_candidate_provenance(candidate, request)
            self.assertEqual(candidate["records"][0]["fields"]["Notes"]["evidence_type"], "derived")
            self.assertEqual(candidate["records"][0]["fields"]["Notes"]["review_status"], "needs_review")

    def test_unresolved_item_is_runtime_only_and_must_cite_task_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            run, evidence_id = self._prepared(Path(directory))
            result = valid_result("paper-001", evidence_id)
            result["unresolved"] = [{
                "issue_id": "U01", "kind": "cv_unmapped",
                "description": "Source uses a category outside the formal CV.",
                "raw_value": "NIR", "raw_unit": None,
                "evidence_ids": ["EV-not-in-task"], "owner_entity_id": "S01",
            }]
            codes = {issue.code for issue in validate_task_result(result, run, "T01")}
            self.assertIn("EVIDENCE_OUTSIDE_TASK", codes)


if __name__ == "__main__":
    unittest.main()
