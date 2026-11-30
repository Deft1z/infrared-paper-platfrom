from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from infrared_extraction.extraction import build_task, validate_and_publish_task_result
from infrared_extraction.ingest import ingest_paper
from infrared_extraction.persistence import build_candidate_snapshot

from test_extraction import valid_result
from test_ingest import make_paper
from test_planning import valid_map


class StagingProjectionTests(unittest.TestCase):
    def test_snapshot_preserves_incomplete_candidate_and_is_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp = Path(directory)
            paper = make_paper(tmp)
            run = tmp / "run"
            ingest_paper(paper, run)
            ids = [json.loads(line)["evidence_id"] for line in (run / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()]
            (run / "paper_map.json").write_text(json.dumps(valid_map("paper-001", ids)), encoding="utf-8")
            build_task(run, "T01")
            response = tmp / "response.json"
            response.write_text(json.dumps(valid_result("paper-001", ids[1])), encoding="utf-8")
            validate_and_publish_task_result(response, run, "T01")

            first = build_candidate_snapshot(run)
            second = build_candidate_snapshot(run)
            self.assertEqual(first["run"]["run_key"], second["run"]["run_key"])
            self.assertEqual(first["records"][0]["eligibility_status"], "eligible_candidate")
            self.assertEqual(first["records"][0]["missing_core_fields"], [])
            self.assertFalse(first["records"][0]["publication_ready"])
            self.assertEqual(first["entities"][0]["temporary_id"], "S01")
            self.assertEqual(len(first["run"]["prompt_version"]), 64)

            manifest_path = run / "tasks/T01_material_growth/prompt_manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["test_revision"] = 2
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            changed = build_candidate_snapshot(run)
            self.assertNotEqual(first["run"]["run_key"], changed["run"]["run_key"])


if __name__ == "__main__":
    unittest.main()
