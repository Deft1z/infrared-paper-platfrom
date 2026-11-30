from __future__ import annotations

import unittest

from infrared_extraction.identity import (
    build_entity_id_map,
    linked_sample_id,
    resolve_entity_id,
)


class EntityIdResolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.paper_map = {
            "entities": {
                "samples": [{"temp_id": "S01", "aliases": ["sample A"]}],
                "devices": [{
                    "temp_id": "D01",
                    "aliases": ["device A"],
                    "sample_link": {
                        "status": "linked",
                        "sample_temp_id": "S01",
                        "evidence_ids": ["EV-01"],
                    },
                }],
            }
        }
        self.id_map = build_entity_id_map("paper-001", self.paper_map)

    def test_local_ids_become_paper_unique_ids(self) -> None:
        self.assertEqual(
            self.id_map["entities"]["S01"]["global_id"],
            "S-paper-001-01",
        )
        self.assertEqual(
            self.id_map["entities"]["D01"]["global_id"],
            "D-paper-001-01",
        )

    def test_resolution_is_type_safe(self) -> None:
        self.assertEqual(
            resolve_entity_id("S01", "sample", self.id_map),
            ("S-paper-001-01", "resolved"),
        )
        self.assertEqual(
            resolve_entity_id("S01", "device", self.id_map),
            (None, "entity_type_mismatch"),
        )
        self.assertEqual(
            resolve_entity_id("S-paper-001-01", "sample", self.id_map),
            ("S-paper-001-01", "already_global"),
        )

    def test_device_sample_link_is_resolved(self) -> None:
        self.assertEqual(
            linked_sample_id("D01", self.id_map),
            ("S-paper-001-01", "linked"),
        )


if __name__ == "__main__":
    unittest.main()
