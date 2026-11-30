"""Build the table-level prompt registry from frozen schemas plus reviewed relations."""

from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_ROOT = ROOT / "contracts" / "schema"
OUTPUT = ROOT / "configs" / "prompts" / "table_prompt_registry.json"
SYSTEM_FIELDS = {"Record_ID", "LIT_ID", "Sample_ID", "Device_ID"}

FAMILIES = {
    "literature_scope": {"material.Literature_Meta", "device.Literature_Meta"},
    "material_growth": {
        "material.Sample_Master", "material.MBE_Growth", "material.LPE_Growth",
        "material.MOCVD_Growth", "material.Bulk_Growth", "material.Substrate_Prep",
        "material.Doping", "material.Anneal", "material.Equipment",
    },
    "material_characterization": {
        "material.Electrical_Properties", "material.Optical_Properties",
        "material.Surface_Morphology", "material.Composition_Profile",
        "material.Characterization_Others", "material.Equipment",
    },
    "device_fabrication": {
        "device.Device_Master", "device.Wafer_Source", "device.Junction_Formation",
        "device.Etching_Process", "device.Passivation", "device.Metallization",
        "device.Anti_Reflection", "device.Backside_Process", "device.Hybridization",
        "device.Anneal_Device", "device.Doping_Profile", "device.Equipment",
    },
    "device_performance": {
        "device.Performance_IV", "device.Performance_Spectral",
        "device.Performance_Detectivity", "device.Performance_Noise",
        "device.Performance_FPA",
    },
}

SPLIT_KEYS = {
    "material.Literature_Meta": ["LIT_ID"],
    "material.Sample_Master": ["LIT_ID", "source_sample_identity"],
    "material.Anneal": ["Sample_ID", "Step"],
    "material.Composition_Profile": ["Sample_ID", "Direction", "Position_um"],
    "material.Electrical_Properties": ["Sample_ID", "Measurement_Temperature_K"],
    "material.Optical_Properties": ["Sample_ID", "Measurement_Temperature_K"],
    "material.Characterization_Others": ["Sample_ID", "Technique", "measurement_condition"],
    "device.Literature_Meta": ["LIT_ID"],
    "device.Device_Master": ["LIT_ID", "source_device_identity"],
    "device.Etching_Process": ["Device_ID", "Step_No"],
    "device.Passivation": ["Device_ID", "Layer_No"],
    "device.Metallization": ["Device_ID", "Layer_No"],
    "device.Anti_Reflection": ["Device_ID", "Layer_No"],
    "device.Anneal_Device": ["Device_ID", "Step"],
    "device.Performance_IV": ["Device_ID", "Test_Temperature_K", "Bias_V", "Light_Condition"],
    "device.Performance_Spectral": ["Device_ID", "Test_Temperature_K", "Wavelength_um", "Bias_V"],
    "device.Performance_Detectivity": ["Device_ID", "Test_Temperature_K", "Bias_V", "reported_test_condition"],
    "device.Performance_Noise": ["Device_ID", "Test_Temperature_K", "Bias_V", "Frequency_Hz"],
    "device.Performance_FPA": ["Device_ID", "Test_Temperature_K", "integration_or_frame_condition"],
}

COUPLING = {
    "material.Sample_Master": ["material.MBE_Growth", "material.LPE_Growth", "material.MOCVD_Growth", "material.Bulk_Growth", "material.Substrate_Prep", "material.Doping", "material.Anneal", "material.Equipment"],
    "device.Device_Master": ["device.Wafer_Source", "device.Junction_Formation", "device.Etching_Process", "device.Passivation", "device.Metallization", "device.Anti_Reflection", "device.Backside_Process", "device.Hybridization", "device.Anneal_Device", "device.Doping_Profile", "device.Equipment"],
    "device.Performance_Detectivity": ["device.Performance_Noise", "device.Performance_Spectral"],
}

SPARSE_METHOD = {
    "material.MBE_Growth": ["MBE"],
    "material.LPE_Growth": ["LPE"],
    "material.MOCVD_Growth": ["MOCVD"],
    "material.Bulk_Growth": ["Bridgman", "THM", "SSR"],
}

REVIEW = {
    "material.Equipment": "Equipment can support several process records; equipment-to-step linkage needs review.",
    "device.Equipment": "Equipment can support several process records; equipment-to-step linkage needs review.",
    "device.Performance_Detectivity": "Schema has no explicit wavelength column; retain an explicit but unmappable wavelength only in runtime unresolved evidence.",
}

