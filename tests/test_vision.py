from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from infrared_extraction.ingest import ingest_paper
from infrared_extraction.llm import GenerationResponse
from infrared_extraction.extraction.prompt_assembler import assemble_professional_prompt
from infrared_extraction.vision import enrich_figure_blocks

from test_ingest import make_paper


class FakeVisionProvider:
    model = "deepseek-flash"
    reasoning_effort = "max"
    image_detail = "original"

    def __init__(self) -> None:
        self.calls = 0

    def generate_json(self, request):
        self.calls += 1
        self.last_request = request
        return GenerationResponse(
            raw_text='{"figure_type":"plot","axis":{"x_label":"Bias","y_label":"Noise","x_scale":"linear","y_scale":"log"},"legends":[],"explicit_values":[],"curve_observations":[],"readability":"high"}',
            parsed_json={
                "figure_type": "plot",
                "axis": {"x_label": "Bias", "y_label": "Noise", "x_scale": "linear", "y_scale": "log"},
                "legends": [],
                "explicit_values": [],
                "curve_observations": [],
                "readability": "high",
            },
            provider="deepseek",
            model="deepseek-flash",
            usage={"total_tokens": 10},
        )


class PayloadVisionProvider(FakeVisionProvider):
    def __init__(self, payload, raw_text=None, *, parsed_payload=True) -> None:
        super().__init__()
        self.payload = payload
        self.raw_text = raw_text or json.dumps(payload, ensure_ascii=False)
        self.parsed_payload = parsed_payload

    def generate_json(self, request):
        self.calls += 1
        return GenerationResponse(
            raw_text=self.raw_text,
            parsed_json=self.payload if self.parsed_payload else None,
            provider="deepseek",
            model="deepseek-flash",
            usage={"total_tokens": 10},
        )


