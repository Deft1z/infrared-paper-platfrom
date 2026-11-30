from __future__ import annotations

import html
import json
import re
from functools import lru_cache
from dataclasses import dataclass
from pathlib import Path

from infrared_extraction.paths import resource_root
from .numeric_observation import apply_numeric_observation
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from .claims import persist_claim_layer
from .p0_guardrails import (
    classify_source_state as _classify_source_state,
    expected_dimension as _p0_expected_dimension,
    numeric_field_violation as _p0_numeric_field_violation,
    publication_blocked as _publication_blocked,
    scalar_from_raw as _p0_scalar_from_raw,
    total_thickness_violation as _p0_total_thickness_violation,
    unit_key as _p0_unit_key,
)

from infrared_extraction.planning.paper_map import TASK_TABLES, load_evidence
from .prompt_assembler import assemble_professional_prompt


RUNTIME_VERSION = "1.0"
SYSTEM_FIELDS = {"Record_ID", "LIT_ID", "Sample_ID", "Device_ID"}
METHOD_CHILDREN = {
    "material.MBE_Growth": {"MBE"},
    "material.LPE_Growth": {"LPE"},
    "material.MOCVD_Growth": {"MOCVD"},
    "material.Bulk_Growth": {"Bridgman", "THM", "SSR"},
}
NEIGHBOR_CONTEXT_MAX_BLOCKS = 8
NEIGHBOR_CONTEXT_MAX_NEIGHBORS = 4
NEIGHBOR_CONTEXT_MAX_CHARS = 10_000
DIRECT_CONTEXT_MAX_BLOCKS = 24
DIRECT_CONTEXT_MAX_CHARS = 32_000
TASK_RECALL_TERMS = {
    "material_growth": ("grown", "growth", "epitax", "mbe", "lpe", "mocvd", "movpe", "anneal", "doping", "substrate", "buffer", "temperature", "pressure"),
    "material_characterization": ("hall", "mobility", "resistiv", "lifetime", "ftir", "photolumines", "roughness", "xrd", "sims", "composition", "carrier", "concentration"),
    "device_fabrication": ("fabricat", "mesa", "etch", "implant", "passivat", "metall", "hybrid", "readout", "roic", "anneal", "doping", "junction", "contact", "bond"),
    "device_performance": ("detectiv", "netd", "dark current", "spectral", "responsiv", "noise", "bias", "quantum efficiency", "cutoff", "r0a", "operability"),
}
NUMERIC_TOKEN_RE = re.compile(r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:\s*[×x]\s*10\s*(?:\^|\*\*)?\s*[+-]?\d+)?")
CITED_MARKER_RE = re.compile(r"\b(previously reported|reported by|as reported|according to|literature|cited in|refs?\.?\s*\[?\d+)\b", re.I)
EVIDENCE_TYPE_ALIASES = {
    "paragraph": "text", "prose": "text", "direct_text": "text",
    "structured_table": "table", "table_value": "table",
    "caption": "figure_caption", "figure_caption_value": "figure_caption",
    "image_text": "figure_text", "axis_or_legend": "figure_text",
    "pixel": "figure_estimate", "curve": "figure_estimate", "estimated": "figure_estimate",
    "calculation": "derived", "computed": "derived", "inferred": "derived",
}
EVIDENCE_TYPES = {"text", "table", "figure_caption", "figure_text", "figure_estimate", "derived", "mixed", "unknown"}
MISSING_RAW_RE = re.compile(
    r"^(?:n/?a|na|not\s+(?:specified|reported|mentioned|available|provided|given)|"
    r"unknown|unk|未提及|未报告|未说明|未知)$",
    re.IGNORECASE,
)
SCALAR_NUMBER_RE = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")
TIME_UNIT_ALIASES = {
    "min": "min", "mins": "min", "minute": "min", "minutes": "min",
    "h": "h", "hr": "h", "hrs": "h", "hour": "h", "hours": "h",
    "s": "s", "sec": "s", "secs": "s", "second": "s", "seconds": "s",
}
VALUE_ALIASES = {
    "molecular beam epitaxy": "mbe", "liquid phase epitaxy": "lpe",
    "liquid-phase epitaxy": "lpe", "metal organic chemical vapor deposition": "mocvd",
    "metal-organic chemical-vapor-deposition": "mocvd",
}
BUSINESS_KEYS = {
    "material.Sample_Master": ("Sample_ID",),
    "device.Device_Master": ("Device_ID",),
    "material.Anneal": ("Sample_ID", "Step"),
    "device.Anneal_Device": ("Device_ID", "Step"),
    "device.Etching_Process": ("Device_ID", "Step_No"),
    "device.Passivation": ("Device_ID", "Layer_No"),
    "device.Metallization": ("Device_ID", "Layer_No"),
    "device.Anti_Reflection": ("Device_ID", "Layer_No"),
}


@dataclass(frozen=True)
class TaskIssue:
    severity: str
    code: str
    path: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"severity": self.severity, "code": self.code, "path": self.path, "message": self.message}


def _project_root() -> Path:
    return resource_root()


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _contract_path(root: Path, qualified_table: str) -> Path:
    domain, table = qualified_table.split(".", 1)
    return root / "contracts" / "schema" / domain / f"{table}.schema.json"


@lru_cache(maxsize=1)
def _numeric_range_rules() -> list[tuple[str, str | None, float | None, float | None]]:
    """Read the small deterministic range-rule file without adding a YAML runtime dependency."""
    path = _project_root() / "contracts" / "rules" / "numeric_ranges.yaml"
    rules: list[tuple[str, str | None, float | None, float | None]] = []
    current: dict[str, Any] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("- "):
            if current:
                rules.append((str(current.get("field_pattern") or "*"), current.get("field"), current.get("minimum"), current.get("maximum")))
            current = {}
            stripped = stripped[2:]
        if ":" not in stripped or stripped.startswith("notes:") or stripped.startswith("rules:"):
            continue
        name, value = stripped.split(":", 1)
        name = name.strip()
        value = value.strip()
        if name in {"field_pattern", "field"}:
            current[name] = value.strip('"\'')
        elif name in {"minimum", "maximum"}:
            try:
                current[name] = float(value)
            except ValueError:
                current[name] = None
    if current:
        rules.append((str(current.get("field_pattern") or "*"), current.get("field"), current.get("minimum"), current.get("maximum")))
    return rules