FIELD_SEMANTICS = {
    "material.Sample_Master": {
        "Composition_x": "Cd摩尔分数。若原文为显式Hg_aCd_bTe化学式，x是Cd系数b；不得误取Hg系数a。仅允许直接数值化学式或明确报告的x。",
        "Layer_Thickness_um": "所代表样品的单个材料层厚度；HgCdTe外延层可存此字段。缓冲层厚度用Buffer_Thickness_um；整体/总厚度用Total_Thickness_um。",
        "Total_Thickness_um": "仅整体/总厚度或晶锭厚度；明确命名的active/absorber/cap/buffer/epilayer单层厚度用Layer_Thickness_um或相应层字段。",
    },
    "material.Surface_Morphology": {
        "EPD_cm2": "腐蚀坑面密度，物理单位为cm^-2（每平方厘米）；不得按面积cm^2解释。",
    },
    "device.Performance_IV": {
        "Bias_V": "Bias of an applied I-V/current point only. Do not put breakdown voltage, threshold voltage, sweep limit, or voltage range here; omit for an R0A-only report unless a bias is explicitly stated.",
        "R0A_ohm_cm2": "Zero-bias differential resistance-area product; it does not require an invented Bias_V=0.",
    },
    "device.Junction_Formation": {
        "Junction_Method": "Describe how the electrical junction is formed. Isolation-only implantation/etching is not junction formation.",
    },
}


def families_for(name: str) -> list[str]:
    if name.endswith(".Quality_Tag_Provenance"):
        return ["workflow_generated"]
    matches = [family for family, tables in FAMILIES.items() if name in tables]
    if not matches:
        raise ValueError(f"Expected at least one task family for {name}")
    return matches


def coupled_tables(name: str) -> list[str]:
    related = set(COUPLING.get(name, []))
    for anchor, members in COUPLING.items():
        if name in members:
            related.add(anchor)
    return sorted(related)


def default_split(name: str) -> list[str]:
    domain, table = name.split(".")
    owner = "Sample_ID" if domain == "material" else "Device_ID"
    if table in {"Literature_Meta", "Sample_Master", "Device_Master"}:
        return SPLIT_KEYS[name]
    return [owner, "distinct_source_record_or_condition"]


def build() -> dict:
    tables = []
    for path in sorted(SCHEMA_ROOT.glob("*/*.schema.json")):
        domain, table = path.parent.name, path.stem.replace(".schema", "")
        name = f"{domain}.{table}"
        schema = json.loads(path.read_text(encoding="utf-8"))
        properties = schema["properties"]
        enum_fields = {
            field: list(spec.get("x-controlled-vocabulary", []))
            for field, spec in properties.items()
            if isinstance(spec.get("x-controlled-vocabulary"), list)
        }
        unit_fields = [
            field for field in properties
            if any(token in field for token in ("_um", "_nm", "_K", "_C", "_min", "_h", "_Hz"))
        ]
        parent = None
        if table not in {"Literature_Meta", "Sample_Master", "Device_Master", "Quality_Tag_Provenance"}:
            parent = f"{domain}.{'Sample_Master' if domain == 'material' else 'Device_Master'}"
        tables.append({
            "qualified_table": name,
            "task_families": families_for(name),
            "extraction_owner": "workflow" if name.endswith(".Quality_Tag_Provenance") else "llm_candidate",
            "parent_table": parent,
            "coupled_with": coupled_tables(name),
            "may_run_separately_after_entity_map": table not in {"Sample_Master", "Device_Master"},
            "split_key": SPLIT_KEYS.get(name, default_split(name)),
            "schema_path": path.relative_to(ROOT).as_posix(),
            "extractable_fields": [field for field in properties if field not in SYSTEM_FIELDS],
            "database_required_fields": [
                field for field, spec in properties.items()
                if spec.get("x-spec-required") is True and field not in SYSTEM_FIELDS
            ],
            "candidate_policy": "Missing database-required fields are allowed during candidate extraction and block only final publication.",
            "enum_missingness_policy": {
                "candidate_stage": "Omit missing Claims; never generate NA.",
                "review_projection": "Materialize NA only after field-level applicability and source-completeness review.",
                "pending": "Keep source_incomplete, unreadable, and pending_review empty.",
                "explicit_unknown": "Retain the exact source-backed term in the target field and flag it in unresolved.vocab_extension_candidate for vocabulary review.",
            },
            "cv_fields": enum_fields,
            "unit_sensitive_fields": unit_fields,
            "field_semantics": FIELD_SEMANTICS.get(name, {}),
            "sparse_applicability": {
                "allowed": name in SPARSE_METHOD,
                "trigger_growth_methods": SPARSE_METHOD.get(name, []),
                "requires_evidence": name in SPARSE_METHOD,
            },
            "human_review_note": REVIEW.get(name),
        })
    return {
        "registry_version": "v4-open-cv-na-2026-11-22",
        "authority": [
            "contracts/schema/**/*.schema.json",
            "contracts/vocab/*.csv",
            "contracts/rules/unit_conversion.yaml",
            "configs/prompts/prompt_contract.md",
        ],
        "table_count": len(tables),
        "tables": tables,
    }


def main() -> None:
    value = build()
    OUTPUT.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {OUTPUT} ({value['table_count']} tables)")


if __name__ == "__main__":
    main()
