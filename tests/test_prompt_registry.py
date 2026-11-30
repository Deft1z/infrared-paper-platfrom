from __future__ import annotations

import json
import unittest
from pathlib import Path

from scripts.build_prompt_registry import SYSTEM_FIELDS, build


class PromptRegistryTests(unittest.TestCase):
    def test_every_llm_task_family_has_a_template(self) -> None:
        root = Path(__file__).resolve().parents[1]
        for family in ("material_growth", "material_characterization", "device_fabrication", "device_performance"):
            self.assertTrue((root / "configs" / "prompts" / f"{family}.md").is_file())

    def test_registry_covers_every_schema_once(self) -> None:
        registry = build()
        names = [item["qualified_table"] for item in registry["tables"]]
        self.assertEqual(registry["table_count"], 35)
        self.assertEqual(len(names), len(set(names)))

    def test_model_fields_exclude_database_identifiers(self) -> None:
        for table in build()["tables"]:
            self.assertFalse(set(table["extractable_fields"]) & SYSTEM_FIELDS)

    def test_provenance_is_workflow_generated(self) -> None:
        provenance = [item for item in build()["tables"] if item["qualified_table"].endswith(".Quality_Tag_Provenance")]
        self.assertEqual(len(provenance), 2)
        self.assertTrue(all(item["extraction_owner"] == "workflow" for item in provenance))

    def test_material_equipment_can_serve_growth_and_characterization(self) -> None:
        equipment = next(item for item in build()["tables"] if item["qualified_table"] == "material.Equipment")
        self.assertEqual(set(equipment["task_families"]), {"material_growth", "material_characterization"})

    def test_method_children_require_evidence_for_sparse_candidates(self) -> None:
        sparse = [item for item in build()["tables"] if item["sparse_applicability"]["allowed"]]
        self.assertEqual({item["qualified_table"] for item in sparse}, {
            "material.MBE_Growth", "material.LPE_Growth",
            "material.MOCVD_Growth", "material.Bulk_Growth",
        })
        self.assertTrue(all(item["sparse_applicability"]["requires_evidence"] for item in sparse))

    def test_formal_registry_has_no_boundary_extensions(self) -> None:
        root = Path(__file__).resolve().parents[1]
        registry = json.loads((root / "contracts" / "schema" / "field_registry.json").read_text(encoding="utf-8"))
        fields = [field for domain in registry["domains"] for table in domain["tables"] for field in table["fields"]]
        self.assertNotIn("contract_extension", {field["spec_type"] for field in fields})
        band = next(table for domain in registry["domains"] for table in domain["tables"] if table["name"] == "Device_Master")
        wavelength = next(field for field in band["fields"] if field["name"] == "Wavelength_Band")
        self.assertNotIn("NIR", wavelength["cv_values"])


if __name__ == "__main__":
    unittest.main()