def _range_violations(field_name: str, value: Any) -> list[str]:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return []
    violations: list[str] = []
    for pattern, exact_field, minimum, maximum in _numeric_range_rules():
        matches = (exact_field == field_name) if exact_field else field_name.endswith(pattern.removeprefix("*"))
        if not matches:
            continue
        if minimum is not None and value < minimum:
            violations.append(f"{value} < minimum {minimum}")
        if maximum is not None and value > maximum:
            violations.append(f"{value} > maximum {maximum}")
    return violations


def _numeric_values(text: str) -> list[float]:
    values = []
    for match in NUMERIC_TOKEN_RE.finditer(text.replace("×", "x")):
        value = match.group(0).replace("x", " ")
        number = re.search(r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)", value)
        if not number:
            continue
        current = float(number.group(0))
        exponent = re.search(r"10\s*(?:\^|\*\*)?\s*([+-]?\d+)", value)
        if exponent:
            current *= 10 ** int(exponent.group(1))
        values.append(current)
    return values


def _evidence_text(block: dict[str, Any]) -> str:
    rows = block.get("table_rows") or []
    row_text = "\n".join(" | ".join(str(cell) for cell in row) for row in rows)
    return f"{block.get('text', '')}\n{row_text}"


def _field_supported_by_evidence(raw_value: Any, raw_unit: Any, field_name: str, blocks: list[dict[str, Any]]) -> bool:
    if raw_value is None or not str(raw_value).strip():
        return False
    raw = str(raw_value).strip().lower()
    raw = VALUE_ALIASES.get(raw, raw)
    raw_numbers = _numeric_values(raw)
    for block in blocks:
        text = _evidence_text(block).lower()
        compact_text = re.sub(r"\s+", "", text)
        compact_raw = re.sub(r"\s+", "", raw)
        if compact_raw in compact_text:
            return True
        alias = VALUE_ALIASES.get(raw)
        if alias and alias in compact_text:
            return True
        if raw_numbers:
            evidence_numbers = _numeric_values(text)
            if any(abs(value - candidate) <= max(1e-9, abs(candidate) * 1e-6) for value in evidence_numbers for candidate in raw_numbers):
                # When a unit is supplied, prefer a nearby unit match. A
                # numeric overlap by itself is retained only as a warning
                # path for tables whose unit is present in a column header.
                unit = str(raw_unit or "")
                if unit:
                    normalized_unit = unit.lower().replace("μ", "µ").replace("°", "")
                    if normalized_unit in text.replace("°", "").replace("μ", "µ"):
                        return True
                else:
                    return True
        # Long narrative Notes may be paraphrased, so require meaningful word
        # overlap rather than exact equality for that field only.
        if field_name == "Notes":
            words = [word for word in re.findall(r"[a-z]{4,}", raw) if word not in {"reported", "value", "device", "sample"}]
            if words and sum(word in text for word in words) >= max(1, len(words) // 2):
                return True
    return False


def _is_missing_raw(value: Any) -> bool:
    if value is None or not str(value).strip():
        return True
    return bool(MISSING_RAW_RE.fullmatch(str(value).strip()))


def _unit_key(value: Any) -> str:
    return _p0_unit_key(value)


def _expected_units(field_name: str) -> tuple[str, set[str]] | None:
    spec = _p0_expected_dimension(field_name)
    return (spec.name, set(spec.accepted_units)) if spec else None


def _scalar_from_raw(value: Any) -> float | None:
    return _p0_scalar_from_raw(value)


def _unit_normalization_guardrail(table: str, field_name: str, value: dict[str, Any]) -> str | None:
    raw_unit = _unit_key(value.get("raw_unit"))
    normalized_unit = _unit_key(value.get("normalized_unit"))
    if not raw_unit or not normalized_unit:
        return None
    raw_number = _scalar_from_raw(value.get("raw_value"))
    normalized = value.get("normalized_value")
    if raw_number is None or not isinstance(normalized, (int, float)) or isinstance(normalized, bool):
        return None
    conversion = {
        ("min", "h"): lambda x: x / 60,
        ("s", "h"): lambda x: x / 3600,
        ("h", "min"): lambda x: x * 60,
        ("s", "min"): lambda x: x / 60,
    }.get((raw_unit, normalized_unit))
    if conversion is None:
        return None
    expected = conversion(raw_number)
    if abs(float(normalized) - expected) > max(1e-9, abs(expected) * 0.02):
        return f"{table}.{field_name} normalized {normalized} {normalized_unit} does not match raw {raw_number} {raw_unit}; expected approximately {expected} {normalized_unit}"
    return None


def _semantic_field_guardrail(
    table: str,
    field_name: str,
    value: dict[str, Any],
    property_schema: dict[str, Any] | None = None,
    context_text: str = "",
) -> str | None:
    raw = str(value.get("raw_value") or "").strip().lower()
    raw_unit = _unit_key(value.get("raw_unit"))
    if table == "material.MBE_Growth" and field_name.startswith("Growth_Rate"):
        if "mobility" in raw or "hall" in raw or "cm2/vs" in raw_unit or "cm^2/vs" in raw_unit:
            return "Hall mobility/carrier transport evidence cannot populate an MBE growth-rate field"
    if table == "material.MBE_Growth" and field_name.endswith("Growth_Time_min"):
        if "thick" in raw or raw_unit in {"um", "nm", "mm"}:
            return "A layer-thickness expression cannot populate a growth-time field"
    if table == "material.Optical_Properties" and field_name in {"PL_Peak_um", "FTIR_Peak_um", "Lambda_Cutoff_um", "FTIR_Range_um"}:
        if re.search(r"(?:^|\b)x\s*=|composition", raw):
            return "Composition x evidence cannot populate an optical wavelength field"
    thickness_reason = _p0_total_thickness_violation(field_name, raw, context_text)
    if thickness_reason:
        return thickness_reason
    numeric_reason = _p0_numeric_field_violation(table, field_name, value, property_schema, context_text)
    if numeric_reason:
        return numeric_reason
    expected = _expected_units(field_name)
    if expected and raw_unit and raw_unit not in expected[1]:
        return f"Raw unit {value.get('raw_unit')!r} is incompatible with the target dimension {expected[0]}"
    return _unit_normalization_guardrail(table, field_name, value)


def _canonical_evidence_type(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    if text in EVIDENCE_TYPES:
        return text
    return EVIDENCE_TYPE_ALIASES.get(text)


def _vision_value_matches(raw: str, block: dict[str, Any]) -> bool:
    analysis = block.get("metadata", {}).get("vision_analysis") or {}
    for item in analysis.get("explicit_values", []):
        if item.get("source") not in {"image_text", "caption"}:
            continue
        visible = str(item.get("value") or "").strip()
        if visible and (visible.lower() in raw.lower() or raw.lower() in visible.lower()):
            return True
    return False


def annotate_candidate_provenance(data: dict[str, Any], request: dict[str, Any]) -> list[dict[str, str]]:
    """Attach source/review metadata without changing the scientific value.

    Chart readings and derived values stay in the candidate result.  The
    metadata makes them visible to reviewers and prevents them from being
    mistaken for publication-ready direct text/table assertions.
    """
    evidence_by_id = {block["evidence_id"]: block for block in request.get("evidence_blocks", [])}
    repairs: list[dict[str, str]] = []
    for record_index, record in enumerate(data.get("records") or []):
        if not isinstance(record, dict):
            continue
        fields = record.get("fields") or {}
        record["fields"] = fields
        for field_name, field_value in fields.items():
            if not isinstance(field_value, dict):
                continue
            cited_blocks = [
                evidence_by_id[evidence_id]
                for evidence_id in field_value.get("evidence_ids") or []
                if evidence_id in evidence_by_id
            ]
            raw = str(field_value.get("raw_value") or "").strip()
            explicit_type = _canonical_evidence_type(field_value.get("evidence_type"))
            if explicit_type is not None:
                evidence_type = explicit_type
            else:
                source_types = {str(block.get("source_type") or "").lower() for block in cited_blocks}
                if "figure" in source_types:
                    text_match = any(raw and re.search(re.escape(raw), str(block.get("text") or ""), re.I) for block in cited_blocks)
                    vision_match = any(raw and _vision_value_matches(raw, block) for block in cited_blocks)
                    if text_match:
                        evidence_type = "figure_caption"
                    elif vision_match:
                        evidence_type = "figure_text"
                    elif len(source_types) > 1:
                        evidence_type = "mixed"
                    else:
                        evidence_type = "figure_estimate"
                elif "table" in source_types:
                    evidence_type = "table" if len(source_types) == 1 else "mixed"
                elif source_types:
                    evidence_type = "text" if source_types <= {"paragraph", "text"} else "mixed"
                else:
                    evidence_type = "unknown"
            if field_value.get("evidence_type") != evidence_type:
                field_value["evidence_type"] = evidence_type
                repairs.append({
                    "path": f"/records/{record_index}/fields/{field_name}/evidence_type",
                    "action": f"classified candidate source as {evidence_type}",
                })

            needs_review = (
                field_value.get("status") in {"uncertain", "conflict"}
                or evidence_type in {"figure_estimate", "derived", "mixed", "unknown"}
                or not cited_blocks
                or (raw and not _field_supported_by_evidence(
                    raw, field_value.get("raw_unit"), field_name, cited_blocks
                ))
                or any(CITED_MARKER_RE.search(_evidence_text(block)) for block in cited_blocks)
            )
            review_status = "needs_review" if needs_review else "unreviewed"
            if field_value.get("review_status") != review_status:
                field_value["review_status"] = review_status
                repairs.append({
                    "path": f"/records/{record_index}/fields/{field_name}/review_status",
                    "action": f"set candidate review status to {review_status}",
                })
    return repairs


def _source_policy_issues(data: dict[str, Any], request: dict[str, Any]) -> list[TaskIssue]:
    """Record per-claim provenance without rejecting candidate extraction.

    Candidate-stage validation keeps source-classified facts for review. The
    separate publication gate decides whether experimental provenance is safe.
    """
    scope = (request.get("task_context") or {}).get("paper_scope")
    evidence_by_id = {block["evidence_id"]: block for block in request.get("evidence_blocks", [])}
    entity_by_id = {str(entity.get("temp_id")): entity for entity in request.get("entities", [])}
    issues: list[TaskIssue] = []
    for record_index, record in enumerate(data.get("records") or []):
        for field_name, field_value in (record.get("fields") or {}).items():
            if not isinstance(field_value, dict) or field_value.get("status") == "not_reported":
                continue
            evidence = [
                evidence_by_id[evidence_id]
                for evidence_id in field_value.get("evidence_ids") or []
                if evidence_id in evidence_by_id
            ]
            entity = entity_by_id.get(str(record.get("owner_entity_id")), {})
            entity_state = entity.get("source_state")
            claim_state = field_value.get("source_state")
            effective = dict(field_value)
            if entity_state and claim_state and entity_state != claim_state:
                effective["source_state"] = "uncertain"
                effective["source_state_reason"] = f"entity source_state={entity_state} conflicts with claim source_state={claim_state}"
            else:
                effective.setdefault("source_state", entity_state)
                effective.setdefault("source_state_reason", entity.get("source_state_reason"))
            state, reason = _classify_source_state(scope, evidence, effective)
            field_value["source_state"] = state
            field_value["source_state_reason"] = reason
            if _publication_blocked(state):
                field_value["review_status"] = "needs_review"
                issues.append(TaskIssue(
                    "warning",
                    "SOURCE_STATE_NOT_PUBLISHABLE",
                    f"/records/{record_index}/fields/{field_name}",
                    f"Candidate source_state={state}; {reason}. Final publication remains blocked until reviewed.",
                ))
    return issues


def _task_directory(run_dir: Path, task: dict[str, Any]) -> Path:
    return run_dir / "tasks" / f"{task['task_id']}_{task['task_type']}"


def _neighbor_context(
    evidence: list[dict[str, Any]], seed_ids: set[str], task_type: str,
    *, max_blocks: int = NEIGHBOR_CONTEXT_MAX_BLOCKS,
    max_chars: int = NEIGHBOR_CONTEXT_MAX_CHARS,
    additional_terms: tuple[str, ...] = (),
    attribution_ids: frozenset[str] = frozenset(),
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Add a small same-section context window without re-sending the paper.

    The extraction plan may identify an entity in one paragraph while conditions or a table
    follow immediately after it.  This deliberately adds at most four nearby
    blocks and six thousand characters, rather than broadening the task to every
    keyword match in the document.
    """
    order = {block["evidence_id"]: index for index, block in enumerate(evidence)}
    terms = tuple(dict.fromkeys((*TASK_RECALL_TERMS.get(task_type, ()), *additional_terms)))

    # The extraction plan may cite a whole chapter for a task. Keep a deterministic,
    # relevance-ranked direct window instead of sending the whole paper. Tables
    # and figures win over generic prose; task/field terms break ties. Omitted
    # IDs remain recorded in the selection manifest for review and can be
    # recovered by a later targeted recall task.
    direct_candidates: list[tuple[bool, int, int, dict[str, Any]]] = []
    for index, block in enumerate(evidence):
        evidence_id = block["evidence_id"]
        if evidence_id not in seed_ids:
            continue
        text = _evidence_text(block).lower()
        lexical_score = sum(bool(term) and term in text for term in terms)
        source_score = 3 if block.get("source_type") == "table" else 2 if block.get("source_type") == "figure" else 0
        direct_candidates.append((evidence_id not in attribution_ids, -(source_score + lexical_score), index, block))
    direct_candidates.sort(key=lambda item: item[:3])
    direct: list[dict[str, Any]] = []
    direct_chars = 0
    omitted_direct: list[str] = []
    for _, _score, _index, block in direct_candidates:
        size = len(_evidence_text(block))
        if len(direct) >= DIRECT_CONTEXT_MAX_BLOCKS or (direct and direct_chars + size > DIRECT_CONTEXT_MAX_CHARS):
            omitted_direct.append(block["evidence_id"])
            continue
        direct.append(block)
        direct_chars += size
    selected_seed_ids = {block["evidence_id"] for block in direct}
    candidates: list[tuple[int, int, dict[str, Any]]] = []
    for evidence_id in selected_seed_ids:
        index = order.get(evidence_id)
        if index is None:
            continue
        anchor = evidence[index]
        for distance in (1, 2, 3, 4):
            for neighbor_index in (index - distance, index + distance):
                if not 0 <= neighbor_index < len(evidence):
                    continue
                neighbor = evidence[neighbor_index]
                if neighbor["evidence_id"] in seed_ids:
                    continue
                same_section = bool(anchor.get("section")) and anchor.get("section") == neighbor.get("section")
                same_page = anchor.get("parser_page_index") == neighbor.get("parser_page_index")
                if same_section or same_page:
                    candidates.append((distance, neighbor_index, neighbor))

    additions: list[tuple[str, dict[str, Any]]] = []
    added_ids: set[str] = set()
    added_chars = 0
    for _distance, _index, block in sorted(candidates, key=lambda item: (item[0], item[1])):
        evidence_id = block["evidence_id"]
        if evidence_id in added_ids:
            continue
        char_count = len(str(block.get("text") or "")) + len(json.dumps(block.get("table_rows") or [], ensure_ascii=False))
        if len(additions) >= min(max_blocks, NEIGHBOR_CONTEXT_MAX_NEIGHBORS) or added_chars + char_count > max_chars:
            continue
        additions.append(("adjacent_context", block))
        added_ids.add(evidence_id)
        added_chars += char_count

    # A bounded lexical recall catches a semantically relevant later paragraph
    # (e.g., hybridization/ROIC) when the extraction plan only cited the device's
    # structure paragraph. It is deliberately capped by the same context budget.
    lexical: list[tuple[int, int, dict[str, Any]]] = []
    for index, block in enumerate(evidence):
        if block["evidence_id"] in seed_ids or block["evidence_id"] in added_ids:
            continue
        text = str(block.get("text") or "").lower()
        score = sum(bool(term) and term in text for term in terms)
        if score:
            lexical.append((-score, index, block))
    for _score, _index, block in sorted(lexical):
        if len(additions) >= max_blocks:
            break
        evidence_id = block["evidence_id"]
        char_count = len(str(block.get("text") or "")) + len(json.dumps(block.get("table_rows") or [], ensure_ascii=False))
        if added_chars + char_count > max_chars:
            continue
        additions.append(("lexical_recall", block))
        added_ids.add(evidence_id)
        added_chars += char_count

    selected_ids = selected_seed_ids | added_ids
    roles = {block["evidence_id"]: role for role, block in additions}
    selected: list[dict[str, Any]] = []
    for block in evidence:
        if block["evidence_id"] not in selected_ids:
            continue
        item = dict(block)
        item["task_evidence_role"] = roles.get(block["evidence_id"], "direct")
        selected.append(item)
    return selected, {
        "direct_block_count": len(selected_seed_ids),
        "omitted_direct_block_count": len(omitted_direct),
        "omitted_direct_evidence_ids": omitted_direct,
        "direct_char_count": direct_chars,
        "adjacent_block_count": sum(role == "adjacent_context" for role, _ in additions),
        "lexical_recall_block_count": sum(role == "lexical_recall" for role, _ in additions),
        "context_evidence_ids": [block["evidence_id"] for _, block in additions],
        "adjacent_char_count": added_chars,
        "policy": "attribution_anchors_first; ranked_direct_max=24; direct_target_chars=32000; same_section_or_page_neighbors; neighbor_max=4; field_and_task_terms; total_added_max=8; added_chars_max=10000",
    }


def _modal_manifest(run_dir: Path, selected: list[dict[str, Any]]) -> dict[str, Any]:
    paper_dir = Path(_load(run_dir / "run_manifest.json")["paper_dir"])
    items: list[dict[str, Any]] = []
    for block in selected:
        if block.get("source_type") == "table":
            items.append({
                "kind": "structured_table", "evidence_id": block["evidence_id"],
                "source_locator": block.get("source_locator"),
                "status": "ready", "table_rows": block.get("table_rows") or [],
            })
        elif block.get("source_type") == "figure" and block.get("image_path"):
            image_path = (paper_dir / block["image_path"]).resolve()
            vision_status = block.get("metadata", {}).get("vision_status")
            items.append({
                "kind": "figure_image", "evidence_id": block["evidence_id"],
                "source_locator": block.get("source_locator"),
                "image_path": str(image_path),
                "status": "vision_complete" if vision_status in {"analyzed", "digitized"} else "vision_partial" if vision_status == "partial" else "requires_vision",
            })
    return {
        "schema_version": RUNTIME_VERSION,
        "policy": "Table cells are directly usable; figure pixels require an image-capable analysis before pixel-only values may be asserted.",
        "items": items,
    }


def build_task(
    run_dir: Path,
    task_id: str,
    project_root: Path | None = None,
    *,
    include_skill_core: bool = False,
) -> tuple[Path, Path]:
    run_dir = run_dir.resolve()
    root = (project_root or _project_root()).resolve()
    map_path = run_dir / "execution_map.json" if (run_dir / "execution_map.json").is_file() else run_dir / "paper_map.json"
    paper_map = _load(map_path)
    matches = [task for task in paper_map["tasks"] if task["task_id"] == task_id]
    if len(matches) != 1:
        raise ValueError(f"Expected exactly one task {task_id}, found {len(matches)}")
    task = matches[0]
    if task["task_type"] not in {"material_growth", "material_characterization", "device_fabrication", "device_performance"}:
        raise ValueError(f"Task {task_id} is not a professional extraction task")
    if task["status"] == "blocked_by_ambiguity":
        raise ValueError(f"任务 {task_id} 的篇内抽取规划存在待核歧义")

    all_entities = paper_map["entities"]["samples"] + paper_map["entities"]["devices"]
    entities = [entity for entity in all_entities if entity["temp_id"] in task["entity_ids"]]
    evidence = load_evidence(run_dir)
    evidence_by_id = {block["evidence_id"]: block for block in evidence}
    entity_ids = set(task["entity_ids"])
    related = [
        relation for relation in paper_map["relations"]
        if relation["subject_id"] in entity_ids or relation["object_id"] in entity_ids
    ]
    # Older batched plans encode the parent task only in the execution ID.
    planning_task_id = task.get("planning_task_id") or re.sub(r"-B\d+$", "", task_id)
    affected = entity_ids | {task_id, planning_task_id}
    unresolved = [issue for issue in paper_map["unresolved"] if affected.intersection(issue["affects"])]
    anchors: set[str] = set()
    for entity in entities:
        anchors.update(entity["evidence_ids"])
        anchors.update(entity.get("source_state_evidence_ids", []))
        anchors.update(entity.get("sample_link", {}).get("evidence_ids", []))
    for item in [*related, *unresolved]:
        anchors.update(item["evidence_ids"])
    selected_ids = set(task["evidence_ids"]) | anchors
    missing = selected_ids - set(evidence_by_id)
    if missing:
        raise ValueError(f"Task references missing evidence: {sorted(missing)}")
    table_contracts = {name: _load(_contract_path(root, name)) for name in task["target_tables"]}
    field_terms = tuple(
        token.lower()
        for table in table_contracts.values()
        for field in table.get("properties", {})
        for token in re.split(r"[_\s]+", field)
        if len(token) >= 5 and token.lower() not in {"notes", "other", "record"}
    )
    selected, evidence_selection = _neighbor_context(
        evidence, selected_ids, task["task_type"], additional_terms=field_terms,
        attribution_ids=frozenset(anchors),
    )
    lock = _load(root / "contracts" / "CONTRACT_LOCK.json")
    request = {
        "schema_version": RUNTIME_VERSION,
        "paper_id": paper_map["paper_id"],
        "task_id": task["task_id"],
        "task_type": task["task_type"],
        "entity_ids": task["entity_ids"],
        "entities": entities,
        "target_tables": task["target_tables"],
        "task_context": {
            "rationale": task["rationale"],
            "status": task["status"],
            "paper_scope": paper_map["scope"],
            "paper_source_state": paper_map.get("source_state", "uncertain"),
            "relevant_relations": related,
            "unresolved": unresolved,
            "evidence_selection": evidence_selection,
        },
        "table_contracts": table_contracts,
        "evidence_blocks": selected,
        "unit_policy": (root / "contracts" / "rules" / "unit_conversion.yaml").read_text(encoding="utf-8"),
        "contract_versions": {"business_contract": lock["lock_version"], "runtime_contract": RUNTIME_VERSION},
    }
    request_schema = _load(root / "contracts" / "runtime" / "task_request.schema.json")
    Draft202012Validator.check_schema(request_schema)
    Draft202012Validator(request_schema).validate(request)
    directory = _task_directory(run_dir, task)
    request_path = directory / "request.json"
    _write(request_path, request)
    modal_manifest = _modal_manifest(run_dir, selected)
    _write(directory / "modal_tasks.json", modal_manifest)
    request["task_context"]["modal_summary"] = {
        "structured_tables": sum(item["kind"] == "structured_table" for item in modal_manifest["items"]),
        "figures_ready": sum(item["status"] == "vision_complete" for item in modal_manifest["items"]),
        "figures_partial": sum(item["status"] == "vision_partial" for item in modal_manifest["items"]),
        "figures_pending": sum(item["status"] == "requires_vision" for item in modal_manifest["items"]),
    }
    _write(request_path, request)

    result_schema = _load(root / "contracts" / "runtime" / "sparse_claim_result.schema.json")
    prompt, prompt_manifest = assemble_professional_prompt(
        root, request, result_schema, include_skill_core=include_skill_core,
    )
    prompt_path = directory / "prompt.md"
    prompt_path.write_text(prompt, encoding="utf-8")
    _write(directory / "prompt_manifest.json", prompt_manifest)
    return request_path, prompt_path


def _runtime_validator(root: Path) -> Draft202012Validator:
    field_schema = _load(root / "contracts" / "runtime" / "field_value.schema.json")
    result_schema = _load(root / "contracts" / "runtime" / "task_result.schema.json")
    registry = Registry().with_resource("field_value.schema.json", Resource.from_contents(field_schema))
    Draft202012Validator.check_schema(field_schema)
    Draft202012Validator.check_schema(result_schema)
    return Draft202012Validator(result_schema, registry=registry)


def validate_task_result(data: dict[str, Any], run_dir: Path, task_id: str, project_root: Path | None = None) -> list[TaskIssue]:
    root = (project_root or _project_root()).resolve()
    issues: list[TaskIssue] = []
    for error in sorted(_runtime_validator(root).iter_errors(data), key=lambda item: list(item.absolute_path)):
        issues.append(TaskIssue("error", "JSON_SCHEMA", "/" + "/".join(map(str, error.absolute_path)), error.message))
    if any(issue.severity == "error" for issue in issues):
        return issues

    request_path = next((run_dir / "tasks").glob(f"{task_id}_*/request.json"), None)
    if request_path is None:
        raise FileNotFoundError(f"No prepared request for task {task_id}")
    request = _load(request_path)
    if data["paper_id"] != request["paper_id"]:
        issues.append(TaskIssue("error", "PAPER_ID_MISMATCH", "/paper_id", f"Expected {request['paper_id']}"))
    if data["task_id"] != request["task_id"] or data["task_type"] != request["task_type"]:
        issues.append(TaskIssue("error", "TASK_IDENTITY_MISMATCH", "/task_id", "Result task identity differs from request"))

    allowed_evidence = {block["evidence_id"] for block in request["evidence_blocks"]}
    evidence_by_id = {block["evidence_id"]: block for block in request["evidence_blocks"]}
    allowed_entities = set(request["entity_ids"])
    contracts = request["table_contracts"]
    issues.extend(_source_policy_issues(data, request))
    growth_methods: dict[str, str] = {}
    business_keys_seen: dict[tuple[Any, ...], int] = {}
    for record in data["records"]:
        if record["target_table"] == "material.Sample_Master":
            method = record["fields"].get("Growth_Method")
            if method and method["status"] == "asserted":
                growth_methods[record["owner_entity_id"]] = str(method["normalized_value"])
    record_ids: set[str] = set()
    for index, record in enumerate(data["records"]):
        base = f"/records/{index}"
        if record["record_temp_id"] in record_ids:
            issues.append(TaskIssue("error", "DUPLICATE_RECORD_ID", base + "/record_temp_id", "record_temp_id must be unique within a task"))
        record_ids.add(record["record_temp_id"])
        table = record["target_table"]
        if table not in request["target_tables"]:
            issues.append(TaskIssue("error", "UNREQUESTED_TABLE", base + "/target_table", f"Table {table} was not requested"))
            continue
        if record["owner_entity_id"] not in allowed_entities:
            issues.append(TaskIssue("error", "UNKNOWN_OWNER_ENTITY", base + "/owner_entity_id", "Record owner is not part of this task"))
        contract = contracts[table]
        properties = contract["properties"]
        allowed_methods = METHOD_CHILDREN.get(table)
        master_method = growth_methods.get(record["owner_entity_id"])
        if allowed_methods and master_method and not any(
            allowed.upper() in master_method.upper() for allowed in allowed_methods
        ):
            issues.append(TaskIssue(
                "error", "METHOD_CHILD_TABLE_MISMATCH", base + "/target_table",
                f"{table} is incompatible with master Growth_Method={master_method}",
            ))
        key_fields = BUSINESS_KEYS.get(table)
        if key_fields:
            key_values: list[Any] = [record.get("owner_entity_id")]
            complete_key = True
            for key_field in key_fields:
                if key_field in {"Sample_ID", "Device_ID"}:
                    continue
                value = record["fields"].get(key_field)
                normalized_key = value.get("normalized_value") if isinstance(value, dict) else None
                if normalized_key is None:
                    complete_key = False
                    break
                key_values.append(normalized_key)
            if complete_key:
                business_key = (table, *key_values)
                if business_key in business_keys_seen:
                    issues.append(TaskIssue("warning", "DUPLICATE_BUSINESS_KEY", base, f"Record shares business key with record index {business_keys_seen[business_key]}"))
                else:
                    business_keys_seen[business_key] = index
        unknown_applicability = sorted(set(record["applicability_evidence_ids"]) - allowed_evidence)
        if unknown_applicability:
            issues.append(TaskIssue("error", "EVIDENCE_OUTSIDE_TASK", base + "/applicability_evidence_ids", f"Evidence was not supplied to this task: {unknown_applicability}"))
        for field_name, field_value in record["fields"].items():
            field_path = f"{base}/fields/{field_name}"
            if field_name in SYSTEM_FIELDS:
                issues.append(TaskIssue("error", "SYSTEM_FIELD_FROM_LLM", field_path, "Identifiers are assigned by workflow/database code"))
                continue
            if field_name not in properties:
                issues.append(TaskIssue("error", "UNKNOWN_DATABASE_FIELD", field_path, f"Field is not in {table}"))
                continue
            unknown_evidence = sorted(set(field_value["evidence_ids"]) - allowed_evidence)
            if unknown_evidence:
                issues.append(TaskIssue("error", "EVIDENCE_OUTSIDE_TASK", field_path + "/evidence_ids", f"Evidence was not supplied to this task: {unknown_evidence}"))
            semantic_evidence_ids = set(record.get("applicability_evidence_ids") or []) | set(field_value.get("evidence_ids") or [])
            semantic_context = " ".join(
                _evidence_text(evidence_by_id[evidence_id])
                for evidence_id in semantic_evidence_ids
                if evidence_id in evidence_by_id
            )
            semantic_guardrail = _semantic_field_guardrail(
                table,
                field_name,
                field_value,
                properties.get(field_name),
                semantic_context,
            )
            if semantic_guardrail:
                quarantine_warning = (
                    field_value.get("status") == "uncertain"
                    and field_value.get("normalized_value") is None
                    and any(token in semantic_guardrail for token in ("is numeric", "contains a range", "expects dimension", "contains undeclared arithmetic", "unit inference is forbidden"))
                )
                issues.append(TaskIssue(
                    "warning" if quarantine_warning else "error", "SEMANTIC_FIELD_BOUNDARY", field_path,
                    semantic_guardrail,
                ))
            if (
                field_value.get("status") in {"asserted", "uncertain"}
                and _is_missing_raw(field_value.get("raw_value"))
                and field_value.get("normalized_value") is not None
            ):
                issues.append(TaskIssue(
                    "error", "MISSING_RAW_WITH_NORMALIZED", field_path,
                    "A normalized value is present although the source expression is missing or explicitly not reported",
                ))
            unit_guardrail = _unit_normalization_guardrail(table, field_name, field_value)
            if unit_guardrail:
                issues.append(TaskIssue(
                    "error", "UNIT_NORMALIZATION_MISMATCH", field_path,
                    unit_guardrail,
                ))
            if field_value["status"] == "asserted":
                cited_blocks = [evidence_by_id[evidence_id] for evidence_id in field_value.get("evidence_ids", []) if evidence_id in evidence_by_id]
                if field_value.get("raw_value") is not None and not _field_supported_by_evidence(field_value.get("raw_value"), field_value.get("raw_unit"), field_name, cited_blocks):
                    issues.append(TaskIssue("warning", "EVIDENCE_VALUE_NOT_FOUND", field_path, "Raw value is not directly locatable in the cited evidence; retain as candidate and review semantic entailment"))
                if any(CITED_MARKER_RE.search(_evidence_text(block)) for block in cited_blocks):
                    issues.append(TaskIssue("warning", "POSSIBLE_CITED_VALUE", field_path, "Cited/literature wording appears in evidence; verify this is a current-paper value"))
                normalized = field_value["normalized_value"]
                evidence_only = normalized is None and (
                    field_value.get("scalar_method") == "no_point"
                    or field_value.get("representative_value") is not None
                )
                schema_errors = [] if evidence_only else list(Draft202012Validator(properties[field_name]).iter_errors(normalized))
                for error in schema_errors:
                    issues.append(TaskIssue("error", "MYSQL_FIELD_CONSTRAINT", field_path + "/normalized_value", error.message))
                for violation in _range_violations(field_name, normalized):
                    issues.append(TaskIssue("error", "NUMERIC_SANITY_RANGE", field_path + "/normalized_value", violation))
                if field_name == "Unit" and table == "material.Characterization_Others":
                    issues.append(TaskIssue(
                        "warning", "CONDITIONAL_CV_REVIEW", field_path,
                        "Characterization_Others.Unit is a parameter-dependent CV; approve the unit against Parameter before publication",
                    ))
                if field_name == "Equipment_Type" and table in {"material.Equipment", "device.Equipment"}:
                    issues.append(TaskIssue(
                        "warning", "CONDITIONAL_CV_REVIEW", field_path,
                        "Equipment_Type must be checked against the owning growth/fabrication method before publication",
                    ))
                if field_name == "Junction_Type" and table == "device.Device_Master":
                    issues.append(TaskIssue(
                        "warning", "CONDITIONAL_CV_REVIEW", field_path,
                        "Junction_Type is architecture-dependent; verify its mapping against Device_Architecture before publication",
                    ))
                raw = str(field_value.get("raw_value") or "").strip()
                for evidence_id in field_value.get("evidence_ids", []):
                    block = evidence_by_id.get(evidence_id, {})
                    if block.get("source_type") != "figure" or not block.get("image_path"):
                        continue
                    vision_done = block.get("metadata", {}).get("vision_status") in {"analyzed", "digitized"}
                    raw_in_caption = bool(raw) and re.search(re.escape(raw), str(block.get("text") or ""), re.IGNORECASE) is not None
                    vision_exact = False
                    if vision_done:
                        analysis = block.get("metadata", {}).get("vision_analysis") or {}
                        for item in analysis.get("explicit_values", []):
                            if item.get("source") in {"image_text", "caption"} and str(item.get("value") or "").strip():
                                if str(item["value"]).strip().lower() in raw.lower() or raw.lower() in str(item["value"]).strip().lower():
                                    vision_exact = True
                                    break
                    if not raw_in_caption and not vision_exact:
                        issues.append(TaskIssue("warning", "FIGURE_PIXEL_EVIDENCE_UNAVAILABLE", field_path, "Value is attributed to figure pixels, but no image-capable analysis has been recorded; retain only as a non-publishable candidate and route to vision review"))

        if table == "device.Performance_IV":
            has_current = any(record["fields"].get(name, {}).get("status") == "asserted" for name in ("Current_A", "Current_Density_A_cm2"))
            has_bias = record["fields"].get("Bias_V", {}).get("status") == "asserted"
            has_r0a = record["fields"].get("R0A_Ohm_cm2", {}).get("status") == "asserted"
            if has_current and not has_bias:
                # A missing bias blocks MySQL publication for this point, but
                # must not discard a useful candidate record.  Keep it as a
                # review warning and let publication readiness remain false.
                issues.append(TaskIssue("warning", "BIAS_REQUIRED_FOR_CURRENT_POINT", base + "/fields/Bias_V", "Bias_V is required for current/current-density points; retain candidate and resolve before publication"))
            if has_r0a and not has_current and not has_bias:
                # Explicitly allowed by the business contract.
                pass
        if table == "device.Etching_Process":
            etch_type = record["fields"].get("Etch_Type", {}).get("normalized_value")
            wet_system = record["fields"].get("Wet_Etchant_System")
            if wet_system and wet_system.get("status") == "asserted" and etch_type not in {"wet", "other"}:
                issues.append(TaskIssue("warning", "CONDITIONAL_FIELD_MISMATCH", base + "/fields/Wet_Etchant_System", "Wet_Etchant_System is only applicable to wet etching"))
            wet_time = record["fields"].get("Wet_Etch_Time_s")
            etch_text = str(etch_type or record["fields"].get("Etch_Type", {}).get("raw_value") or "").lower()
            if wet_time and wet_time.get("status") in {"asserted", "uncertain", "conflict"} and any(marker in etch_text for marker in ("dry", "rie", "icp", "ion beam", "plasma")):
                issues.append(TaskIssue(
                    "error", "SEMANTIC_FIELD_BOUNDARY", base + "/fields/Wet_Etch_Time_s",
                    "Wet_Etch_Time_s cannot be populated by a dry etching record",
                ))
        if table == "device.Junction_Formation":
            method_value = str(record["fields"].get("Method", {}).get("normalized_value") or "").lower()
            cited_text = " ".join(_evidence_text(evidence_by_id[eid]).lower() for eid in record.get("applicability_evidence_ids", []) if eid in evidence_by_id)
            if "implant" in method_value and "isolation" in cited_text:
                issues.append(TaskIssue("warning", "ISOLATION_IMPLANT_REVIEW", base + "/fields/Method", "Implantation appears to be for isolation; verify it is not junction formation"))

        if table.split(".", 1)[1] not in {"Sample_Master", "Device_Master", "Literature_Meta"}:
            supported = [name for name, value in record["fields"].items() if name not in SYSTEM_FIELDS and value["status"] in {"asserted", "uncertain", "conflict"}]
            if not supported:
                sparse_allowed = (
                    record["record_status"] == "applicable_but_not_reported"
                    and bool(record["applicability_evidence_ids"])
                    and table in METHOD_CHILDREN
                    and growth_methods.get(record["owner_entity_id"]) in METHOD_CHILDREN[table]
                )
                if not sparse_allowed:
                    issues.append(TaskIssue("error", "EMPTY_CHILD_RECORD", base, "Empty child records require an evidenced, method-matched applicable_but_not_reported state"))

    for index, proposal in enumerate(data["entity_revision_proposals"]):
        unknown = sorted(set(proposal["evidence_ids"]) - allowed_evidence)
        if unknown:
            issues.append(TaskIssue("error", "EVIDENCE_OUTSIDE_TASK", f"/entity_revision_proposals/{index}/evidence_ids", f"Evidence was not supplied to this task: {unknown}"))
        source = proposal["source_entity_id"]
        if source is not None and source not in allowed_entities:
            issues.append(TaskIssue("error", "UNKNOWN_REVISION_ENTITY", f"/entity_revision_proposals/{index}/source_entity_id", f"Unknown source entity {source}"))
    for index, unresolved in enumerate(data["unresolved"]):
        base = f"/unresolved/{index}"
        unknown = sorted(set(unresolved["evidence_ids"]) - allowed_evidence)
        if unknown:
            issues.append(TaskIssue("error", "EVIDENCE_OUTSIDE_TASK", base + "/evidence_ids", f"Evidence was not supplied to this task: {unknown}"))
        owner = unresolved.get("owner_entity_id")
        if owner is not None and owner not in allowed_entities:
            # An unresolved claim may be discovered while scanning a nearby
            # evidence block and its owner can legitimately be outside this
            # task's entity batch. It must remain review-only, but it should
            # not invalidate every otherwise usable record in the task.
            issues.append(TaskIssue("warning", "UNKNOWN_UNRESOLVED_OWNER", base + "/owner_entity_id", "Unresolved item owner is not part of this task; keep for review only"))
    return issues


def _review(data: dict[str, Any], request: dict[str, Any], issues: list[TaskIssue]) -> str:
    evidence = {block["evidence_id"]: block for block in request["evidence_blocks"]}
    rows: list[str] = []
    for record in data["records"]:
        for name, value in record["fields"].items():
            excerpts = []
            for evidence_id in value["evidence_ids"]:
                block = evidence.get(evidence_id, {})
                excerpts.append(f"<code>{html.escape(evidence_id)}</code> {html.escape(str(block.get('source_locator', '')))}<blockquote>{html.escape(str(block.get('text', ''))[:500])}</blockquote>")
            rows.append(f"<tr><td>{html.escape(record['target_table'])}</td><td>{html.escape(record['owner_entity_id'])}</td><td>{html.escape(name)}</td><td>{html.escape(value['status'])}</td><td>{html.escape(str(value.get('evidence_type') or 'unknown'))}</td><td>{html.escape(str(value.get('review_status') or 'unreviewed'))}</td><td>{html.escape(str(value['raw_value']))}</td><td>{html.escape(str(value['normalized_value']))}</td><td>{''.join(excerpts)}</td></tr>")
    issue_html = "".join(f"<li class='{item.severity}'>{html.escape(item.severity.upper())} {html.escape(item.code)} {html.escape(item.path)} — {html.escape(item.message)}</li>" for item in issues) or "<li>No validation issues.</li>"
    return f"""<!doctype html><html><head><meta charset='utf-8'><title>Task {html.escape(data['task_id'])}</title><style>body{{font:14px/1.45 system-ui;margin:2rem}}table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #ddd;padding:.45rem;vertical-align:top}}blockquote{{margin:.3rem 0;background:#f6f8fa;padding:.4rem}}.error{{color:#b42318}}.warning{{color:#9a6700}}</style></head><body><h1>{html.escape(data['task_id'])} {html.escape(data['task_type'])}</h1><h2>Validation</h2><ul>{issue_html}</ul><h2>Candidate fields</h2><table><thead><tr><th>Table</th><th>Entity</th><th>Field</th><th>Status</th><th>Evidence type</th><th>Review status</th><th>Raw</th><th>Normalized</th><th>Evidence</th></tr></thead><tbody>{''.join(rows)}</tbody></table></body></html>"""


def validate_and_publish_task_result(response_path: Path, run_dir: Path, task_id: str, project_root: Path | None = None) -> tuple[Path, Path, Path]:
    root = (project_root or _project_root()).resolve()
    data = _load(response_path.resolve())
    directory = next((run_dir.resolve() / "tasks").glob(f"{task_id}_*"))
    if directory is None:
        raise FileNotFoundError(f"No prepared task directory for {task_id}")
    # P3: persist atomic evidence-grounded claims, then validate the lossless
    # deterministic projection rather than treating the model's record-shaped
    # response as a database row.
    request = _load(directory / "request.json")
    blocks_by_id = {block["evidence_id"]: block for block in request["evidence_blocks"]}
    for record in data.get("records") or []:
        if not isinstance(record, dict) or not isinstance(record.get("fields"), dict):
            continue
        table = record.get("target_table")
        specs = request["table_contracts"].get(table, {}).get("properties", {})
        for name, field_value in record["fields"].items():
            if not isinstance(field_value, dict):
                continue
            cited = [blocks_by_id[eid] for eid in field_value.get("evidence_ids", []) if eid in blocks_by_id]
            apply_numeric_observation(table, name, specs.get(name), field_value, cited)
    _, _, data = persist_claim_layer(data, directory, root / "contracts")
    annotate_candidate_provenance(data, request)
    # Re-persist after adding runtime-only provenance so claim_bundle and the
    # published candidate result remain lossless and review-visible.
    _, _, data = persist_claim_layer(data, directory, root / "contracts")
    issues = validate_task_result(data, run_dir.resolve(), task_id, root)
    valid = not any(item.severity == "error" for item in issues)
    # Task results are candidates only. MySQL NOT NULL/business-required fields
    # are evaluated exclusively by the separate final-publication gate.
    publication_ready = False
    report = {"schema_version": RUNTIME_VERSION, "paper_id": str(data.get("paper_id", "")), "artifact": f"tasks/{directory.name}/result.json", "valid": valid, "publication_ready": publication_ready, "issues": [item.to_dict() for item in issues]}
    report_path = directory / "validation.json"
    _write(report_path, report)
    if not report["valid"]:
        summary = "; ".join(f"{item['path']}: {item['message']}" for item in report["issues"][:20])
        raise ValueError(f"Task result validation failed: {summary}; full report: {report_path}")
    result_path = directory / "result.json"
    _write(result_path, data)
    review_path = directory / "review.html"
    review_path.write_text(_review(data, request, issues), encoding="utf-8")
    return result_path, report_path, review_path
