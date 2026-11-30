from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from infrared_extraction.ingest import ingest_paper
from infrared_extraction.llm import GenerationResponse, SequenceProvider
from infrared_extraction.workflow import run_paper_workflow
from infrared_extraction.workflow.runner import normalize_model_result
from infrared_extraction.workflow.runner import build_execution_map
from infrared_extraction.workflow.reconcile import reconcile_candidate_records
from scripts.verify_prompt_freeze import verify as verify_prompt_freeze

from test_extraction import field, valid_result
from test_ingest import make_paper
from test_planning import valid_map


class WorkflowTests(unittest.TestCase):
    def test_enum_normalization_note_and_vocab_extension_kind_survive_projection_normalization(self) -> None:
        data = {
            "records": [{
                "target_table": "material.Sample_Master", "owner_entity_id": "S01",
                "fields": {"Growth_Method": {
                    "s": "asserted", "r": "Molecular-beam epitaxy", "v": "MBE",
                    "e": ["EV-1"], "c": 0.9, "nn": "field-scoped alias: Molecular-beam epitaxy -> MBE",
                }},
            }],
            "unresolved": [{
                "issue_id": "AUTO-C001", "kind": "vocab_extension_candidate",
                "description": "new explicit growth term", "raw_value": "gas-source epitaxy", "evidence_ids": ["EV-2"],
            }],
        }
        contracts = {"material.Sample_Master": {"properties": {
            "Growth_Method": {"type": "string", "enum": ["MBE", "LPE", "MOCVD", "ISOVPE", "HWE", "Bridgman", "THM", "SSR", "Zone_Melting"]},
        }}}
        normalized, _ = normalize_model_result(data, contracts)
        value = normalized["records"][0]["fields"]["Growth_Method"]
        self.assertEqual(value["normalized_value"], "MBE")
        self.assertIn("field-scoped alias", value["normalization_note"])
        self.assertEqual(normalized["unresolved"][0]["kind"], "vocab_extension_candidate")

    def test_p0_dimension_mismatch_is_quarantined_and_not_written_as_text(self) -> None:
        data = {"records": [{"target_table": "device.Performance_Spectral", "owner_entity_id": "D01", "fields": {
            "Response_A_per_W": {
                "s": "asserted", "r": "4.27–4.35 μm", "u": "μm", "v": "4.27–4.35 μm",
                "e": ["EV-1"], "c": 0.8,
            }
        }}]}
        contracts = {"device.Performance_Spectral": {"properties": {
            "Response_A_per_W": {"type": ["number", "null"]},
        }}}
        repaired, _ = normalize_model_result(data, contracts)
        value = repaired["records"][0]["fields"]["Response_A_per_W"]
        self.assertEqual(value["status"], "uncertain")
        self.assertIsNone(value["normalized_value"])
        self.assertTrue(any(item["suggested_field"] == "Response_A_per_W" for item in repaired["unresolved"]))

    def test_p0_numeric_text_expression_is_quarantined(self) -> None:
        data = {"records": [{"target_table": "device.Performance_IV", "owner_entity_id": "D01", "fields": {
            "R0A_Ohm_cm2": {
                "s": "asserted", "r": "array-median R0A product", "u": "ohm cm2",
                "v": "array-median R0A product", "e": ["EV-1"], "c": 0.8,
            }
        }}]}
        contracts = {"device.Performance_IV": {"properties": {
            "R0A_Ohm_cm2": {"type": ["number", "null"]},
        }}}
        repaired, _ = normalize_model_result(data, contracts)
        value = repaired["records"][0]["fields"]["R0A_Ohm_cm2"]
        self.assertIsNone(value["normalized_value"])
        self.assertTrue(any(item["suggested_field"] == "R0A_Ohm_cm2" for item in repaired["unresolved"]))

    def test_p0_normalized_value_cannot_change_scale_without_source_unit(self) -> None:
        data = {"records": [{"target_table": "device.Anneal_Device", "owner_entity_id": "D01", "fields": {
            "Duration_h": {
                "s": "asserted", "r": "10", "u": None, "v": 1 / 6,
                "nu": "h", "e": ["EV-1"], "c": 0.8,
            }
        }}]}
        contracts = {"device.Anneal_Device": {"properties": {
            "Duration_h": {"type": ["number", "null"]},
        }}}
        repaired, _ = normalize_model_result(data, contracts)
        value = repaired["records"][0]["fields"]["Duration_h"]
        self.assertEqual(value["status"], "uncertain")
        self.assertIsNone(value["normalized_value"])

    def test_reconciliation_preserves_orphan_child_and_evidence_for_fk_review(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            paper = make_paper(tmp)
            run = tmp / "run"
            ingest_paper(paper, run)
            evidence_id = json.loads((run / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()[0])["evidence_id"]
            paper_map = valid_map("paper-001", [evidence_id, evidence_id])
            # Keep only the device entity and deliberately omit its master row.
            paper_map["entities"]["samples"] = []
            paper_map["entities"]["devices"][0]["evidence_ids"] = [evidence_id]
            (run / "paper_map.json").write_text(json.dumps(paper_map), encoding="utf-8")
            task_dir = run / "tasks" / "T01_device_fabrication"
            task_dir.mkdir(parents=True)
            result = {
                "schema_version": "1.0", "paper_id": "paper-001", "task_id": "T01",
                "task_type": "device_fabrication", "records": [{
                    "record_temp_id": "R01", "target_table": "device.Etching_Process",
                    "owner_entity_id": "D01", "record_status": "partial",
                    "applicability_evidence_ids": [evidence_id], "fields": {
                        "Etch_Type": {"status": "asserted", "raw_value": "dry_RIE", "raw_unit": None,
                            "normalized_value": "dry_RIE", "normalized_unit": None,
                            "evidence_ids": [evidence_id], "confidence": 0.8},
                    },
                }], "entity_revision_proposals": [], "unresolved": [],
            }
            (task_dir / "result.json").write_text(json.dumps(result), encoding="utf-8")
            (task_dir / "validation.json").write_text(json.dumps({"publication_ready": False}), encoding="utf-8")
            reconciled = reconcile_candidate_records(run)
            self.assertEqual(reconciled["summary"]["synthetic_master_entities"], [])
            self.assertEqual([item["record"]["target_table"] for item in reconciled["records"]],
                             ["device.Etching_Process"])
            child = reconciled["records"][0]
            self.assertEqual(child["metadata"]["source_scope"], "original_experiment")
            issue = next(item for item in reconciled["unresolved"]
                         if item.get("cross_task_fk_code") == "PARENT_MASTER_ROW_MISSING")
            self.assertEqual(issue["owner_entity_id"], "D01")
            self.assertIn(evidence_id, issue["evidence_ids"])

    def test_prompt_schema_freeze_is_intact(self) -> None:
        self.assertEqual(verify_prompt_freeze(), [])

    def test_guardrails_clear_missing_normalized_values_and_fix_double_conversion(self) -> None:
        data = {
            "records": [
                {
                    "target_table": "device.Device_Master",
                    "fields": {
                        "Wavelength_Band": {
                            "status": "asserted", "raw_value": None, "raw_unit": None,
                            "normalized_value": "LWIR", "normalized_unit": None,
                            "evidence_ids": ["EV-1"], "confidence": 0.9,
                        }
                    },
                },
                {
                    "target_table": "device.Anneal_Device",
                    "fields": {
                        "Duration_h": {
                            "status": "asserted", "raw_value": "approximately 10 min", "raw_unit": "min",
                            "normalized_value": 0.002778333333333333, "normalized_unit": "h",
                            "evidence_ids": ["EV-1"], "confidence": 0.9,
                        }
                    },
                },
            ]
        }
        contracts = {
            "device.Device_Master": {"properties": {"Wavelength_Band": {"type": ["string", "null"]}}},
            "device.Anneal_Device": {"properties": {"Duration_h": {"type": ["number", "null"]}}},
        }
        normalized, repairs = normalize_model_result(data, contracts)
        # The only field in the first record was a fabricated normalized value;
        # the empty record is removed after the field is discarded.
        self.assertEqual(len(normalized["records"]), 1)
        duration = normalized["records"][0]["fields"]["Duration_h"]
        self.assertAlmostEqual(duration["normalized_value"], 10 / 60)
        self.assertEqual(duration["normalized_unit"], "h")
        self.assertTrue(any("double conversion" in item["action"] for item in repairs))

    def test_guardrails_quarantine_wrong_physical_field_and_method_child(self) -> None:
        data = {
            "records": [
                {
                    "target_table": "material.Sample_Master", "owner_entity_id": "S01",
                    "fields": {"Growth_Method": {"status": "asserted", "raw_value": "LPE", "raw_unit": None, "normalized_value": "LPE", "normalized_unit": None, "evidence_ids": ["EV-1"], "confidence": 0.9}},
                },
                {
                    "target_table": "material.MBE_Growth", "owner_entity_id": "S01",
                    "fields": {"Growth_Rate_um_per_h_avg": {"status": "asserted", "raw_value": "Hall mobility 5×10^4 cm^2/Vs", "raw_unit": "cm^2/Vs", "normalized_value": None, "normalized_unit": "cm^2/Vs", "evidence_ids": ["EV-1"], "confidence": 0.1}},
                },
                {
                    "target_table": "material.Optical_Properties", "owner_entity_id": "S01",
                    "fields": {"PL_Peak_um": {"status": "asserted", "raw_value": "x=0.211", "raw_unit": None, "normalized_value": 0.211, "normalized_unit": None, "evidence_ids": ["EV-1"], "confidence": 0.3}},
                },
            ]
        }
        contracts = {
            "material.Sample_Master": {"properties": {"Growth_Method": {"type": "string"}}},
            "material.MBE_Growth": {"properties": {"Growth_Rate_um_per_h_avg": {"type": ["number", "null"]}}},
            "material.Optical_Properties": {"properties": {"PL_Peak_um": {"type": ["number", "null"]}}},
        }
        normalized, repairs = normalize_model_result(data, contracts)
        self.assertEqual([record["target_table"] for record in normalized["records"]], ["material.Sample_Master"])
        unresolved = normalized["unresolved"]
        self.assertGreaterEqual(len(unresolved), 2)
        self.assertTrue(any(item["suggested_field"] == "Growth_Rate_um_per_h_avg" for item in unresolved))
        self.assertTrue(any(item["suggested_field"] == "PL_Peak_um" for item in unresolved))
        self.assertTrue(any("method-child record" in item["action"] for item in repairs))

    def test_failed_task_isolated_and_completed_task_is_exported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            paper = make_paper(tmp)
            probe = tmp / "probe"
            ingest_paper(paper, probe)
            ids = [json.loads(line)["evidence_id"] for line in (probe / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()]
            paper_map = valid_map("paper-001", ids)
            provider = SequenceProvider([
                GenerationResponse(json.dumps(paper_map), paper_map, "sequence", "test", {}),
                GenerationResponse(json.dumps(valid_result("paper-001", ids[1])), valid_result("paper-001", ids[1]), "sequence", "test", {}),
            ])
            result = run_paper_workflow(paper, tmp / "run", provider, max_attempts=1)
            self.assertEqual(result.status, "NEEDS_REVIEW")
            state = json.loads((tmp / "run/workflow_state.json").read_text(encoding="utf-8"))
            self.assertTrue(state["task_failures"])
            self.assertTrue((tmp / "run/tasks/T01_material_growth/result.json").is_file())

    def test_dedicated_paper_map_provider_is_used_only_for_t00(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            paper = make_paper(tmp)
            probe = tmp / "probe"
            ingest_paper(paper, probe)
            ids = [json.loads(line)["evidence_id"] for line in (probe / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()]
            map_provider = SequenceProvider([
                GenerationResponse(json.dumps(valid_map("paper-001", ids)), valid_map("paper-001", ids), "sequence", "map-max", {}),
            ])
            task_provider = SequenceProvider([
                GenerationResponse(json.dumps(valid_result("paper-001", ids[1])), valid_result("paper-001", ids[1]), "sequence", "extract-flash", {}),
                GenerationResponse(json.dumps({
                    "schema_version": "1.0", "paper_id": "paper-001", "task_id": "T02", "task_type": "device_fabrication",
                    "records": [], "entity_revision_proposals": [], "unresolved": [],
                }), {
                    "schema_version": "1.0", "paper_id": "paper-001", "task_id": "T02", "task_type": "device_fabrication",
                    "records": [], "entity_revision_proposals": [], "unresolved": [],
                }, "sequence", "extract-flash", {}),
            ])
            run_paper_workflow(paper, tmp / "run", task_provider, paper_map_provider=map_provider)
            self.assertEqual(map_provider.calls, 1)
            self.assertEqual(task_provider.calls, 2)
            meta = json.loads((tmp / "run/model/T00/model_attempt_01.meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["model"], "map-max")

    def test_lossless_model_shape_repairs_are_recorded(self) -> None:
        repaired, changes = normalize_model_result({"records": [{"fields": {
            "Device_ID": {"state": "asserted", "raw_value": "D1"},
            "Bias_V": {"state": "asserted", "raw_value": -0.1},
        }}]})
        self.assertNotIn("Device_ID", repaired["records"][0]["fields"])
        self.assertEqual(repaired["records"][0]["fields"]["Bias_V"]["status"], "asserted")
        self.assertEqual(repaired["records"][0]["fields"]["Bias_V"]["raw_value"], "-0.1")
        self.assertGreaterEqual(len(changes), 3)

    def test_compatible_field_status_and_null_records_are_normalized(self) -> None:
        repaired, changes = normalize_model_result({
            "records": None,
            "unresolved": None,
        })
        self.assertEqual(repaired["records"], [])
        self.assertEqual(repaired["unresolved"], [])
        self.assertTrue(any("non-array records" in item["action"] for item in changes))

        repaired, changes = normalize_model_result({
            "records": [{
                "target_table": "material.Sample_Master",
                "fields": {
                    "Growth_Method": {
                        "status": "unresolved", "raw_value": "MBE",
                        "normalized_value": "MBE", "evidence_ids": ["EV-1"],
                        "confidence": 0.5,
                    }
                },
            }]
        })
        value = repaired["records"][0]["fields"]["Growth_Method"]
        self.assertEqual(value["status"], "uncertain")
        self.assertTrue(any("compatible field status" in item["action"] for item in changes))

        repaired, _ = normalize_model_result({
            "records": [{
                "target_table": "material.Electrical_Properties",
                "fields": {
                    "Mobility_cm2_Vs": {
                        "status": "derived", "raw_value": "1000",
                        "normalized_value": 1000, "evidence_ids": ["EV-1"],
                        "confidence": 0.5,
                    }
                },
            }]
        })
        value = repaired["records"][0]["fields"]["Mobility_cm2_Vs"]
        self.assertEqual(value["status"], "uncertain")
        self.assertEqual(value["evidence_type"], "derived")

    def test_schema_valid_raw_enum_can_fill_missing_normalized_value(self) -> None:
        data = {"records": [{"target_table": "device.Device_Master", "fields": {
            "Wavelength_Band": {"status": "asserted", "raw_value": "SWIR", "normalized_value": None}
        }}]}
        contracts = {"device.Device_Master": {"properties": {"Wavelength_Band": {"type": "string", "enum": ["SWIR", "MWIR"]}}}}
        repaired, changes = normalize_model_result(data, contracts)
        self.assertEqual(repaired["records"][0]["fields"]["Wavelength_Band"]["normalized_value"], "SWIR")
        self.assertTrue(any(item["action"] == "copied schema-valid raw scalar" for item in changes))

    def test_compact_field_is_expanded_to_strict_runtime_shape(self) -> None:
        data = {"records": [{"fields": {"Bias_V": {"s": "asserted", "r": "-0.1 V", "u": "V", "v": -0.1, "e": ["EV-1"], "c": 0.9}}}]}
        repaired, changes = normalize_model_result(data)
        value = repaired["records"][0]["fields"]["Bias_V"]
        self.assertEqual(value["normalized_value"], -0.1)
        self.assertEqual(value["normalized_unit"], "V")
        self.assertIn("expanded compact", changes[0]["action"])
        cv_data = {"records": [{"target_table": "material.Sample_Master", "fields": {"Growth_Method": {"s": "asserted", "r": "MBE", "u": None, "e": ["EV-1"], "c": 0.9}}}]}
        cv_repaired, _ = normalize_model_result(cv_data)
        self.assertEqual(cv_repaired["records"][0]["fields"]["Growth_Method"]["normalized_value"], "MBE")

    def test_unit_conversion_is_local_and_deterministic(self) -> None:
        data = {"records": [{"target_table": "material.MBE_Growth", "fields": {"Growth_Time_min": {"s": "asserted", "r": "2 h", "u": "h", "v": 2, "e": ["EV-1"], "c": 0.9}}}]}
        repaired, changes = normalize_model_result(data)
        value = repaired["records"][0]["fields"]["Growth_Time_min"]
        self.assertEqual(value["normalized_value"], 120)
        self.assertEqual(value["normalized_unit"], "min")
        self.assertTrue(any("deterministic conversion" in item["action"] for item in changes))

    def test_additional_unit_conversions_are_local_and_deterministic(self) -> None:
        for field_name, unit, expected, table in (
            ("Bias_V", "mV", 0.001, "device.Performance_IV"),
            ("Frequency_Hz", "kHz", 1000.0, "device.Performance_Noise"),
            ("Base_Pressure_Torr", "mbar", 0.750061683, "material.Equipment"),
        ):
            data = {"records": [{"target_table": table, "fields": {field_name: {"s": "asserted", "r": "1", "u": unit, "v": 1, "e": ["EV-1"], "c": 0.9}}}]}
            repaired, _ = normalize_model_result(data)
            self.assertAlmostEqual(repaired["records"][0]["fields"][field_name]["normalized_value"], expected)

    def test_legacy_candidate_and_omitted_confidence_are_normalized(self) -> None:
        data = {"records": [{"record_status": "candidate", "fields": {"Notes": {"s": "asserted", "r": "reported", "e": ["EV-1"]}}}]}
        repaired, _ = normalize_model_result(data)
        self.assertEqual(repaired["records"][0]["record_status"], "partial")
        self.assertEqual(repaired["records"][0]["fields"]["Notes"]["confidence"], 0.5)

    def test_omitted_nullable_unit_members_are_normalized_before_claim_validation(self) -> None:
        data = {"records": [{"fields": {"Growth_Method": {
            "status": "asserted", "raw_value": "MOCVD", "normalized_value": "MOCVD",
            "evidence_ids": ["EV-1"], "confidence": 0.95,
        }}}]}
        repaired, changes = normalize_model_result(data)
        value = repaired["records"][0]["fields"]["Growth_Method"]
        self.assertIsNone(value["raw_unit"])
        self.assertIsNone(value["normalized_unit"])
        self.assertTrue(any("nullable member" in item["action"] for item in changes))

    def test_schema_incompatible_assertion_is_retained_as_uncertain(self) -> None:
        data = {"records": [{"target_table": "device.Performance_IV", "fields": {"Test_Temperature_K": {"s": "asserted", "r": "room temperature", "e": ["EV-1"], "c": 0.9}}}]}
        contracts = {"device.Performance_IV": {"properties": {"Test_Temperature_K": {"type": "number"}}}}
        repaired, changes = normalize_model_result(data, contracts)
        value = repaired["records"][0]["fields"]["Test_Temperature_K"]
        self.assertEqual(value["status"], "uncertain")
        self.assertIsNone(value["normalized_value"])
        self.assertTrue(any("schema-incompatible" in item["action"] for item in changes))

    def test_numeric_inequality_is_not_silently_coerced_to_scalar(self) -> None:
        data = {"records": [{"target_table": "device.Device_Master", "fields": {
            "Fill_Factor_pct": {"s": "asserted", "r": "<40 %", "u": "%", "v": 40, "e": ["EV-1"], "c": 0.9}
        }}]}
        contracts = {"device.Device_Master": {"properties": {"Fill_Factor_pct": {"type": ["number", "null"]}}}}
        repaired, changes = normalize_model_result(data, contracts)
        value = repaired["records"][0]["fields"]["Fill_Factor_pct"]
        self.assertEqual(value["status"], "uncertain")
        self.assertIsNone(value["normalized_value"])
        self.assertTrue(any("qualified numeric" in item["action"] for item in changes))

    def test_incomplete_conflict_is_downgraded_without_losing_raw_value(self) -> None:
        data = {"records": [{"target_table": "device.Performance_IV", "fields": {
            "R0A_ohm_cm2": {"s": "conflict", "r": "25", "u": "ohm cm2", "v": 25, "e": ["EV-1"], "c": 0.9}
        }}]}
        repaired, changes = normalize_model_result(data, {
            "device.Performance_IV": {"properties": {"R0A_ohm_cm2": {"type": "number"}}}
        })
        value = repaired["records"][0]["fields"]["R0A_ohm_cm2"]
        self.assertEqual(value["status"], "uncertain")
        self.assertEqual(value["raw_value"], "25")
        self.assertTrue(any("incomplete conflict" in item["action"] for item in changes))

    def test_omitted_applicability_evidence_is_derived(self) -> None:
        data = {"records": [{"fields": {"Notes": {"s": "asserted", "r": "reported", "e": ["EV-1"], "c": 0.9}}}]}
        repaired, _ = normalize_model_result(data)
        self.assertEqual(repaired["records"][0]["applicability_evidence_ids"], ["EV-1"])

    def test_model_specific_unresolved_labels_are_normalized_without_loss(self) -> None:
        data = {"records": [], "unresolved": [{
            "issue_id": "U01", "kind": "no_target_field", "description": "breakdown voltage",
            "raw_value": "12 V", "evidence_ids": ["EV-1"],
        }]}
        repaired, changes = normalize_model_result(data)
        item = repaired["unresolved"][0]
        self.assertEqual(item["kind"], "out_of_schema")
        self.assertIn("original_kind=no_target_field", item["description"])
        self.assertTrue(any("mapped non-contract unresolved kind" in change["action"] for change in changes))


    def test_execution_map_splits_large_tasks_into_bounded_batches(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            paper = make_paper(tmp)
            run = tmp / "run"
            ingest_paper(paper, run)
            ids = [json.loads(line)["evidence_id"] for line in (run / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()]
            data = valid_map("paper-001", ids)
            device = data["entities"]["devices"][0]
            for number in range(2, 6):
                added = json.loads(json.dumps(device)); added["temp_id"] = f"D{number:02d}"
                data["entities"]["devices"].append(added)
            entity_ids = [item["temp_id"] for item in data["entities"]["devices"]]
            data["tasks"][-1] = {"task_id": "T02", "task_type": "device_performance", "entity_ids": entity_ids, "target_tables": ["device.Performance_IV", "device.Performance_Spectral", "device.Performance_Detectivity", "device.Performance_Noise", "device.Performance_FPA"], "evidence_ids": ids, "rationale": "performance", "status": "recommended"}
            execution = build_execution_map(run, data)
            tasks = [item for item in execution["tasks"] if item["task_type"] == "device_performance"]
            self.assertEqual([item["task_id"] for item in tasks], ["T02-B01", "T02-B02"])
            self.assertTrue(all(len(item["entity_ids"]) <= 3 for item in tasks))

    def test_execution_map_always_creates_master_anchor_tasks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            paper = make_paper(tmp)
            run = tmp / "run"
            ingest_paper(paper, run)
            ids = [json.loads(line)["evidence_id"] for line in (run / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()]
            data = valid_map("paper-001", ids)
            data["tasks"] = [
                {
                    "task_id": "T01", "task_type": "material_characterization",
                    "entity_ids": ["S01"], "target_tables": [
                        "material.Electrical_Properties", "material.Optical_Properties",
                    ], "evidence_ids": ids, "rationale": "characterization", "status": "recommended",
                },
                {
                    "task_id": "T02", "task_type": "device_performance",
                    "entity_ids": ["D01"], "target_tables": ["device.Performance_IV"],
                    "evidence_ids": ids, "rationale": "performance", "status": "recommended",
                },
            ]
            execution = build_execution_map(run, data)
            material = [item for item in execution["tasks"] if item["target_tables"] == ["material.Sample_Master"]]
            device = [item for item in execution["tasks"] if item["target_tables"] == ["device.Device_Master"]]
            self.assertEqual(len(material), 1)
            self.assertEqual(len(device), 1)
            self.assertEqual(material[0]["entity_ids"], ["S01"])
            self.assertEqual(device[0]["entity_ids"], ["D01"])

    def test_full_replay_retries_invalid_map_and_stages_candidates(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            paper = make_paper(tmp)
            probe = tmp / "probe"
            ingest_paper(paper, probe)
            ids = [json.loads(line)["evidence_id"] for line in (probe / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()]
            material = valid_result("paper-001", ids[1])
            device = {
                "schema_version": "1.0", "paper_id": "paper-001", "task_id": "T02",
                "task_type": "device_fabrication",
                "records": [{
                    "record_temp_id": "R01", "target_table": "device.Device_Master",
                    "owner_entity_id": "D01", "record_status": "partial",
                    "applicability_evidence_ids": [ids[1]],
                    "fields": {"Device_Alias": field("device A", ids[1])},
                }],
                "entity_revision_proposals": [], "unresolved": [],
            }
            responses = [
                GenerationResponse("{}", {}, "sequence", "test", {}),
                GenerationResponse(json.dumps(valid_map("paper-001", ids)), valid_map("paper-001", ids), "sequence", "test", {}),
                GenerationResponse(json.dumps(material), material, "sequence", "test", {}),
                GenerationResponse(json.dumps(device), device, "sequence", "test", {}),
            ]
            provider = SequenceProvider(responses)
            staged = []
            run = tmp / "workflow-run"
            result = run_paper_workflow(
                paper, run, provider, max_attempts=2,
                stage_callback=lambda path: staged.append(path.name) or {"records": 2},
            )
            state = json.loads((run / "workflow_state.json").read_text(encoding="utf-8"))
            events = [json.loads(line) for line in (run / "workflow_events.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(result.status, "NEEDS_REVIEW")
            self.assertEqual(result.task_ids, ["T01", "T02"])
            self.assertTrue(result.staged)
            self.assertEqual(provider.calls, 4)
            self.assertEqual(staged, ["workflow-run"])
            self.assertTrue((run / "model/T00/model_attempt_01.raw.txt").is_file())
            self.assertTrue((run / "35_tables.json").is_file())
            exported = json.loads((run / "35_tables.json").read_text(encoding="utf-8"))
            device_rows = exported["tables"]["device.Device_Master"]["rows"]
            self.assertEqual(device_rows[0]["Device_ID"], "D-paper-001-01")
            self.assertEqual(device_rows[0]["Sample_ID"], "S-paper-001-01")
            self.assertTrue((run / "entity_id_map.json").is_file())
            self.assertTrue((run / "model/T00/model_attempt_02.json").is_file())
            attempts = [json.loads(line) for line in (run / "model/T00/attempts.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([item["outcome"] for item in attempts], ["retry", "valid"])
            self.assertIn("STAGING", [event["to"] for event in events])
            self.assertEqual(state["paper_id"], "paper-001")
            self.assertEqual(state["tasks"]["T01"]["status"], "VALID")
            self.assertEqual(state["tasks"]["T02"]["status"], "VALID")


if __name__ == "__main__":
    unittest.main()
