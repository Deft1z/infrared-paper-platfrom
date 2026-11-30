from __future__ import annotations

import html
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

from infrared_extraction.paths import resource_root
from typing import Any

from jsonschema import Draft202012Validator

from infrared_extraction.skill_policy import load_model_core


RUNTIME_VERSION = "1.0"
CITED_MARKER_RE = re.compile(r"\b(previously reported|reported by|as reported|according to|literature|cited in|refs?\.?\s*\[?\d+)\b", re.I)
TASK_TABLES: dict[str, set[str]] = {
    "literature_scope": {
        "material.Literature_Meta", "device.Literature_Meta",
    },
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

# Provider-facing compatibility vocabulary.  The canonical Paper Map contract
# remains deliberately small; these aliases only make model output
# interoperable before local schema validation.
PAPER_MAP_SCOPE_ALIASES = {
    "original": "original_experiment",
    "experiment": "original_experiment",
    "original_paper": "original_experiment",
    "review": "review_or_background",
    "background": "review_or_background",
    "review_background": "review_or_background",
    "unknown": "uncertain",
}
PAPER_MAP_DOMAIN_ALIASES = {
    "growth": "material_growth",
    "material": "material_growth",
    "characterization": "material_characterization",
    "device": "device_fabrication",
    "fabrication": "device_fabrication",
    "performance": "device_performance",
    "device_metrics": "device_performance",
}
PAPER_MAP_TASK_ALIASES = {
    "scope": "literature_scope",
    "growth": "material_growth",
    "characterization": "material_characterization",
    "fabrication": "device_fabrication",
    "performance": "device_performance",
}
PAPER_MAP_STATUS_ALIASES = {
    "planned": "recommended",
    "ready": "recommended",
    "run": "recommended",
    "required": "recommended",
    "not_needed": "optional",
    "blocked": "blocked_by_ambiguity",
    "uncertain": "blocked_by_ambiguity",
}
PAPER_MAP_ENTITY_STATUS_ALIASES = {
    "current_paper": "explicit",
    "current": "explicit",
    "reported": "explicit",
    "reference": "implicit",
    "comparison": "implicit",
    "group": "grouped",
    "unknown": "uncertain",
}
PAPER_MAP_SAMPLE_TYPE_ALIASES = {
    "sample": "material_sample", "specimen": "material_sample", "material": "material_sample",
    "epilayer": "epitaxial_layer", "epitaxial": "epitaxial_layer", "epi_layer": "epitaxial_layer",
    "buffer": "buffer_layer", "bufferlayer": "buffer_layer", "substrate_material": "substrate",
    "comparator": "comparison_object", "comparison": "comparison_object", "reference": "comparison_object",
    "simulation": "simulation_object", "model": "simulation_object",
}
PAPER_MAP_DEVICE_TYPE_ALIASES = {
    "detector_device": "detector", "infrared_detector": "detector", "fpa": "detector_array",
    "focal_plane_array": "detector_array", "array": "detector_array", "diode": "test_diode",
    "test_structure": "tunnel_test_structure", "tunnel_structure": "tunnel_test_structure",
    "tunnel": "tunnel_contact", "contact": "tunnel_contact",
    "comparator": "comparison_object", "comparison": "comparison_object", "reference": "comparison_object",
    "simulation": "simulation_object", "model": "simulation_object",
}
PAPER_MAP_INCLUSION_ALIASES = {
    "target": "include", "included": "include", "eligible": "include", "extract": "include",
    "context": "context_only", "contextual": "context_only", "background": "context_only",
    "exclude_from_tables": "exclude", "not_target": "exclude", "skip": "exclude",
    "ambiguous": "unresolved", "uncertain": "unresolved", "review": "unresolved",
}
PAPER_MAP_SOURCE_STATES = {
    "original_experiment", "review_background", "cited_literature", "simulation", "design_target", "uncertain",
}
PAPER_MAP_SOURCE_STATE_ALIASES = {
    "original": "original_experiment", "experiment": "original_experiment",
    "review": "review_background", "background": "review_background",
    "review_or_background": "review_background", "cited": "cited_literature",
    "literature": "cited_literature", "modeling": "simulation", "modelling": "simulation",
    "simulated": "simulation", "target": "design_target", "unknown": "uncertain",
}
PAPER_MAP_PREDICATE_ALIASES = {
    "fabricated_from": "fabricated_on",
    "made_from": "fabricated_on",
    "based_on": "derived_from",
    "grown_from": "derived_from",
    "contains": "part_of",
    "compared_to": "compared_with",
}
PAPER_MAP_CONFIDENCE_ALIASES = {
    "very_high": 0.95,
    "high": 0.9,
    "strong": 0.9,
    "medium": 0.6,
    "moderate": 0.6,
    "low": 0.3,
    "weak": 0.3,
    "uncertain": 0.2,
}

PAPER_MAP_SOURCE_STATE_BY_SCOPE = {
    "original_experiment": "original_experiment",
    "review_or_background": "review_background",
    "mixed": "uncertain",
    "uncertain": "uncertain",
}


@dataclass(frozen=True)
class ValidationIssue:
    severity: str
    code: str
    path: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {
            "severity": self.severity,
            "code": self.code,
            "path": self.path,
            "message": self.message,
        }


def _project_root() -> Path:
    return resource_root()


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_evidence(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "evidence_blocks.jsonl"
    if not path.is_file():
        raise FileNotFoundError(f"Missing evidence layer: {path}")
    blocks = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not blocks:
        raise ValueError("The evidence layer is empty")
    return blocks


def _prompt_evidence(block: dict[str, Any]) -> dict[str, Any]:
    """Keep every evidence block while dropping parser-only duplication."""
    item = {
        "evidence_id": block["evidence_id"],
        "source_type": block["source_type"],
        "section": block.get("section"),
        "source_locator": block.get("source_locator"),
        "parser_page_index": block.get("parser_page_index"),
        "pdf_page_number": block.get("pdf_page_number"),
        "text": str(block.get("text", ""))[:2_800],
        "text_truncated": len(str(block.get("text", ""))) > 2_800,
        "text_char_start": block.get("text_char_start"),
        "text_char_end": block.get("text_char_end"),
        "pdf_bbox": block.get("pdf_bbox"),
    }
    if block.get("table_rows") is not None:
        item["table_rows"] = block["table_rows"]
    if block.get("image_path") is not None:
        item["image_path"] = block["image_path"]
        item["image_polygon"] = block.get("image_polygon")
    vision_analysis = (block.get("metadata") or {}).get("vision_analysis")
    if vision_analysis is not None:
        item["vision_analysis"] = vision_analysis
    return item


def _compact_words(value: Any) -> set[str]:
    return {
        token.lower()
        for token in re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}", str(value or ""))
    }


def _evidence_supports_entity(entity: dict[str, Any], blocks_by_id: dict[str, dict[str, Any]]) -> bool:
    evidence_text = " ".join(
        f"{blocks_by_id.get(evidence_id, {}).get('text', '')} "
        + " ".join(
            " | ".join(str(cell) for cell in row)
            for row in (blocks_by_id.get(evidence_id, {}).get("table_rows") or [])
        )
        for evidence_id in entity.get("evidence_ids", [])
    ).lower()
    if not evidence_text.strip():
        return False
    aliases = [str(alias).lower() for alias in entity.get("aliases", []) if str(alias).strip()]
    if any(alias in evidence_text for alias in aliases):
        return True
    description_words = _compact_words(entity.get("description"))
    evidence_words = _compact_words(evidence_text)
    return len(description_words & evidence_words) >= 2


def prepare_paper_map(
    run_dir: Path,
    project_root: Path | None = None,
    *,
    include_skill_core: bool = False,
) -> tuple[Path, Path]:
    run_dir = run_dir.resolve()
    root = (project_root or _project_root()).resolve()
    blocks = load_evidence(run_dir)
    paper_ids = {str(block["paper_id"]) for block in blocks}
    if len(paper_ids) != 1:
        raise ValueError(f"Expected one paper_id in evidence layer, found {sorted(paper_ids)}")
    paper_id = paper_ids.pop()
    contract_lock = _load_json(root / "contracts" / "CONTRACT_LOCK.json")
    paper_map_schema = _load_json(root / "contracts" / "runtime" / "paper_map.schema.json")
    request = {
        "schema_version": RUNTIME_VERSION,
        "paper_id": paper_id,
        "task_id": "T00",
        "task_type": "literature_scope",
        "entity_ids": [],
        "entities": [],
        "target_tables": sorted(set().union(*TASK_TABLES.values())),
        "task_context": {"purpose": "identify paper scope, entities, relations, and downstream mining tasks"},
        "table_contracts": {},
        "evidence_blocks": [_prompt_evidence(block) for block in blocks],
        "unit_policy": "No field-value extraction or unit conversion is performed during Paper Map planning.",
        "contract_versions": {
            "business_contract": contract_lock["lock_version"],
            "runtime_contract": RUNTIME_VERSION,
        },
    }
    request_schema = _load_json(root / "contracts" / "runtime" / "task_request.schema.json")
    Draft202012Validator.check_schema(request_schema)
    Draft202012Validator(request_schema).validate(request)
    request_path = run_dir / "paper_map_request.json"
    _write_json(request_path, request)

    # The full runtime schema remains the local validation authority.  The
    # model receives a compact response contract to avoid repeating hundreds of
    # schema lines while still making the output shape explicit.
    compact_schema = {
        "required": ["schema_version", "paper_id", "scope", "source_state", "scope_evidence_ids", "domains", "entities", "relations", "tasks", "unresolved"],
        "source_state": "deterministically derived from scope; mixed/uncertain scope becomes uncertain",
        "entities": {
            "samples": "[{temp_id,aliases,description,evidence_ids,entity_status,object_type,inclusion_status,source_state,source_state_evidence_ids,source_state_reason}]",
            "devices": "[{temp_id,aliases,description,evidence_ids,entity_status,object_type,inclusion_status,source_state,source_state_evidence_ids,source_state_reason,sample_link}]",
        },
        "tasks": "[{task_id,task_type,entity_ids,target_tables,evidence_ids,rationale,status}]",
        "relations": "[{subject_id,predicate,object_id,evidence_ids,confidence}]",
        "unresolved": "[{issue_id,kind,description,evidence_ids,affects}]",
        "sample_link": "{status,sample_temp_id,evidence_ids}",
        "schema_version": paper_map_schema["properties"]["schema_version"]["const"],
        "object_type": {
            entity: paper_map_schema["$defs"][entity]["properties"]["object_type"]["enum"]
            for entity in ("sample", "device")
        },
        "unresolved_kinds": paper_map_schema["$defs"]["unresolved"]["properties"]["kind"]["enum"],
    }
    compact_request = {
        "paper_id": request["paper_id"], "task_id": request["task_id"],
        "task_type": request["task_type"], "evidence_blocks": request["evidence_blocks"],
        "task_context": request["task_context"], "contract_versions": request["contract_versions"],
        "task_tables": {family: sorted(tables) for family, tables in TASK_TABLES.items()},
    }
    template = (root / "configs" / "prompts" / "paper_map.md").read_text(encoding="utf-8")
    prompt = template.replace("{{PAPER_MAP_SCHEMA}}", json.dumps(compact_schema, ensure_ascii=False, separators=(",", ":")))
    prompt = prompt.replace("{{PAPER_MAP_REQUEST}}", json.dumps(compact_request, ensure_ascii=False, separators=(",", ":")))
    components = ["configs/prompts/paper_map.md", "contracts/runtime/paper_map.schema.json"]
    skill_manifest = None
    if include_skill_core:
        skill_core, skill_manifest = load_model_core(root)
        prompt = f"<project_skill_core>\n{skill_core}\n</project_skill_core>\n\n{prompt}"
        components.insert(0, skill_manifest["path"])
    _write_json(run_dir / "paper_map_prompt_manifest.json", {
        "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        "skill_core": skill_manifest,
        "component_paths": components,
    })
    prompt_path = run_dir / "paper_map_prompt.md"
    prompt_path.write_text(prompt, encoding="utf-8")
    return request_path, prompt_path


def normalize_paper_map_result(data: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Normalize common provider aliases into the frozen Paper Map contract.

    This is intentionally a narrow compatibility layer, not a semantic
    repairer.  It changes spelling/shape aliases that are unambiguous and
    leaves scientific attribution unresolved when the model did not provide
    enough evidence.  The raw provider response is still persisted by the
    workflow for audit.
    """
    normalized = json.loads(json.dumps(data, ensure_ascii=False))
    repairs: list[dict[str, str]] = []

    def note(path: str, action: str) -> None:
        repairs.append({"path": path, "action": action})

    def unique(values: Any) -> list[Any]:
        if not isinstance(values, list):
            return []
        result: list[Any] = []
        seen: set[str] = set()
        for value in values:
            marker = json.dumps(value, ensure_ascii=False, sort_keys=True)
            if marker not in seen:
                seen.add(marker)
                result.append(value)
        return result

    def canonical(value: Any, aliases: dict[str, Any], default: Any = None) -> Any:
        key = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
        return aliases.get(key, value if value is not None else default)

    def normalize_temp_id(value: Any, prefix: str, index: int) -> str:
        text = str(value or "").strip()
        match = re.fullmatch(r"([SD])0*(\d+)", text, flags=re.I)
        if match and match.group(1).upper() == prefix:
            return f"{prefix}{int(match.group(2)):02d}"
        return f"{prefix}{index:02d}"

    # Some providers return scope as an object containing paper_type and
    # summary.  The database contract only stores the controlled scope value.
    scope_value = normalized.get("scope")
    if isinstance(scope_value, dict):
        candidate = scope_value.get("scope") or scope_value.get("paper_type") or scope_value.get("type")
        normalized["scope"] = canonical(candidate, PAPER_MAP_SCOPE_ALIASES, "uncertain")
        if not normalized.get("scope_evidence_ids"):
            normalized["scope_evidence_ids"] = scope_value.get("scope_evidence_ids") or []
        note("/scope", "reduced provider scope object to the canonical scope enum")
    else:
        mapped_scope = canonical(scope_value, PAPER_MAP_SCOPE_ALIASES, "uncertain")
        if mapped_scope != scope_value:
            normalized["scope"] = mapped_scope
            note("/scope", f"mapped scope alias {scope_value!r} to {mapped_scope!r}")

    # The map-level source state is a deterministic baseline.  Per-field and
    # per-record reconciliation may make it more specific (for example
    # cited_literature or simulation), but a model may not override the
    # scope-to-state mapping.
    expected_source_state = PAPER_MAP_SOURCE_STATE_BY_SCOPE.get(normalized.get("scope"), "uncertain")
    if normalized.get("source_state") != expected_source_state:
        if normalized.get("source_state") is not None:
            note("/source_state", f"replaced provider source_state with scope-derived value {expected_source_state!r}")
        else:
            note("/source_state", f"derived source_state={expected_source_state!r} from scope")
    normalized["source_state"] = expected_source_state

    # Accept either the canonical domain object or a list of short domain
    # labels.  Unknown labels are ignored rather than becoming new domains.
    raw_domains = normalized.get("domains")
    domains = {name: False for name in TASK_TABLES if name != "literature_scope"}
    if isinstance(raw_domains, list):
        for item in raw_domains:
            name = canonical(item, PAPER_MAP_DOMAIN_ALIASES)
            if name in domains:
                domains[name] = True
        note("/domains", "converted provider domain list to the canonical boolean domain object")
    elif isinstance(raw_domains, dict):
        for key, value in raw_domains.items():
            name = canonical(key, PAPER_MAP_DOMAIN_ALIASES)
            if name in domains:
                domains[name] = bool(value)
        if raw_domains != domains:
            note("/domains", "mapped domain aliases and removed non-contract domain keys")
    normalized["domains"] = domains

    entity_groups = normalized.get("entities") if isinstance(normalized.get("entities"), dict) else {}
    raw_samples = entity_groups.get("samples") or entity_groups.get("materials") or []
    raw_devices = entity_groups.get("devices") or []
    if not isinstance(raw_samples, list):
        raw_samples = []
        note("/entities/samples", "replaced non-array sample collection with an empty collection")
    if not isinstance(raw_devices, list):
        raw_devices = []
        note("/entities/devices", "replaced non-array device collection with an empty collection")

    id_map: dict[str, str] = {}
    samples: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_samples, start=1):
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        old_id = str(item.get("temp_id") or item.get("sample_id") or "")
        new_id = normalize_temp_id(old_id, "S", index)
        if old_id:
            id_map[old_id] = new_id
        item["temp_id"] = new_id
        item.pop("sample_id", None)
        aliases = item.get("aliases")
        if isinstance(aliases, str):
            item["aliases"] = [aliases]
            note(f"/entities/samples/{index - 1}/aliases", "wrapped scalar alias as an array")
        elif not isinstance(aliases, list):
            item["aliases"] = []
        item["description"] = str(item.get("description") or item.get("name") or "unresolved sample entity")
        item["evidence_ids"] = item.get("evidence_ids") if isinstance(item.get("evidence_ids"), list) else []
        old_status = item.get("entity_status")
        item["entity_status"] = canonical(old_status, PAPER_MAP_ENTITY_STATUS_ALIASES, "uncertain")
        if item["entity_status"] != old_status:
            note(f"/entities/samples/{index - 1}/entity_status", f"mapped entity status {old_status!r} to {item['entity_status']!r}")
        item["object_type"] = canonical(item.get("object_type"), PAPER_MAP_SAMPLE_TYPE_ALIASES, "other")
        item["inclusion_status"] = canonical(item.get("inclusion_status"), PAPER_MAP_INCLUSION_ALIASES, "unresolved")
        item["source_state"] = canonical(item.get("source_state"), PAPER_MAP_SOURCE_STATE_ALIASES, expected_source_state)
        if item["source_state"] not in PAPER_MAP_SOURCE_STATES:
            item["source_state"] = "uncertain"
        item["source_state_evidence_ids"] = item.get("source_state_evidence_ids") if isinstance(item.get("source_state_evidence_ids"), list) and item.get("source_state_evidence_ids") else item["evidence_ids"]
        item["source_state_reason"] = str(item.get("source_state_reason") or "entity-level source classification")
        samples.append({key: item[key] for key in ("temp_id", "aliases", "description", "evidence_ids", "entity_status", "object_type", "inclusion_status", "source_state", "source_state_evidence_ids", "source_state_reason")})

    devices: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_devices, start=1):
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        old_id = str(item.get("temp_id") or item.get("device_id") or "")
        new_id = normalize_temp_id(old_id, "D", index)
        if old_id:
            id_map[old_id] = new_id
        item["temp_id"] = new_id
        item.pop("device_id", None)
        aliases = item.get("aliases")
        item["aliases"] = [aliases] if isinstance(aliases, str) else aliases if isinstance(aliases, list) else []
        item["description"] = str(item.get("description") or item.get("name") or "unresolved device entity")
        item["evidence_ids"] = item.get("evidence_ids") if isinstance(item.get("evidence_ids"), list) else []
        old_status = item.get("entity_status")
        item["entity_status"] = canonical(old_status, PAPER_MAP_ENTITY_STATUS_ALIASES, "uncertain")
        item["object_type"] = canonical(item.get("object_type"), PAPER_MAP_DEVICE_TYPE_ALIASES, "other")
        item["inclusion_status"] = canonical(item.get("inclusion_status"), PAPER_MAP_INCLUSION_ALIASES, "unresolved")
        item["source_state"] = canonical(item.get("source_state"), PAPER_MAP_SOURCE_STATE_ALIASES, expected_source_state)
        if item["source_state"] not in PAPER_MAP_SOURCE_STATES:
            item["source_state"] = "uncertain"
        item["source_state_evidence_ids"] = item.get("source_state_evidence_ids") if isinstance(item.get("source_state_evidence_ids"), list) and item.get("source_state_evidence_ids") else item["evidence_ids"]
        item["source_state_reason"] = str(item.get("source_state_reason") or "entity-level source classification")
        link = item.get("sample_link")
        if not isinstance(link, dict):
            link = {}
        link = dict(link)
        old_sample = link.get("sample_temp_id") or link.get("sample_id") or item.get("sample_id")
        if old_sample:
            link["sample_temp_id"] = id_map.get(str(old_sample), normalize_temp_id(old_sample, "S", 1))
            link.pop("sample_id", None)
        else:
            link["sample_temp_id"] = None
        link_status = canonical(link.get("status"), {"explicit": "linked", "confirmed": "linked", "strong": "linked", "medium": "uncertain", "weak": "uncertain"}, None)
        if link_status not in {"linked", "unlinked", "uncertain", "not_applicable"}:
            link_status = "linked" if link.get("sample_temp_id") else "uncertain"
        if link_status != link.get("status"):
            note(f"/entities/devices/{index - 1}/sample_link/status", "normalized provider sample-link status")
        link["status"] = link_status
        link["evidence_ids"] = link.get("evidence_ids") if isinstance(link.get("evidence_ids"), list) else item["evidence_ids"][:3]
        item.pop("sample_id", None)
        item["sample_link"] = {key: link[key] for key in ("status", "sample_temp_id", "evidence_ids")}
        devices.append({key: item[key] for key in ("temp_id", "aliases", "description", "evidence_ids", "entity_status", "object_type", "inclusion_status", "source_state", "source_state_evidence_ids", "source_state_reason", "sample_link")})

    normalized["entities"] = {"samples": samples, "devices": devices}
    for item in normalized["entities"]["samples"]:
        item["aliases"] = unique(item["aliases"])
        item["evidence_ids"] = unique(item["evidence_ids"])
    for item in normalized["entities"]["devices"]:
        item["aliases"] = unique(item["aliases"])
        item["evidence_ids"] = unique(item["evidence_ids"])
        item["sample_link"]["evidence_ids"] = unique(item["sample_link"]["evidence_ids"])
    eligible_entity_ids = {
        item["temp_id"] for group in (samples, devices) for item in group
        if item["inclusion_status"] in {"include", "unresolved"}
    }

    relations: list[dict[str, Any]] = []
    for index, raw in enumerate(normalized.get("relations") or []):
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        for side in ("subject_id", "object_id"):
            if item.get(side) in id_map:
                item[side] = id_map[item[side]]
        predicate = canonical(item.get("predicate"), PAPER_MAP_PREDICATE_ALIASES)
        if predicate != item.get("predicate"):
            note(f"/relations/{index}/predicate", f"mapped predicate alias to {predicate!r}")
        item["predicate"] = predicate
        confidence = item.get("confidence")
        if isinstance(confidence, str):
            item["confidence"] = PAPER_MAP_CONFIDENCE_ALIASES.get(confidence.lower(), 0.5)
            note(f"/relations/{index}/confidence", "converted textual confidence to a numeric value")
        item["evidence_ids"] = unique(item.get("evidence_ids"))
        relations.append(item)
    normalized["relations"] = relations

    tasks: list[dict[str, Any]] = []
    for index, raw in enumerate(normalized.get("tasks") or [], start=1):
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        task_id = str(item.get("task_id") or f"T{index:02d}")
        match = re.fullmatch(r"T0*(\d+)", task_id, flags=re.I)
        item["task_id"] = f"T{int(match.group(1)):02d}" if match else f"T{index:02d}"
        old_type = item.get("task_type") or item.get("type")
        task_type = canonical(old_type, PAPER_MAP_TASK_ALIASES)
        item["task_type"] = task_type
        if task_type in TASK_TABLES:
            item["target_tables"] = sorted(TASK_TABLES[task_type])
        else:
            item["target_tables"] = item.get("target_tables") if isinstance(item.get("target_tables"), list) else []
        requested_entity_ids = unique([id_map.get(str(value), str(value)) for value in (item.get("entity_ids") or [])])
        item["entity_ids"] = [value for value in requested_entity_ids if value in eligible_entity_ids]
        if len(item["entity_ids"]) != len(requested_entity_ids):
            note(f"/tasks/{index - 1}/entity_ids", "removed context-only or excluded entities from structured extraction tasks")
        item["evidence_ids"] = unique(item.get("evidence_ids"))
        item["rationale"] = str(item.get("rationale") or task_type or "provider-planned task")
        item["status"] = canonical(item.get("status"), PAPER_MAP_STATUS_ALIASES, "recommended")
        if item["entity_ids"] or task_type == "literature_scope":
            tasks.append({key: item[key] for key in ("task_id", "task_type", "entity_ids", "target_tables", "evidence_ids", "rationale", "status")})
        else:
            note(f"/tasks/{index - 1}", "dropped task after all entities were classified context-only or excluded")
    normalized["tasks"] = tasks

    unresolved: list[dict[str, Any]] = []
    for index, raw in enumerate(normalized.get("unresolved") or [], start=1):
        if isinstance(raw, str):
            raw = {"description": raw}
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        unresolved.append({
            "issue_id": (f"U{int(re.fullmatch(r'U0*(\d+)', str(item.get('issue_id')), flags=re.I).group(1)):02d}"
                         if re.fullmatch(r"U0*(\d+)", str(item.get("issue_id") or ""), flags=re.I)
                         else f"U{index:02d}"),
            "kind": canonical(item.get("kind"), {"entity": "entity_count", "link": "sample_device_link", "source": "source_quality"}, "other"),
            "description": str(item.get("description") or item.get("issue") or "unresolved planning issue"),
            "evidence_ids": unique(item.get("evidence_ids")),
            "affects": unique(item.get("affects")),
        })
    normalized["unresolved"] = unresolved
    normalized["scope_evidence_ids"] = unique(normalized.get("scope_evidence_ids"))
    normalized["schema_version"] = RUNTIME_VERSION
    # Drop provider-specific top-level fields (for example summary/title).
    normalized = {
        key: normalized.get(key)
        for key in ("schema_version", "paper_id", "scope", "source_state", "scope_evidence_ids", "domains", "entities", "relations", "tasks", "unresolved")
    }
    return normalized, repairs


def build_deterministic_paper_map(run_dir: Path, project_root: Path | None = None) -> dict[str, Any]:
    """Build a contract-valid routing map when a model cannot obey T00.

    This is deliberately conservative: it creates at most one grouped sample
    and one grouped device anchor, cites only existing evidence IDs, and uses
    the fixed task-to-table registry above.  It is a routing fallback, not a
    replacement for semantic field extraction.  Keeping this fallback local
    prevents one malformed Paper Map response from discarding all downstream
    task results.
    """
    blocks = load_evidence(run_dir)
    paper_id = str(blocks[0]["paper_id"])
    block_by_id = {str(block["evidence_id"]): block for block in blocks}
    nonempty = [block for block in blocks if str(block.get("text", "")).strip() or block.get("table_rows")]
    all_text = " ".join(str(block.get("text", "")) for block in nonempty).lower()

    def select(terms: tuple[str, ...], limit: int = 6) -> list[str]:
        selected: list[str] = []
        for block in nonempty:
            haystack = " ".join([
                str(block.get("text", "")),
                str(block.get("section", "")),
                str(block.get("source_locator", "")),
                " ".join(" | ".join(str(cell) for cell in row) for row in (block.get("table_rows") or [])),
            ]).lower()
            if any(term in haystack for term in terms):
                evidence_id = str(block["evidence_id"])
                if evidence_id not in selected:
                    selected.append(evidence_id)
            if len(selected) >= limit:
                break
        if not selected and nonempty:
            selected.append(str(nonempty[0]["evidence_id"]))
        return selected

    material_evidence = select(("hgcdte", "hg1", "cdte", "epitax", "material", "substrate", "growth"))
    device_evidence = select(("detector", "photodiode", "device", "focal-plane", "fpa", "junction", "diode", "array"))
    scope_evidence = select(("abstract", "introduction", "conclusion", "summary"), limit=4) or material_evidence
    has_device = any(term in all_text for term in ("detector", "photodiode", "focal-plane", "fpa", "junction", "diode", "array"))
    has_growth = any(term in all_text for term in ("growth", "epitax", "mbe", "lpe", "mocvd", "bridgman", "thm", "substrate"))
    has_characterization = any(term in all_text for term in ("hall", "ftir", "photoluminescence", "pl ", "xrd", "mobility", "carrier concentration", "spectral response"))
    has_fabrication = any(term in all_text for term in ("fabricat", "etch", "passivat", "metall", "implant", "mesa", "hybrid", "junction"))
    has_performance = any(term in all_text for term in ("dark current", "noise", "responsivity", "detectivity", "quantum efficiency", "netd", "spectral response", "performance"))

    review_markers = ("review", "overview", "survey", "modeling", "simulation", "simulated")
    experiment_markers = ("experiment", "fabricated", "measured", "grown", "we report", "was measured")
    has_review = any(marker in all_text for marker in review_markers)
    has_experiment = any(marker in all_text for marker in experiment_markers)
    scope = "mixed" if has_review and has_experiment else "review_or_background" if has_review else "original_experiment" if has_experiment else "uncertain"

    entities: dict[str, list[dict[str, Any]]] = {"samples": [], "devices": []}
    if material_evidence:
        entities["samples"].append({
            "temp_id": "S01", "aliases": ["HgCdTe"],
            "description": "HgCdTe material/sample evidence group",
            "evidence_ids": material_evidence, "entity_status": "grouped",
        })
    if has_device and device_evidence:
        entities["devices"].append({
            "temp_id": "D01", "aliases": ["detector"],
            "description": "HgCdTe detector/device evidence group",
            "evidence_ids": device_evidence, "entity_status": "grouped",
            "sample_link": {
                "status": "uncertain" if not entities["samples"] else "linked",
                "sample_temp_id": "S01" if entities["samples"] else None,
                "evidence_ids": device_evidence[:3],
            },
        })

    domains = {
        "material_growth": bool(has_growth or entities["samples"]),
        "material_characterization": bool(has_characterization),
        "device_fabrication": bool(has_fabrication or entities["devices"]),
        "device_performance": bool(has_performance or entities["devices"]),
    }
    tasks: list[dict[str, Any]] = []
    task_number = 1
    for task_type, enabled in domains.items():
        if not enabled:
            continue
        entity_ids = [item["temp_id"] for item in entities["samples"]] if task_type.startswith("material_") else [item["temp_id"] for item in entities["devices"]]
        evidence_ids = material_evidence if task_type.startswith("material_") else device_evidence
        if not entity_ids:
            entity_ids = []
        if not evidence_ids:
            evidence_ids = scope_evidence
        tasks.append({
            "task_id": f"T{task_number:02d}", "task_type": task_type,
            "entity_ids": entity_ids, "target_tables": sorted(TASK_TABLES[task_type]),
            "evidence_ids": evidence_ids, "rationale": "deterministic fallback routing; semantic values remain task-level candidates",
            "status": "recommended" if entity_ids else "optional",
        })
        task_number += 1

    relations: list[dict[str, Any]] = []
    if entities["samples"] and entities["devices"]:
        relations.append({
            "subject_id": "D01", "predicate": "derived_from", "object_id": "S01",
            "evidence_ids": device_evidence[:3], "confidence": 0.5,
        })
    return {
        "schema_version": RUNTIME_VERSION, "paper_id": paper_id,
        "scope": scope, "source_state": PAPER_MAP_SOURCE_STATE_BY_SCOPE.get(scope, "uncertain"), "scope_evidence_ids": scope_evidence,
        "domains": domains, "entities": entities, "relations": relations,
        "tasks": tasks, "unresolved": [],
    }


def validate_paper_map(data: dict[str, Any], run_dir: Path, project_root: Path | None = None) -> list[ValidationIssue]:
    root = (project_root or _project_root()).resolve()
    schema = _load_json(root / "contracts" / "runtime" / "paper_map.schema.json")
    Draft202012Validator.check_schema(schema)
    issues: list[ValidationIssue] = []
    validator = Draft202012Validator(schema)
    for error in sorted(validator.iter_errors(data), key=lambda item: list(item.absolute_path)):
        path = "/" + "/".join(str(part) for part in error.absolute_path)
        issues.append(ValidationIssue("error", "JSON_SCHEMA", path, error.message))
    if any(issue.severity == "error" for issue in issues):
        return issues

    blocks = load_evidence(run_dir)
    evidence_ids = {block["evidence_id"] for block in blocks}
    expected_paper_id = str(blocks[0]["paper_id"])
    if data["paper_id"] != expected_paper_id:
        issues.append(ValidationIssue("error", "PAPER_ID_MISMATCH", "/paper_id", f"Expected {expected_paper_id}"))

    samples = data["entities"]["samples"]
    devices = data["entities"]["devices"]
    sample_ids = [entity["temp_id"] for entity in samples]
    device_ids = [entity["temp_id"] for entity in devices]
    all_entities = set(sample_ids + device_ids)
    for label, ids in (("sample", sample_ids), ("device", device_ids)):
        if len(ids) != len(set(ids)):
            issues.append(ValidationIssue("error", "DUPLICATE_ENTITY_ID", f"/entities/{label}s", f"Duplicate {label} temp_id"))

    blocks_by_id = {block["evidence_id"]: block for block in blocks}
    # Paper Map IDs are temporary, but aliases still need to be disjoint. An
    # overlap is a review warning rather than a hard error because a paper may
    # deliberately reuse a generic label such as "device".
    alias_owners: dict[str, str] = {}
    for kind, entities_for_kind in (("samples", samples), ("devices", devices)):
        for index, entity in enumerate(entities_for_kind):
            if not _evidence_supports_entity(entity, blocks_by_id):
                issues.append(ValidationIssue(
                    "warning", "ENTITY_EVIDENCE_WEAK", f"/entities/{kind}/{index}",
                    "Aliases/description do not have clear lexical support in the cited evidence; review entity assignment",
                ))
            for alias in entity.get("aliases", []):
                normalized = " ".join(str(alias).lower().split())
                if not normalized:
                    continue
                previous = alias_owners.get(normalized)
                if previous and previous != entity["temp_id"]:
                    issues.append(ValidationIssue(
                        "warning", "ENTITY_ALIAS_OVERLAP", f"/entities/{kind}/{index}/aliases",
                        f"Alias {alias!r} is also assigned to {previous}; verify that temporary IDs are not misaligned",
                    ))
                else:
                    alias_owners[normalized] = entity["temp_id"]

    scope_text = " ".join(blocks_by_id[evidence_id].get("text", "") for evidence_id in data.get("scope_evidence_ids", []) if evidence_id in blocks_by_id).lower()
    if CITED_MARKER_RE.search(scope_text):
        issues.append(ValidationIssue(
            "warning", "POSSIBLE_CITED_SCOPE", "/scope_evidence_ids",
            "Scope evidence contains citation/literature wording; verify that the paper's own experiment was not confused with a cited result",
        ))

    referenced_evidence: list[tuple[str, list[str]]] = [("/scope_evidence_ids", data.get("scope_evidence_ids", []))]
    for kind in ("samples", "devices"):
        for index, entity in enumerate(data["entities"][kind]):
            referenced_evidence.append((f"/entities/{kind}/{index}/evidence_ids", entity["evidence_ids"]))
            referenced_evidence.append((f"/entities/{kind}/{index}/source_state_evidence_ids", entity["source_state_evidence_ids"]))
            if entity["inclusion_status"] == "include" and entity["source_state"] in {"review_background", "cited_literature", "simulation", "design_target"}:
                issues.append(ValidationIssue(
                    "warning", "NON_EXPERIMENTAL_ENTITY_INCLUDED", f"/entities/{kind}/{index}/inclusion_status",
                    "A non-original entity is eligible for candidate extraction but must remain publication-blocked; confirm that include is intentional",
                ))
            if kind == "devices":
                link = entity["sample_link"]
                referenced_evidence.append((f"/entities/devices/{index}/sample_link/evidence_ids", link["evidence_ids"]))
                linked_id = link["sample_temp_id"]
                if link["status"] == "linked" and linked_id not in set(sample_ids):
                    issues.append(ValidationIssue("error", "UNKNOWN_SAMPLE_LINK", f"/entities/devices/{index}/sample_link", "A linked device must reference an existing sample"))
                if entity["inclusion_status"] == "include" and link["status"] == "linked" and linked_id in set(sample_ids):
                    linked_sample = next(item for item in samples if item["temp_id"] == linked_id)
                    if linked_sample["inclusion_status"] == "exclude":
                        issues.append(ValidationIssue("error", "LINKED_SAMPLE_EXCLUDED", f"/entities/devices/{index}/sample_link", "An included device cannot link to an excluded sample"))
                if link["status"] != "linked" and linked_id is not None:
                    issues.append(ValidationIssue("error", "INVALID_SAMPLE_LINK_STATE", f"/entities/devices/{index}/sample_link", "Only status=linked may carry sample_temp_id"))

    task_ids: set[str] = set()
    for index, task in enumerate(data["tasks"]):
        base = f"/tasks/{index}"
        if task["task_id"] in task_ids:
            issues.append(ValidationIssue("error", "DUPLICATE_TASK_ID", base + "/task_id", "Task ID must be unique"))
        task_ids.add(task["task_id"])
        unknown_entities = sorted(set(task["entity_ids"]) - all_entities)
        if unknown_entities:
            issues.append(ValidationIssue("error", "UNKNOWN_TASK_ENTITY", base + "/entity_ids", f"Unknown entities: {unknown_entities}"))
        invalid_tables = sorted(set(task["target_tables"]) - TASK_TABLES[task["task_type"]])
        if invalid_tables:
            issues.append(ValidationIssue("error", "TABLE_TASK_MISMATCH", base + "/target_tables", f"Tables do not belong to {task['task_type']}: {invalid_tables}"))
        referenced_evidence.append((base + "/evidence_ids", task["evidence_ids"]))

    for index, relation in enumerate(data["relations"]):
        for side in ("subject_id", "object_id"):
            if relation[side] not in all_entities:
                issues.append(ValidationIssue("error", "UNKNOWN_RELATION_ENTITY", f"/relations/{index}/{side}", f"Unknown entity: {relation[side]}"))
        referenced_evidence.append((f"/relations/{index}/evidence_ids", relation["evidence_ids"]))
    for index, unresolved in enumerate(data["unresolved"]):
        referenced_evidence.append((f"/unresolved/{index}/evidence_ids", unresolved["evidence_ids"]))
    for path, ids in referenced_evidence:
        missing = sorted(set(ids) - evidence_ids)
        if missing:
            issues.append(ValidationIssue("error", "UNKNOWN_EVIDENCE_ID", path, f"Evidence IDs do not exist: {missing}"))

    task_types = {task["task_type"] for task in data["tasks"] if task["status"] != "blocked_by_ambiguity"}
    for domain, enabled in data["domains"].items():
        if enabled and domain not in task_types:
            issues.append(ValidationIssue("warning", "DOMAIN_WITHOUT_TASK", f"/domains/{domain}", "Enabled domain has no runnable task"))
    return issues


def _render_review(data: dict[str, Any], blocks: list[dict[str, Any]], issues: list[ValidationIssue]) -> str:
    by_id = {block["evidence_id"]: block for block in blocks}
    def evidence_list(ids: list[str]) -> str:
        rows = []
        for evidence_id in ids:
            block = by_id.get(evidence_id, {})
            excerpt = str(block.get("text", ""))[:420]
            rows.append(f"<li><code>{html.escape(evidence_id)}</code> — {html.escape(str(block.get('section') or ''))} / {html.escape(str(block.get('source_locator') or ''))}<blockquote>{html.escape(excerpt)}</blockquote></li>")
        return "<ul>" + "".join(rows) + "</ul>"

    sample_html = "".join(
        f"<section><h3>{html.escape(item['temp_id'])}: {html.escape(item['description'])}</h3><p>Aliases: {html.escape(', '.join(item['aliases']) or '(none)')} · entity={html.escape(item['entity_status'])} · type={html.escape(item['object_type'])} · inclusion={html.escape(item['inclusion_status'])} · source={html.escape(item['source_state'])}</p><p>{html.escape(item['source_state_reason'])}</p>{evidence_list(item['source_state_evidence_ids'])}</section>"
        for item in data["entities"]["samples"]
    ) or "<p>No sample entities proposed.</p>"
    device_html = "".join(
        f"<section><h3>{html.escape(item['temp_id'])}: {html.escape(item['description'])}</h3><p>Aliases: {html.escape(', '.join(item['aliases']) or '(none)')} · type={html.escape(item['object_type'])} · inclusion={html.escape(item['inclusion_status'])} · source={html.escape(item['source_state'])} · sample={html.escape(str(item['sample_link']['sample_temp_id']))} ({html.escape(item['sample_link']['status'])})</p><p>{html.escape(item['source_state_reason'])}</p>{evidence_list(item['source_state_evidence_ids'])}</section>"
        for item in data["entities"]["devices"]
    ) or "<p>No device entities proposed.</p>"
    task_html = "".join(
        f"<section><h3>{html.escape(task['task_id'])}: {html.escape(task['task_type'])}</h3><p>Entities: {html.escape(', '.join(task['entity_ids']) or '(paper)')}</p><p>Tables: {html.escape(', '.join(task['target_tables']))}</p><p>{html.escape(task['rationale'])}</p>{evidence_list(task['evidence_ids'])}</section>"
        for task in data["tasks"]
    )
    issue_html = "".join(f"<li class='{issue.severity}'>{html.escape(issue.severity.upper())} {html.escape(issue.code)} {html.escape(issue.path)} — {html.escape(issue.message)}</li>" for issue in issues) or "<li>No validation issues.</li>"
    return f"""<!doctype html><html><head><meta charset='utf-8'><title>Paper Map {html.escape(data['paper_id'])}</title>
<style>body{{font:15px/1.5 system-ui;max-width:1200px;margin:2rem auto;padding:0 1rem}}section{{border:1px solid #ddd;border-radius:8px;padding:.7rem 1rem;margin:.8rem 0}}code{{color:#134e8e}}blockquote{{background:#f6f8fa;padding:.5rem;margin:.35rem 0}}.error{{color:#b42318}}.warning{{color:#9a6700}}</style></head><body>
<h1>Paper Map Review</h1><p><b>Paper:</b> {html.escape(data['paper_id'])} · <b>Scope:</b> {html.escape(data['scope'])}</p>
<h2>Validation</h2><ul>{issue_html}</ul><h2>Samples</h2>{sample_html}<h2>Devices</h2>{device_html}<h2>Mining tasks</h2>{task_html}</body></html>"""


def validate_and_publish_paper_map(response_path: Path, run_dir: Path, project_root: Path | None = None) -> tuple[Path, Path, Path]:
    run_dir = run_dir.resolve()
    data = _load_json(response_path.resolve())
    if not isinstance(data, dict):
        raise ValueError("Paper Map response must be a JSON object")
    # Direct CLI callers may pass the raw provider response.  Normalize here
    # as well as in the workflow so the persisted Paper Map always contains
    # the deterministic source_state field.
    data, _ = normalize_paper_map_result(data)
    issues = validate_paper_map(data, run_dir, project_root)
    report = {
        "schema_version": RUNTIME_VERSION,
        "paper_id": str(data.get("paper_id", "")),
        "artifact": "paper_map.json",
        "valid": not any(issue.severity == "error" for issue in issues),
        "publication_ready": None,
        "issues": [issue.to_dict() for issue in issues],
    }
    report_path = run_dir / "paper_map_validation.json"
    _write_json(report_path, report)
    if not report["valid"]:
        summary = "; ".join(f"{item['path']}: {item['message']}" for item in report["issues"][:20])
        raise ValueError(f"Paper Map validation failed: {summary}; full report: {report_path}")
    paper_map_path = run_dir / "paper_map.json"
    _write_json(paper_map_path, data)
    review_path = run_dir / "paper_map_review.html"
    review_path.write_text(_render_review(data, load_evidence(run_dir), issues), encoding="utf-8")
    return paper_map_path, report_path, review_path
