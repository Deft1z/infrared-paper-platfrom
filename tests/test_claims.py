from __future__ import annotations

import unittest

from infrared_extraction.extraction.claims import claim_bundle_to_result, result_to_claim_bundle


class ClaimLayerTests(unittest.TestCase):
    def test_result_claim_round_trip_is_lossless(self) -> None:
        result = {
            "schema_version": "1.0", "paper_id": "p1", "task_id": "T01", "task_type": "material_growth",
            "records": [{
                "record_temp_id": "R01", "target_table": "material.Sample_Master", "owner_entity_id": "S01",
                "record_status": "partial", "applicability_evidence_ids": ["EV-1"],
                "fields": {"Growth_Method": {"status": "asserted", "raw_value": "MBE", "raw_unit": None,
                    "normalized_value": "MBE", "normalized_unit": None, "evidence_ids": ["EV-1"], "confidence": 0.9}},
            }],
            "entity_revision_proposals": [], "unresolved": [],
        }
        bundle = result_to_claim_bundle(result)
        self.assertEqual(bundle["claims"][0]["field_name"], "Growth_Method")
        self.assertTrue(bundle["claims"][0]["claim_id"].startswith("CLM-"))
        self.assertEqual(claim_bundle_to_result(bundle), result)

    def test_duplicate_claim_for_same_record_field_is_rejected(self) -> None:
        result = {
            "schema_version": "1.0", "paper_id": "p1", "task_id": "T01", "task_type": "material_growth",
            "records": [{"record_temp_id": "R01", "target_table": "material.Sample_Master", "owner_entity_id": "S01",
                "record_status": "partial", "applicability_evidence_ids": [], "fields": {}}],
            "entity_revision_proposals": [], "unresolved": [],
        }
        bundle = result_to_claim_bundle(result)
        claim = {"claim_id": "CLM-a", "paper_id": "p1", "task_id": "T01", "record_temp_id": "R01",
                 "target_table": "material.Sample_Master", "owner_entity_id": "S01", "field_name": "Notes", "field_value": {}}
        bundle["claims"] = [claim, dict(claim, claim_id="CLM-b")]
        with self.assertRaisesRegex(ValueError, "Duplicate field claim"):
            claim_bundle_to_result(bundle)


if __name__ == "__main__":
    unittest.main()