class VisionEnrichmentTests(unittest.TestCase):
    def test_vision_analysis_is_attached_to_derived_figure_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            paper = make_paper(tmp)
            run = tmp / "run"
            ingest_paper(paper, run)
            blocks = [json.loads(line) for line in (run / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()]
            figure = next(block for block in blocks if block["source_type"] == "figure")
            provider = FakeVisionProvider()

            summary = enrich_figure_blocks(run, provider, evidence_ids=[figure["evidence_id"]])

            self.assertEqual(provider.calls, 1)
            self.assertIn("视觉取证智能体", provider.last_request.prompt)
            self.assertEqual(len(provider.last_request.image_paths), 1)
            self.assertIn(figure["evidence_id"], provider.last_request.image_contexts[0])
            self.assertEqual(summary["succeeded"], 1)
            updated = [json.loads(line) for line in (run / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()]
            updated_figure = next(block for block in updated if block["evidence_id"] == figure["evidence_id"])
            self.assertEqual(updated_figure["metadata"]["vision_status"], "analyzed")
            self.assertEqual(updated_figure["metadata"]["vision_model"], "deepseek-flash")
            vision_record_path = run / "vision" / f"{figure['evidence_id']}.json"
            self.assertTrue(vision_record_path.is_file())
            vision_record = json.loads(vision_record_path.read_text(encoding="utf-8"))
            self.assertRegex(vision_record["image_sha256"], r"^[0-9a-f]{64}$")
            self.assertEqual(vision_record["requested_model"], "deepseek-flash")
            self.assertEqual(vision_record["reasoning_effort"], "max")
            self.assertEqual(vision_record["image_detail"], "original")
            evidence_map = json.loads((run / "evidence_map.json").read_text(encoding="utf-8"))
            self.assertEqual(evidence_map[figure["evidence_id"]]["metadata"]["vision_status"], "analyzed")
            self.assertIn("Vision analysis", (run / "paper_review.html").read_text(encoding="utf-8"))
            self.assertIn("vision_enrichment", json.loads((run / "run_manifest.json").read_text(encoding="utf-8")))

    def test_common_flat_axis_and_type_aliases_are_normalized(self) -> None:
        payload = {
            "type": "spectral response plot",
            "x_label": "Wavelength (μm)",
            "y_label": "Response",
            "x_scale": "linear",
            "y_scale": "log",
            "legends": [],
            "explicit_values": [],
            "curve_observations": [],
            "readability": "high",
        }
        self._run_payload_and_assert(payload, expected_status="analyzed", expected_quality="normalized")

    def test_fenced_json_is_recovered_when_provider_does_not_parse_it(self) -> None:
        payload = {
            "figure_type": "spectral response plot", "axis": {"x_label": "Wavelength (μm)", "y_label": "Response", "x_scale": "linear", "y_scale": "log"},
            "legends": [], "explicit_values": [], "curve_observations": [], "readability": "medium",
        }
        self._run_payload_and_assert(
            payload, expected_status="analyzed", expected_quality="complete",
            raw_text="```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```", parsed_payload=False,
        )

    def test_missing_observations_are_saved_as_partial_not_failed(self) -> None:
        payload = {
            "analysis": {
                "type": "plot",
                "axis": {"x_label": "Bias"},
                "curve_observations": [{"curve": "curve A", "trend": "rises", "approximate": True}],
            }
        }
        self._run_payload_and_assert(payload, expected_status="partial", expected_quality="partial")

    def test_normalized_vision_quality_is_included_in_extraction_prompt(self) -> None:
        root = Path(__file__).resolve().parents[1]
        table = "device.Anneal_Device"
        request = {
            "schema_version": "1.0", "paper_id": "paper", "task_id": "T01",
            "task_type": "device_fabrication", "entity_ids": [], "entities": [],
            "target_tables": [table], "task_context": {},
            "contract_versions": {"business_contract": "1", "runtime_contract": "1"},
            "table_contracts": {table: json.loads((root / "contracts" / "schema" / "device" / "Anneal_Device.schema.json").read_text(encoding="utf-8"))},
            "evidence_blocks": [{
                "evidence_id": "EV-test", "source_type": "figure", "text": "Fig. 1",
                "metadata": {
                    "vision_status": "partial",
                    "vision_analysis_quality": {"status": "partial", "missing_fields": ["readability"]},
                    "vision_analysis": {"figure_type": "plot", "explicit_values": []},
                },
            }],
        }

        prompt, _ = assemble_professional_prompt(root, request, {})

        self.assertIn('"vision_status":"partial"', prompt)
        self.assertIn('"missing_fields":["readability"]', prompt)

    def _run_payload_and_assert(self, payload, *, expected_status, expected_quality, raw_text=None, parsed_payload=True) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            paper = make_paper(tmp)
            run = tmp / "run"
            ingest_paper(paper, run)
            blocks = [json.loads(line) for line in (run / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()]
            figure = next(block for block in blocks if block["source_type"] == "figure")
            provider = PayloadVisionProvider(payload, raw_text, parsed_payload=parsed_payload)
            summary = enrich_figure_blocks(run, provider, evidence_ids=[figure["evidence_id"]])

            updated = [json.loads(line) for line in (run / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()]
            updated_figure = next(block for block in updated if block["evidence_id"] == figure["evidence_id"])
            self.assertEqual(updated_figure["metadata"]["vision_status"], expected_status)
            self.assertEqual(updated_figure["metadata"]["vision_analysis_quality"]["status"], expected_quality)
            vision_record = json.loads((run / "vision" / f"{figure['evidence_id']}.json").read_text(encoding="utf-8"))
            self.assertIn("raw_text", vision_record)
            self.assertEqual(summary["failed"], 0)
            if expected_status == "partial":
                self.assertEqual(summary["partial"], 1)
                self.assertEqual(vision_record["status"], "partial")
            else:
                self.assertEqual(summary["succeeded"], 1)
                self.assertEqual(vision_record["result"]["figure_type"], "spectral response plot")
                self.assertEqual(vision_record["result"]["axis"]["x_label"], "Wavelength (μm)")


if __name__ == "__main__":
    unittest.main()
