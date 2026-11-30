from __future__ import annotations

import json
import hashlib
import re
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from infrared_extraction.paths import resource_root
from typing import Any, Callable
from jsonschema import Draft202012Validator

from infrared_extraction.extraction import build_task, validate_and_publish_task_result
from infrared_extraction.tracing import record_message
from infrared_extraction.extraction.claim_protocol import (
    ensure_sparse_claim_envelope,
    project_sparse_claim_response,
)
from infrared_extraction.extraction.p0_guardrails import (
    composition_x_from_formula as _p0_composition_x_from_formula,
    expected_dimension as _p0_expected_dimension,
    numeric_field_violation as _p0_numeric_field_violation,
    scalar_from_raw as _p0_scalar_from_raw,
    total_thickness_violation as _p0_total_thickness_violation,
    unit_key as _p0_unit_key,
)
from infrared_extraction.extraction.unit_normalizer import normalize_field_unit
from infrared_extraction.ingest import ingest_paper
from infrared_extraction.llm import GenerationRequest, GenerationResponse, LLMProvider
from infrared_extraction.planning import (
    build_deterministic_paper_map,
    normalize_paper_map_result,
    prepare_paper_map,
    validate_and_publish_paper_map,
)
from infrared_extraction.planning.paper_map import TASK_TABLES
from infrared_extraction.quality import build_quantitative_coverage_report
from infrared_extraction.skill_policy import load_model_core
from scripts.audit_source_quality_gate import inspect as inspect_paper_source, write_outputs as write_quality_outputs
from scripts.export_run_tables import export_run_tables, render_35_tables_html
from scripts.verify_prompt_freeze import verify as verify_prompt_freeze
from infrared_extraction.vision import enrich_figure_blocks
from .reconcile import reconcile_candidate_records
from .run_control import atomic_json, bind_run, exclusive_run, measure_activity, run_graph, save_report, tracked_stages


TERMINAL = {"COMPLETED", "NEEDS_REVIEW", "FAILED"}
SYSTEM_FIELDS = {"Record_ID", "LIT_ID", "Sample_ID", "Device_ID"}
UNRESOLVED_KIND_ALIASES = {
    # Models sometimes use a more descriptive label than the runtime contract.
    # Keep the fact in the description, but normalize the discriminator before
    # schema validation so a useful candidate is not discarded wholesale.
    "entity_count": "entity_assignment",
    "sample_device_link": "entity_assignment",
    "alias": "other",
    "cv_mapping": "cv_unmapped",
    "missing_parameter": "out_of_schema",
    "no_target_field": "out_of_schema",
}
UNRESOLVED_KINDS = {
    "out_of_schema", "cv_unmapped", "vocab_extension_candidate", "entity_assignment", "source_scope",
    "unit_ambiguous", "figure_digitization", "other",
}
FIELD_STATUS_ALIASES = {
    "reported": "asserted",
    "explicit": "asserted",
    "present": "asserted",
    "supported": "asserted",
    "confirmed": "asserted",
    "ok": "asserted",
    "missing": "not_reported",
    "not_found": "not_reported",
    "notfound": "not_reported",
    "applicable_but_not_reported": "not_reported",
    "candidate": "uncertain",
    "partial": "uncertain",
    "unresolved": "uncertain",
    "unknown": "uncertain",
    "ambiguous": "uncertain",
    "derived": "uncertain",
    "other": "uncertain",
}
METHOD_APPLICABILITY_TABLES = {
    "material.MBE_Growth", "material.LPE_Growth",
    "material.MOCVD_Growth", "material.Bulk_Growth",
}
METHOD_CHILDREN = {
    "material.MBE_Growth": {"MBE"},
    "material.LPE_Growth": {"LPE"},
    "material.MOCVD_Growth": {"MOCVD"},
    "material.Bulk_Growth": {"Bridgman", "THM", "SSR"},
}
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


@dataclass(frozen=True)
class WorkflowResult:
    status: str
    run_dir: Path
    task_ids: list[str]
    staged: bool


class StateStore:
    def __init__(self, run_dir: Path, resume: bool = False) -> None:
        self.run_dir = run_dir
        self.path = run_dir / "workflow_state.json"
        self.events_path = run_dir / "workflow_events.jsonl"
        if resume and self.path.is_file():
            self.state = _load(self.path)
            return
        self.state: dict[str, Any] = {
            "workflow_version": "2.0", "status": "INGEST_PENDING",
            "paper_id": run_dir.name, "tasks": {}, "staged": False,
            "started_at": self.now(), "updated_at": self.now(), "error": None,
        }
        self.persist()

    @staticmethod
    def now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def persist(self) -> None:
        self.state["updated_at"] = self.now()
        atomic_json(self.path, self.state)

    def transition(self, status: str, **details: Any) -> None:
        previous = self.state["status"]
        self.state["status"] = status
        self.state.update(details)
        event = {"at": self.now(), "from": previous, "to": status, "details": details}
        with self.events_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event, ensure_ascii=False) + "\n")
        self.persist()

    def task(self, task_id: str, **details: Any) -> None:
        current = dict(self.state["tasks"].get(task_id, {}))
        current.update(details)
        self.state["tasks"][task_id] = current
        self.persist()


def _verify_contract_lock(root: Path) -> None:
    """Fail before model calls when active contracts changed without a new lock."""
    lock_path = root / "contracts" / "CONTRACT_LOCK.json"
    if not lock_path.is_file():
        raise FileNotFoundError(f"Missing contract lock: {lock_path}")
    lock = _load(lock_path)
    all_entries: list[str] = []
    for section in ("database", "schema", "vocab", "rules"):
        base = root / "contracts" / section
        entries = []
        for path in sorted(
            (item for item in base.rglob("*") if item.is_file()),
            key=lambda item: item.relative_to(root / "contracts").as_posix(),
        ):
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            entries.append(f"{digest}  {path.relative_to(root / 'contracts').as_posix()}")
        actual = hashlib.sha256(("\n".join(entries) + "\n").encode("utf-8")).hexdigest()
        expected = lock.get("sections", {}).get(section, {})
        if len(entries) != expected.get("file_count") or actual != expected.get("sha256"):
            raise RuntimeError(f"Active contract lock mismatch in {section}; run scripts/refresh_contract_lock.py after review")
        all_entries.extend(entries)
    aggregate = hashlib.sha256(("\n".join(all_entries) + "\n").encode("utf-8")).hexdigest()
    if len(all_entries) != lock.get("total_file_count") or aggregate != lock.get("aggregate_sha256"):
        raise RuntimeError("Active contract aggregate lock mismatch; aborting before model calls")


def _verify_prompt_schema_freeze(root: Path) -> None:
    failures = verify_prompt_freeze(root)
    if failures:
        raise RuntimeError(
            "Prompt/schema freeze mismatch; create a new freeze manifest after review: "
            + "; ".join(failures[:5])
        )


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _preserve_record_as_unresolved(result: dict[str, Any], record: dict[str, Any], reason: str) -> int:
    unresolved = result.setdefault("unresolved", [])
    added = 0
    for field_name, value in record.get("fields", {}).items():
        if not isinstance(value, dict):
            continue
        status = value.get("status") or value.get("s")
        if status not in {"asserted", "uncertain", "conflict"}:
            continue
        evidence_ids = list(value.get("evidence_ids") or value.get("e") or [])
        unresolved.append({
            "issue_id": f"AUTO-U{len(unresolved) + 1:04d}",
            "kind": "entity_assignment" if "owner" in reason or "entity" in reason else "out_of_schema",
            "description": f"{reason}; original_field={field_name}",
            "raw_value": value.get("raw_value", value.get("r")),
            "raw_unit": value.get("raw_unit", value.get("u")),
            "evidence_ids": evidence_ids,
            "owner_entity_id": record.get("owner_entity_id"),
            "suggested_table": record.get("target_table"),
            "suggested_field": field_name,
        })
        added += 1
    return added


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


def _apply_semantic_guardrails(
    result: dict[str, Any],
    record: dict[str, Any],
    record_index: int,
    repairs: list[dict[str, str]],
    table_contracts: dict[str, Any] | None = None,
    evidence_context: str = "",
) -> None:
    """Keep semantically unsafe fields lossless but out of the candidate row."""
    fields = record.get("fields") or {}
    context_text = " ".join(
        str(item.get("raw_value") or "")
        for item in fields.values()
        if isinstance(item, dict)
    )
    if evidence_context:
        context_text = f"{context_text} {evidence_context}"
    for field_name in list(fields):
        value = fields[field_name]
        if not isinstance(value, dict):
            continue
        table = str(record.get("target_table") or "")
        property_schema = (table_contracts or {}).get(table, {}).get("properties", {}).get(field_name)
        reason = _semantic_field_guardrail(table, field_name, value, property_schema, context_text)
        if reason is None:
            continue
        value_type = property_schema.get("type") if isinstance(property_schema, dict) else None
        numeric_property = value_type in ("number", "integer") or (isinstance(value_type, list) and any(item in {"number", "integer"} for item in value_type))
        numeric_quarantine = numeric_property and (
            "is numeric" in reason
            or "contains a range" in reason
            or "expects dimension" in reason
            or "contains undeclared arithmetic" in reason
            or "absolute x may not be inferred" in reason
            or "unit inference is forbidden" in reason
        )
        if numeric_quarantine:
            # Keep the evidence-grounded candidate visible, but make its
            # projection explicitly non-publishable and null-safe for MySQL.
            value["status"] = "uncertain"
            value["normalized_value"] = None
            value["normalized_unit"] = None
            value["confidence"] = min(float(value.get("confidence") or 0.5), 0.5)
            value["normalization_note"] = f"P0 quarantine: {reason}"
            _preserve_record_as_unresolved(result, {**record, "fields": {field_name: value}}, reason)
            repairs.append({
                "path": f"/records/{record_index}/fields/{field_name}",
                "action": f"quarantined numeric candidate; formal table projection is null: {reason}",
            })
            continue
        fields.pop(field_name)
        _preserve_record_as_unresolved(result, {**record, "fields": {field_name: value}}, reason)
        repairs.append({
            "path": f"/records/{record_index}/fields/{field_name}",
            "action": f"moved semantically unsafe field to unresolved: {reason}",
        })


def _apply_record_p0_guardrails(
    result: dict[str, Any],
    record: dict[str, Any],
    record_index: int,
    repairs: list[dict[str, str]],
) -> None:
    """Apply cross-field P0 rules after individual field normalization."""
    fields = record.get("fields") or {}
    table = str(record.get("target_table") or "")
    if table != "device.Etching_Process":
        return
    wet_time = fields.get("Wet_Etch_Time_s")
    etch_type = str(
        (fields.get("Etch_Type") or {}).get("normalized_value")
        or (fields.get("Etch_Type") or {}).get("raw_value")
        or ""
    ).lower()
    dry_markers = ("dry", "rie", "icp", "ion beam", "plasma")
    if isinstance(wet_time, dict) and wet_time.get("status") in {"asserted", "uncertain", "conflict"} and any(marker in etch_type for marker in dry_markers):
        fields.pop("Wet_Etch_Time_s", None)
        _preserve_record_as_unresolved(
            result,
            {**record, "fields": {"Wet_Etch_Time_s": wet_time}},
            "Wet_Etch_Time_s is incompatible with a dry etching record; a dry-process duration must use an in-scope dry-time field",
        )
        repairs.append({
            "path": f"/records/{record_index}/fields/Wet_Etch_Time_s",
            "action": "moved wet-etch duration from dry etching record to unresolved",
        })


def build_execution_map(run_dir: Path, paper_map: dict[str, Any]) -> dict[str, Any]:
    """Split oversized logical tasks into bounded entity batches.

    A batch avoids both overlong output and the input-token explosion caused by
    one call per entity/table. Coupled master/process/performance tables stay in
    the same call so relation context is not lost.
    """
    execution = json.loads(json.dumps(paper_map, ensure_ascii=False))
    blocks = [json.loads(line) for line in (run_dir / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    block_by_id = {item["evidence_id"]: item for item in blocks}
    order = {item["evidence_id"]: index for index, item in enumerate(blocks)}
    entities = {item["temp_id"]: item for group in paper_map["entities"].values() for item in group}
    new_tasks = []
    for task in paper_map["tasks"]:
        entity_ids = task.get("entity_ids", [])
        batches = [entity_ids[index:index + 3] for index in range(0, len(entity_ids), 3)] or [[]]
        for batch_index, batch in enumerate(batches, 1):
            aliases: list[str] = []
            seed: set[str] = set()
            for entity_id in batch:
                entity = entities.get(entity_id, {})
                aliases.extend(str(value).lower() for value in entity.get("aliases", []) if value)
                aliases.append(str(entity.get("description", "")).lower())
                seed.update(entity.get("evidence_ids", []))
            for relation in paper_map.get("relations", []):
                if set(batch) & {relation.get("subject_id"), relation.get("object_id")}:
                    seed.update(relation.get("evidence_ids", []))
            for evidence_id in task.get("evidence_ids", []):
                text = str(block_by_id.get(evidence_id, {}).get("text", "")).lower()
                if any(alias and alias in text for alias in aliases):
                    seed.add(evidence_id)
            expanded = set(seed)
            for evidence_id in list(seed):
                if evidence_id in order:
                    index = order[evidence_id]
                    for neighbor in blocks[max(0, index - 1):index + 2]:
                        if neighbor["evidence_id"] in task.get("evidence_ids", []):
                            expanded.add(neighbor["evidence_id"])
            selected_evidence = [eid for eid in task.get("evidence_ids", []) if eid in expanded] or task.get("evidence_ids", [])
            child = dict(task)
            if len(batches) > 1:
                child["task_id"] = f"{task['task_id']}-B{batch_index:02d}"
                child["entity_ids"] = batch
                child["evidence_ids"] = selected_evidence
                child["rationale"] = f"batch:{task['task_id']};entities:{','.join(batch)}"
            new_tasks.append(child)
    execution["tasks"] = new_tasks

    # Master entities are workflow anchors, not optional side effects of a
    # process/performance task.  A paper may contain characterization or
    # performance evidence without containing a growth/fabrication task, and
    # the previous design then left child records orphaned.  Run one bounded
    # master-only task per entity domain so every extracted child has a stable
    # parent while keeping the Paper Map's semantic task discovery unchanged.
    master_specs = (
        ("samples", "material.Sample_Master", "material_growth", "sample"),
        ("devices", "device.Device_Master", "device_fabrication", "device"),
    )
    used_ids = {
        str(task.get("task_id"))
        for task in execution["tasks"]
        if task.get("task_id")
    }
    numeric_ids = [
        int(match.group(1))
        for value in used_ids
        if (match := re.fullmatch(r"T(\d+)", value))
    ]
    next_number = max(numeric_ids, default=0) + 1
    master_repairs: list[dict[str, Any]] = []
    for entity_key, master_table, task_type, label in master_specs:
        entity_items = list(paper_map["entities"].get(entity_key, []))
        if not entity_items:
            continue
        entity_ids = [str(item["temp_id"]) for item in entity_items]
        evidence_ids: list[str] = []
        for item in entity_items:
            for evidence_id in item.get("evidence_ids", []):
                if evidence_id not in evidence_ids:
                    evidence_ids.append(evidence_id)
        existing = [
            task for task in execution["tasks"]
            if task.get("task_type") != "literature_scope"
            and master_table in task.get("target_tables", [])
        ]
        covered = {
            entity_id for task in existing for entity_id in task.get("entity_ids", [])
        }
        missing_entity_ids = [entity_id for entity_id in entity_ids if entity_id not in covered]
        if missing_entity_ids:
            task_id = f"T{next_number:02d}"
            while task_id in used_ids:
                next_number += 1
                task_id = f"T{next_number:02d}"
            used_ids.add(task_id)
            next_number += 1
            execution["tasks"].append({
                "task_id": task_id,
                "task_type": task_type,
                "entity_ids": missing_entity_ids,
                "target_tables": [master_table],
                "evidence_ids": evidence_ids,
                "rationale": f"deterministic {label} master-anchor task; one canonical parent per paper-local entity",
                "status": "recommended",
            })
            master_repairs.append({
                "action": "created deterministic master-anchor task for uncovered entities",
                "task_id": task_id,
                "table": master_table,
                "entity_ids": missing_entity_ids,
            })
        # If a malformed Paper Map placed the same master table in multiple
        # tasks for the same domain, keep the first owner and remove duplicate
        # copies. This prevents two model calls from producing competing
        # parent rows while preserving the original task's child tables.
        seen_entities: set[str] = set()
        for task in execution["tasks"]:
            if task.get("task_type") == "literature_scope" or master_table not in task.get("target_tables", []):
                continue
            overlap = seen_entities & set(task.get("entity_ids", []))
            if overlap:
                task["target_tables"] = [
                    table for table in task["target_tables"] if table != master_table
                ]
                master_repairs.append({
                    "action": "removed duplicate master table from overlapping task",
                    "from_task": task.get("task_id"),
                    "table": master_table,
                    "overlapping_entities": sorted(overlap),
                })
            seen_entities.update(task.get("entity_ids", []))
        execution["tasks"] = [
            task for task in execution["tasks"]
            if task.get("task_type") == "literature_scope" or task.get("target_tables")
        ]
    execution["execution_repairs"] = master_repairs
    execution["plan_role"] = "canonical_execution_plan"
    execution["plan_source"] = "paper_map.json"
    execution["plan_sha256"] = hashlib.sha256(
        json.dumps(execution, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    serialized = json.dumps(execution, ensure_ascii=False, indent=2) + "\n"
    (run_dir / "execution_map.json").write_text(serialized, encoding="utf-8")
    (run_dir / "canonical_execution_plan.json").write_text(serialized, encoding="utf-8")
    return execution


def _verify_execution_plan(run_dir: Path) -> dict[str, Any]:
    """Verify that task execution uses the exact frozen post-Paper-Map plan."""
    execution_path = run_dir / "execution_map.json"
    canonical_path = run_dir / "canonical_execution_plan.json"
    if not execution_path.is_file() or not canonical_path.is_file():
        raise FileNotFoundError("Missing canonical execution plan artifacts")
    execution = _load(execution_path)
    canonical = _load(canonical_path)
    if execution != canonical:
        raise RuntimeError("execution_map.json differs from canonical_execution_plan.json")
    declared = execution.get("plan_sha256")
    unsigned = json.loads(json.dumps(execution, ensure_ascii=False))
    unsigned.pop("plan_sha256", None)
    actual = hashlib.sha256(json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    if declared != actual:
        raise RuntimeError("Canonical execution plan hash mismatch; refusing to run edited tasks")
    return execution


def normalize_model_result(
    data: dict[str, Any],
    table_contracts: dict[str, Any] | None = None,
    evidence_blocks: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Apply lossless structural repairs while preserving the original model JSON."""
    normalized = json.loads(json.dumps(data, ensure_ascii=False))
    repairs: list[dict[str, str]] = []
    # This normalizer is shared by the workflow's T00 Paper Map save path and
    # professional task-result save path.  Only task results have `records`;
    # Paper Map has its own unresolved-kind vocabulary and must pass through
    # unchanged.
    if "records" in normalized:
        if not isinstance(normalized.get("records"), list):
            normalized["records"] = []
            repairs.append({"path": "/records", "action": "replaced null or non-array records with empty candidate list"})
        if "unresolved" in normalized and not isinstance(normalized.get("unresolved"), list):
            normalized["unresolved"] = []
            repairs.append({"path": "/unresolved", "action": "replaced null or non-array unresolved list with empty list"})
        normalized["records"] = [
            item for item in normalized["records"]
            if isinstance(item, dict)
        ]
        for unresolved_index, unresolved in enumerate(normalized.get("unresolved") or []):
            if not isinstance(unresolved, dict):
                continue
            kind = unresolved.get("kind")
            if kind not in UNRESOLVED_KINDS:
                mapped = UNRESOLVED_KIND_ALIASES.get(str(kind), "other")
                description = str(unresolved.get("description") or "").strip()
                unresolved["description"] = f"[original_kind={kind}] {description}".strip()
                unresolved["kind"] = mapped
                repairs.append({
                    "path": f"/unresolved/{unresolved_index}/kind",
                    "action": f"mapped non-contract unresolved kind {kind!r} to {mapped!r}",
                })
    elif "tasks" in normalized:
        # Paper Map discovers relevance; the contract owns table-to-family
        # routing. Correct uniquely routable tables locally so a semantic hit
        # such as Composition_Profile cannot invalidate the entire map merely
        # because the model placed it under material_growth.
        task_numbers = [int(m.group(1)) for task in normalized["tasks"] if (m := re.fullmatch(r"T(\d+)", str(task.get("task_id", ""))))]
        next_number = max(task_numbers, default=0) + 1
        additions: list[dict[str, Any]] = []
        for task_index, task in enumerate(normalized["tasks"]):
            declared = task.get("task_type")
            if declared in TASK_TABLES and declared != "literature_scope":
                original_tables = list(task.get("target_tables") or [])
                task["target_tables"] = sorted(TASK_TABLES[declared])
                if task["target_tables"] != original_tables:
                    repairs.append({"path": f"/tasks/{task_index}/target_tables", "action": f"replaced model table choices with fixed {declared} table set"})
            kept = []
            misplaced: dict[str, list[str]] = {}
            for table in task.get("target_tables") or []:
                if table in TASK_TABLES.get(declared, set()):
                    kept.append(table)
                    continue
                owners = [family for family, tables in TASK_TABLES.items() if family != "literature_scope" and table in tables]
                if len(owners) == 1:
                    misplaced.setdefault(owners[0], []).append(table)
                elif not owners:
                    repairs.append({"path": f"/tasks/{task_index}/target_tables", "action": f"removed unknown non-contract table {table}"})
                else:
                    kept.append(table)
            task["target_tables"] = kept
            for family, tables in misplaced.items():
                destination = next((candidate for candidate in normalized["tasks"] + additions if candidate.get("task_type") == family and set(candidate.get("entity_ids", [])) == set(task.get("entity_ids", []))), None)
                if destination is None:
                    destination = dict(task)
                    destination["task_id"] = f"T{next_number:02d}"; next_number += 1
                    destination["task_type"] = family
                    destination["target_tables"] = []
                    destination["rationale"] = f"deterministic contract routing from {declared}: " + str(task.get("rationale") or "")
                    additions.append(destination)
                destination["target_tables"] = sorted(set(destination.get("target_tables", [])) | set(tables))
                repairs.append({"path": f"/tasks/{task_index}/target_tables", "action": f"routed {tables} from {declared} to {family}"})
        normalized["tasks"].extend(additions)
        normalized["tasks"] = [task for task in normalized["tasks"] if task.get("target_tables") or task.get("task_type") == "literature_scope"]
    # A model can identify a valid contracted field but attach it to the wrong
    # coupled table (for example QE_internal_pct under Performance_Spectral
    # instead of Performance_Detectivity). If exactly one requested contract
    # owns that field, re-home it deterministically instead of retrying the
    # whole task or discarding supported evidence.
    if table_contracts:
        records = normalized.get("records") or []
        additions: list[dict[str, Any]] = []
        for record_index, record in enumerate(list(records)):
            if not isinstance(record, dict):
                continue
            source_table = str(record.get("target_table", ""))
            source_properties = table_contracts.get(source_table, {}).get("properties", {})
            if not isinstance(record.get("fields"), dict):
                record["fields"] = {}
                repairs.append({"path": f"/records/{record_index}/fields", "action": "replaced null or non-object fields with empty object"})
            for name in list(record.get("fields") or {}):
                if record["fields"][name] is None:
                    record["fields"].pop(name)
                    repairs.append({
                        "path": f"/records/{record_index}/fields/{name}",
                        "action": "removed null sparse field (equivalent to not reported)",
                    })
                    continue
                if name in SYSTEM_FIELDS or name in source_properties:
                    continue
                destinations = [
                    table for table, contract in table_contracts.items()
                    if name in contract.get("properties", {}) and name not in SYSTEM_FIELDS
                ]
                if len(destinations) != 1:
                    continue
                destination = destinations[0]
                owner = record.get("owner_entity_id")
                target = next((item for item in records + additions if item.get("target_table") == destination and item.get("owner_entity_id") == owner), None)
                if target is None:
                    value = record["fields"][name]
                    evidence_ids = list(value.get("evidence_ids", []))
                    target = {
                        "record_temp_id": f"AUTO_{len(records) + len(additions) + 1:03d}",
                        "target_table": destination,
                        "owner_entity_id": owner,
                        "record_status": "partial",
                        "applicability_evidence_ids": evidence_ids,
                        "fields": {},
                    }
                    additions.append(target)
                target["fields"][name] = record["fields"].pop(name)
                target["applicability_evidence_ids"] = sorted(set(target.get("applicability_evidence_ids", [])) | set(target["fields"][name].get("evidence_ids", [])))
                repairs.append({
                    "path": f"/records/{record_index}/fields/{name}",
                    "action": f"re-homed field from {source_table} to unique requested owner {destination}",
                })
        records.extend(additions)

    for record_index, record in enumerate(normalized.get("records", [])):
        if record.get("record_status") == "candidate":
            record["record_status"] = "partial"
            repairs.append({"path": f"/records/{record_index}/record_status", "action": "mapped legacy candidate status to partial"})
        fields = record.get("fields")
        if not isinstance(fields, dict):
            fields = {}
            record["fields"] = fields
            repairs.append({"path": f"/records/{record_index}/fields", "action": "replaced null or non-object fields with empty object"})
        for name in list(fields):
            path = f"/records/{record_index}/fields/{name}"
            if fields[name] is None:
                del fields[name]
                repairs.append({"path": path, "action": "removed null sparse field (equivalent to not reported)"})
                continue
            if name in SYSTEM_FIELDS:
                del fields[name]
                repairs.append({"path": path, "action": "removed workflow-owned identifier"})
                continue
            value = fields[name]
            if not isinstance(value, dict):
                value = {
                    "status": "uncertain", "raw_value": value,
                    "raw_unit": None, "normalized_value": value,
                    "normalized_unit": None, "evidence_ids": [], "confidence": 0.0,
                }
                fields[name] = value
                repairs.append({"path": path, "action": "wrapped scalar field as evidence-free uncertain candidate"})
            if isinstance(value, dict) and "status" not in value and "s" not in value and "value" in value:
                evidence = value.get("evidence_ids") or ([value["evidence_id"]] if value.get("evidence_id") else [])
                raw_value = value.get("raw_text") if value.get("raw_text") is not None else value.get("value")
                value = {
                    "status": "asserted", "raw_value": raw_value,
                    "raw_unit": value.get("unit"), "normalized_value": value.get("value"),
                    "normalized_unit": value.get("unit"), "evidence_ids": evidence,
                    "confidence": value.get("confidence", 0.5),
                }
                fields[name] = value
                repairs.append({"path": path, "action": "converted legacy direct-claim field shape"})
            if "s" in value:
                compact = value
                value = {
                    "status": compact.get("s"),
                    "raw_value": compact.get("r"),
                    "raw_unit": compact.get("u"),
                    "normalized_value": compact.get("v", compact.get("r")),
                    "normalized_unit": compact.get("nu", compact.get("u")),
                    "evidence_ids": compact.get("e", []),
                    "confidence": compact.get("c"),
                }
                if compact.get("et") is not None:
                    value["evidence_type"] = compact["et"]
                for metadata_key in ("source_state", "source_state_reason", "source_row_id"):
                    if compact.get(metadata_key) is not None:
                        value[metadata_key] = compact[metadata_key]
                if compact.get("nn") is not None:
                    value["normalization_note"] = compact["nn"]
                if "candidates" in compact:
                    value["candidates"] = compact["candidates"]
                fields[name] = value
                repairs.append({"path": path, "action": "expanded compact field wire format"})
            if "state" in value and "status" not in value:
                value["status"] = value.pop("state")
                repairs.append({"path": path, "action": "renamed state to status"})
            status = value.get("status")
            status_key = str(status or "").strip().lower().replace("-", "_").replace(" ", "_")
            mapped_status = FIELD_STATUS_ALIASES.get(status_key)
            if mapped_status is not None:
                if status_key == "derived" and value.get("evidence_type") is None:
                    value["evidence_type"] = "derived"
                    repairs.append({
                        "path": path + "/evidence_type",
                        "action": "preserved derived status as evidence_type=derived",
                    })
                value["status"] = mapped_status
                if status_key != mapped_status:
                    value["normalization_note"] = (
                        f"status compatibility mapping: {status!r} -> {mapped_status!r}"
                    )
                    repairs.append({
                        "path": path + "/status",
                        "action": f"mapped compatible field status {status!r} to {mapped_status!r}",
                    })
            elif status is None:
                value["status"] = "uncertain"
                repairs.append({"path": path + "/status", "action": "defaulted omitted field status to uncertain"})
            confidence = value.get("confidence")
            if isinstance(confidence, str):
                confidence_text = confidence.strip().lower().replace("_", " ").replace("-", " ")
                confidence_labels = {
                    "very high": 0.95, "high": 0.85, "medium high": 0.75,
                    "medium": 0.65, "moderate": 0.65, "medium low": 0.55,
                    "low": 0.4, "very low": 0.2,
                }
                try:
                    normalized_confidence = float(confidence_text)
                    confidence_action = f"parsed numeric confidence string {confidence!r}"
                except ValueError:
                    normalized_confidence = confidence_labels.get(confidence_text, 0.5)
                    confidence_action = f"mapped confidence label {confidence!r} to {normalized_confidence}"
                value["confidence"] = normalized_confidence
                repairs.append({"path": path + "/confidence", "action": confidence_action})
            if value.get("status") in {"missing", "applicable_but_not_reported", "candidate"}:
                old_status = value.get("status")
                value["status"] = "uncertain" if old_status == "candidate" else "not_reported"
                repairs.append({"path": path + "/status", "action": f"mapped {old_status} to {value['status']}"})
            # A valid conflict needs at least two attributable candidates and
            # no single normalized value.  Some providers emit the label
            # ``conflict`` for a lone ambiguous reading without the required
            # candidate list. Preserve the raw claim, but downgrade it locally
            # to ``uncertain`` so one malformed field cannot abort the task.
            if value.get("status") == "conflict":
                candidates = value.get("candidates")
                if not isinstance(candidates, list) or len(candidates) < 2:
                    value["status"] = "uncertain"
                    value["normalization_note"] = (
                        "local downgrade: conflict label lacked two attributable candidates"
                    )
                    repairs.append({
                        "path": path + "/status",
                        "action": "downgraded incomplete conflict to uncertain without discarding raw value",
                    })
            # A normalized value without a source expression is not a missing
            # value that the workflow may silently publish.  Convert it to the
            # explicit missing state and discard the invented scalar/enum.
            if value.get("status") in {"asserted", "uncertain"} and _is_missing_raw(value.get("raw_value")):
                value["status"] = "not_reported"
                value["raw_value"] = None
                value["raw_unit"] = None
                value["normalized_value"] = None
                value["normalized_unit"] = None
                value["evidence_ids"] = []
                value["confidence"] = 0.0
                value["missing_reason"] = "model supplied no source expression; normalized value was discarded"
                repairs.append({
                    "path": path,
                    "action": "discarded normalized value because raw_value was missing or an explicit not-reported marker",
                })
                continue
            if "validation_note" in value:
                value.setdefault("normalization_note", value.pop("validation_note"))
                repairs.append({"path": path + "/validation_note", "action": "renamed validation_note to normalization_note"})
            # Some OpenAI-compatible providers omit nullable members despite
            # the response schema. These are representation-only defaults and
            # do not invent scientific data.
            for nullable_key in ("raw_unit", "normalized_unit"):
                if nullable_key not in value:
                    value[nullable_key] = None
                    repairs.append({"path": path + f"/{nullable_key}", "action": "filled omitted nullable member with null"})
            if "normalized_value" not in value:
                value["normalized_value"] = value.get("raw_value")
                repairs.append({"path": path + "/normalized_value", "action": "derived omitted normalized value from raw value"})
            if value.get("status") in {"asserted", "uncertain"} and value.get("confidence") is None:
                value["confidence"] = 0.5
                repairs.append({"path": path + "/confidence", "action": "defaulted omitted confidence to neutral 0.5"})
            if value.get("status") == "not_reported" and "missing_reason" not in value:
                value["missing_reason"] = str(value.get("normalization_note") or "not reported in supplied evidence")
                repairs.append({"path": path + "/missing_reason", "action": "filled missing reason for explicit not_reported field"})
            if value.get("status") == "not_reported":
                value["raw_value"] = None
                value["normalized_value"] = None
                value["evidence_ids"] = []
                value["confidence"] = 0.0
            if value.get("status") == "asserted":
                # Some providers return v already in the target unit while
                # leaving u as the source unit. Recompute from the raw scalar
                # in that case; otherwise the normalizer would convert v a
                # second time (for example 10 min -> 0.002778 h).
                already_target = False
                raw_scalar = _scalar_from_raw(value.get("raw_value"))
                if raw_scalar is not None and value.get("raw_unit") and value.get("normalized_unit"):
                    recomputed, target_unit, recompute_note = normalize_field_unit(
                        str(record.get("target_table", "")), name, raw_scalar, value.get("raw_unit")
                    )
                    if (
                        recompute_note
                        and _unit_key(value.get("normalized_unit")) == _unit_key(target_unit)
                        and isinstance(value.get("normalized_value"), (int, float))
                        and not isinstance(value.get("normalized_value"), bool)
                    ):
                        already_target = True
                        if abs(float(value["normalized_value"]) - float(recomputed)) > max(1e-9, abs(float(recomputed)) * 0.02):
                            value["normalized_value"] = recomputed
                            value["normalized_unit"] = target_unit
                            value["normalization_note"] = f"{recompute_note}; recomputed from raw_value to prevent double conversion"
                            repairs.append({"path": path, "action": value["normalization_note"]})
                if not already_target:
                    converted, target_unit, note = normalize_field_unit(
                        str(record.get("target_table", "")), name,
                        value.get("normalized_value"), value.get("raw_unit"),
                    )
                    if note:
                        value["normalized_value"] = converted
                        value["normalized_unit"] = target_unit
                        value["normalization_note"] = note
                        repairs.append({"path": path, "action": note})
            raw = value.get("raw_value")
            if raw is not None and not isinstance(raw, str):
                value["raw_value"] = json.dumps(raw, ensure_ascii=False)
                repairs.append({"path": path + "/raw_value", "action": "serialized scalar as string"})
            if name == "Composition_x" and record.get("target_table") == "material.Sample_Master":
                formula_x = _p0_composition_x_from_formula(value.get("raw_value"))
                if formula_x is not None and value.get("normalized_value") != formula_x:
                    value["normalized_value"] = formula_x
                    value["normalized_unit"] = None
                    value["normalization_note"] = "parsed Cd mole fraction from an explicit Hg_aCd_bTe stoichiometric formula"
                    repairs.append({
                        "path": path + "/normalized_value",
                        "action": "mapped the explicit Cd subscript in Hg_aCd_bTe to Composition_x",
                    })
            # A direct scalar in the source expression may be parsed locally;
            # this is representation normalization, not scientific inference.
            # It also prevents the exporter from falling back to text in a
            # numeric MySQL column when the provider omitted ``normalized_value``.
            if value.get("status") == "asserted" and table_contracts:
                property_schema = table_contracts.get(record.get("target_table"), {}).get("properties", {}).get(name)
                value_type = property_schema.get("type") if isinstance(property_schema, dict) else None
                numeric_target = value_type == "number" or value_type == "integer" or (isinstance(value_type, list) and any(item in {"number", "integer"} for item in value_type))
                if numeric_target and value.get("normalized_value") is None:
                    raw_scalar = _p0_scalar_from_raw(value.get("raw_value"))
                    if raw_scalar is not None:
                        converted, target_unit, conversion_note = normalize_field_unit(
                            str(record.get("target_table", "")), name, raw_scalar, value.get("raw_unit")
                        )
                        value["normalized_value"] = converted
                        value["normalized_unit"] = target_unit or value.get("raw_unit")
                        repairs.append({
                            "path": path + "/normalized_value",
                            "action": conversion_note or "parsed direct scalar from raw source expression",
                        })
            if value.get("status") == "asserted" and table_contracts and isinstance(value.get("raw_value"), str):
                property_schema = table_contracts.get(record.get("target_table"), {}).get("properties", {}).get(name, {})
                numeric_target = property_schema.get("type") == "number" or "number" in property_schema.get("type", [])
                qualified_raw = re.match(r"^\s*(?:[<>≤≥≈~]|[-+]?\d+(?:\.\d+)?\s*(?:-|–|to)\s*[-+]?\d)", value["raw_value"])
                if numeric_target and qualified_raw:
                    value["status"] = "uncertain"
                    value["normalized_value"] = None
                    value["normalized_unit"] = None
                    value["confidence"] = min(float(value.get("confidence") or 0.5), 0.5)
                    value["normalization_note"] = "local downgrade: inequality, approximation, or range cannot be silently represented as one scalar"
                    repairs.append({"path": path, "action": "downgraded qualified numeric expression to uncertain"})
            if value.get("status") == "asserted" and value.get("normalized_value") is None and raw is not None and table_contracts:
                property_schema = table_contracts.get(record.get("target_table"), {}).get("properties", {}).get(name)
                if property_schema and not list(Draft202012Validator(property_schema).iter_errors(raw)):
                    value["normalized_value"] = raw
                    repairs.append({"path": path + "/normalized_value", "action": "copied schema-valid raw scalar"})
            if value.get("status") == "asserted" and table_contracts:
                property_schema = table_contracts.get(record.get("target_table"), {}).get("properties", {}).get(name)
                normalized_value = value.get("normalized_value")
                if property_schema and list(Draft202012Validator(property_schema).iter_errors(normalized_value)):
                    value["status"] = "uncertain"
                    value["normalized_value"] = None
                    value["normalized_unit"] = None
                    value["confidence"] = min(float(value.get("confidence") or 0.5), 0.5)
                    value["normalization_note"] = "local downgrade: source value retained but cannot safely satisfy target field type/CV"
                    repairs.append({"path": path, "action": "downgraded schema-incompatible asserted value to uncertain"})
        record_evidence_ids = set(record.get("applicability_evidence_ids") or [])
        record_evidence_ids.update(
            evidence_id
            for value in fields.values()
            if isinstance(value, dict)
            for evidence_id in value.get("evidence_ids", [])
        )
        evidence_context = " ".join(
            str(block.get("text", "")) + " " + " ".join(
                " | ".join(str(cell) for cell in row)
                for row in (block.get("table_rows") or [])
            )
            for block in (evidence_blocks or [])
            if block.get("evidence_id") in record_evidence_ids
        )
        _apply_semantic_guardrails(normalized, record, record_index, repairs, table_contracts, evidence_context)
        _apply_record_p0_guardrails(normalized, record, record_index, repairs)
        if "applicability_evidence_ids" not in record:
            record["applicability_evidence_ids"] = sorted({
                evidence_id for value in fields.values()
                for evidence_id in value.get("evidence_ids", [])
            })
            repairs.append({"path": f"/records/{record_index}/applicability_evidence_ids", "action": "derived omitted applicability evidence from field evidence"})
    if "records" in normalized:
        method_by_owner: dict[str, str] = {}
        for record in normalized["records"]:
            if record.get("target_table") != "material.Sample_Master":
                continue
            method = (record.get("fields") or {}).get("Growth_Method")
            if isinstance(method, dict) and method.get("normalized_value") is not None:
                method_by_owner[record.get("owner_entity_id")] = str(method["normalized_value"])
        route_rejected: set[int] = set()
        for record_index, record in enumerate(normalized["records"]):
            table = record.get("target_table")
            allowed_methods = METHOD_CHILDREN.get(table)
            method = method_by_owner.get(record.get("owner_entity_id"))
            if allowed_methods and method and not any(
                allowed in method.upper() for allowed in allowed_methods
            ):
                _preserve_record_as_unresolved(
                    normalized,
                    record,
                    f"method-specific child table does not match master Growth_Method={method}",
                )
                repairs.append({
                    "path": f"/records/{record_index}",
                    "action": f"removed method-child record from {table}; master method is {method}",
                })
                route_rejected.add(record_index)

        retained_records = []
        for record_index, record in enumerate(normalized["records"]):
            if record_index in route_rejected:
                continue
            if table_contracts and record.get("target_table") in table_contracts:
                allowed_fields = set(table_contracts[record["target_table"]].get("properties", {})) - SYSTEM_FIELDS
                for field_name in list(record.get("fields", {})):
                    if field_name not in allowed_fields:
                        temporary = {**record, "fields": {field_name: record["fields"].pop(field_name)}}
                        _preserve_record_as_unresolved(normalized, temporary, "field has no unique fixed-table mapping")
                        repairs.append({"path": f"/records/{record_index}/fields/{field_name}", "action": "moved unmappable field to unresolved"})
            supported_fields = [value for value in record.get("fields", {}).values() if isinstance(value, dict) and value.get("status") in {"asserted", "uncertain", "conflict"}]
            sparse_method_record = record.get("record_status") == "applicable_but_not_reported" and record.get("target_table") in METHOD_APPLICABILITY_TABLES
            if not supported_fields and not sparse_method_record:
                repairs.append({
                    "path": f"/records/{record_index}",
                    "action": "removed empty non-applicability record",
                })
                continue
            if "owner_entity_id" in record and record.get("owner_entity_id") is None:
                _preserve_record_as_unresolved(normalized, record, "record owner is unresolved")
                repairs.append({
                    "path": f"/records/{record_index}/owner_entity_id",
                    "action": "removed record with unresolved owner; source remains in raw model response",
                })
                continue
            retained_records.append(record)
        normalized["records"] = retained_records
    return normalized, repairs


def _save_attempt(
    directory: Path, attempt: int, response: Any,
    table_contracts: dict[str, Any] | None = None,
    allowed_evidence_ids: set[str] | None = None,
    allowed_owner_ids: set[str] | None = None,
    evidence_blocks: list[dict[str, Any]] | None = None,
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    stem = directory / f"model_attempt_{attempt:02d}"
    (stem.with_suffix(".raw.txt")).write_text(response.raw_text, encoding="utf-8")
    if response.parsed_json is not None and "tasks" in response.parsed_json:
        map_normalized, map_repairs = normalize_paper_map_result(response.parsed_json)
        normalized, repairs = normalize_model_result(map_normalized, table_contracts, evidence_blocks)
        repairs = [*map_repairs, *repairs]
    else:
        normalized, repairs = normalize_model_result(response.parsed_json, table_contracts, evidence_blocks) if response.parsed_json is not None else (None, [])
    if normalized is not None and allowed_owner_ids is not None and "records" in normalized:
        kept = []
        for index, record in enumerate(normalized["records"]):
            if record.get("owner_entity_id") not in allowed_owner_ids:
                _preserve_record_as_unresolved(normalized, record, "record owner is outside this task batch")
                repairs.append({"path": f"/records/{index}/owner_entity_id", "action": "removed record owned by entity outside this task batch"})
                continue
            kept.append(record)
        normalized["records"] = kept
    if normalized is not None and allowed_evidence_ids is not None and "tasks" in normalized:
        def prune(item: dict[str, Any], path: str) -> None:
            if "evidence_ids" not in item:
                return
            original = list(item.get("evidence_ids") or [])
            item["evidence_ids"] = [evidence_id for evidence_id in original if evidence_id in allowed_evidence_ids]
            if item["evidence_ids"] != original:
                repairs.append({"path": path + "/evidence_ids", "action": "removed evidence IDs not present in supplied paper blocks"})
        for group_name, entities in normalized.get("entities", {}).items():
            for index, entity in enumerate(entities):
                prune(entity, f"/entities/{group_name}/{index}")
                link = entity.get("sample_link")
                if isinstance(link, dict):
                    prune(link, f"/entities/{group_name}/{index}/sample_link")
                    if link.get("status") == "linked" and not link.get("sample_temp_id"):
                        link["status"] = "uncertain"
                        link["sample_temp_id"] = None
                        repairs.append({"path": f"/entities/{group_name}/{index}/sample_link", "action": "downgraded linked relation without sample ID to uncertain"})
                    elif link.get("status") != "linked":
                        link["sample_temp_id"] = None
                        repairs.append({"path": f"/entities/{group_name}/{index}/sample_link/sample_temp_id", "action": "cleared sample ID from non-linked relation"})
        for collection in ("relations", "tasks", "unresolved"):
            for index, item in enumerate(normalized.get(collection, [])):
                prune(item, f"/{collection}/{index}")
    metadata = {"provider": response.provider, "model": response.model, "usage": response.usage, "structural_repairs": repairs}
    (stem.with_suffix(".meta.json")).write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if response.parsed_json is None:
        raise ValueError("Model response is not a JSON object")
    original_path = stem.with_suffix(".json")
    original_path.write_text(json.dumps(response.parsed_json, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    normalized_path = directory / f"model_attempt_{attempt:02d}.normalized.json"
    normalized_path.write_text(json.dumps(normalized, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return normalized_path


def _generate_with_validation(
    provider: LLMProvider,
    prompt_path: Path,
    schema: dict[str, Any],
    response_key: str,
    output_dir: Path,
    validator: Callable[[Path], Any],
    max_attempts: int,
    table_contracts: dict[str, Any] | None = None,
    allowed_owner_ids: set[str] | None = None,
    claim_request: dict[str, Any] | None = None,
    call_id: str | None = None,
) -> Any:
    base_prompt = prompt_path.read_text(encoding="utf-8")
    skill_core_match = re.search(
        r"<project_skill_core>.*?</project_skill_core>", base_prompt, flags=re.S,
    )
    skill_core_prefix = skill_core_match.group(0) + "\n\n" if skill_core_match else ""
    feedback = ""
    repair_context: tuple[dict[str, Any], int] | None = None
    last_error: Exception | None = None
    attempts_log = output_dir / "attempts.jsonl"
    output_dir.mkdir(parents=True, exist_ok=True)
    existing_numbers = [
        int(match.group(1)) for path in output_dir.glob("model_attempt_*.meta.json")
        if (match := re.search(r"model_attempt_(\d+)", path.name))
    ]
    if attempts_log.is_file():
        for line in attempts_log.read_text(encoding="utf-8").splitlines():
            try:
                logged_attempt = json.loads(line).get("attempt")
            except json.JSONDecodeError:
                continue
            if isinstance(logged_attempt, int):
                existing_numbers.append(logged_attempt)
    first_attempt = max(existing_numbers, default=0) + 1
    for offset in range(max_attempts):
        attempt = first_attempt + offset
        repair_schema = {
            "type": "object", "additionalProperties": False, "required": ["record_index", "record"],
            "properties": {"record_index": {"type": "integer"}, "record": {"type": "object"}},
        }
        request = GenerationRequest(
            prompt=base_prompt + feedback,
            response_schema=repair_schema if repair_context else schema,
            metadata={"response_key": response_key, "attempt": attempt, "call_id": call_id,
                      "usage_kind": "text", "usage_log_path": str(output_dir / "api_usage.jsonl")},
        )
        try:
            response = provider.generate_json(request)
            if claim_request is not None and response.parsed_json is not None:
                claim_payload, envelope_repairs = ensure_sparse_claim_envelope(
                    response.parsed_json, claim_request,
                )
                if "claims" in claim_payload:
                    projected, claim_repairs = project_sparse_claim_response(claim_payload, claim_request)
                    response = GenerationResponse(
                        raw_text=response.raw_text, parsed_json=projected,
                        provider=response.provider, model=response.model,
                        usage={**response.usage, "claim_protocol_repairs": [*envelope_repairs, *claim_repairs]},
                    )
            if repair_context is not None:
                candidate, expected_index = repair_context
                patch = response.parsed_json or {}
                if patch.get("record_index") != expected_index or not isinstance(patch.get("record"), dict):
                    raise ValueError(f"Local repair must return record_index={expected_index} and one replacement record")
                candidate["records"][expected_index] = patch["record"]
                response = GenerationResponse(
                    raw_text=response.raw_text, parsed_json=candidate, provider=response.provider,
                    model=response.model, usage=response.usage,
                )
            allowed_evidence_ids = set(re.findall(r"EV-[0-9a-fA-F]+", base_prompt)) if response_key == "T00" else None
            path = _save_attempt(
                output_dir,
                attempt,
                response,
                table_contracts,
                allowed_evidence_ids,
                allowed_owner_ids,
                (claim_request or {}).get("evidence_blocks") if claim_request else None,
            )
            validated = validator(path)
            with attempts_log.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({"attempt": attempt, "outcome": "valid", "provider": response.provider, "model": response.model, "usage": response.usage}, ensure_ascii=False) + "\n")
            return validated
        except Exception as exc:
            last_error = exc
            with attempts_log.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({"attempt": attempt, "outcome": "retry" if offset + 1 < max_attempts else "failed", "error_type": type(exc).__name__, "error": str(exc), "usage": getattr(exc, "usage", None), "response_model": getattr(exc, "response_model", None)}, ensure_ascii=False) + "\n")
            candidate_path = output_dir / f"model_attempt_{attempt:02d}.normalized.json"
            match = re.search(r"/records/(\d+)", str(exc))
            if offset + 1 < max_attempts and candidate_path.is_file() and match:
                candidate = _load(candidate_path)
                record_index = int(match.group(1))
                if record_index < len(candidate.get("records", [])):
                    repair_context = (candidate, record_index)
                    table = candidate["records"][record_index].get("target_table")
                    contract = (table_contracts or {}).get(table, {})
                    base_prompt = (
                        skill_core_prefix +
                        "# 局部记录修复 / LOCAL RECORD REPAIR\n"
                        "只修复下面给出的这一条记录，保留已经正确的字段和证据ID，禁止编造值。"
                        "只返回{record_index,record}。\n错误信息:" + str(exc)[:4000] +
                        "\n记录索引:" + str(record_index) +
                        "\n原记录:" + json.dumps(candidate["records"][record_index], ensure_ascii=False, separators=(",", ":")) +
                        "\n表契约:" + json.dumps(contract, ensure_ascii=False, separators=(",", ":"))
                    )
                    feedback = ""
                    continue
            if claim_request is not None:
                status_code = getattr(exc, "status_code", None)
                error_text = str(exc).lower()
                transient = (
                    isinstance(exc, (TimeoutError, ConnectionError))
                    or (isinstance(status_code, int) and (status_code in {408, 409, 429} or status_code >= 500))
                    or any(marker in error_text for marker in (
                        "model returned empty content", "timed out", "timeout",
                        "temporarily unavailable", "connection reset",
                    ))
                )
                if transient and offset + 1 < max_attempts:
                    feedback = (
                        "\n\n# 瞬时调用失败重试 / RETRY AFTER TRANSIENT FAILURE\n"
                        f"上次模型调用未得到有效响应：{type(exc).__name__}: {exc}。"
                        "请重新处理同一任务并返回完整 JSON。\n"
                    )
                    continue
                raise RuntimeError(f"Candidate validation failed after local normalization; no whole-task retry: {last_error}") from last_error
            feedback = (
                "\n\n# 校验修复请求 / VALIDATION REPAIR REQUEST\n\n"
                f"上一次响应未通过校验：{type(exc).__name__}: {exc}。"
                "请返回完整且修正后的紧凑JSON对象，禁止编造缺失的科学数值。\n"
            )
    raise RuntimeError(f"Generation failed after {max_attempts} attempts: {last_error}") from last_error


def _run_source_quality_gate(source_dir: Path, run_dir: Path) -> dict[str, Any]:
    """Run the non-destructive parser/evidence gate before any LLM task."""
    quality = inspect_paper_source(source_dir.name, source_dir, run_dir)
    write_quality_outputs(quality, run_dir)
    if (quality.get("quality_gate") or {}).get("status") == "blocked":
        raise RuntimeError("source quality gate blocked this paper; inspect source_quality_gate.json")
    return quality


@exclusive_run
def run_paper_workflow(
    source_dir: Path,
    run_dir: Path,
    provider: LLMProvider,
    *,
    max_attempts: int = 2,
    stage_callback: Callable[[Path], Any] | None = None,
    resume: bool = False,
    max_workers: int = 4,
    vision_provider: LLMProvider | None = None,
    vision_evidence_ids: list[str] | None = None,
    vision_limit: int | None = None,
    paper_map_provider: LLMProvider | None = None,
    figure_link_overrides: Path | None = None,
    only_task_ids: set[str] | None = None,
    engine: str = "native",
    pause_after_plan: bool = False,
    task_name: str | None = None,
) -> WorkflowResult:
    run_dir = run_dir.resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    project_root = resource_root()
    _verify_contract_lock(project_root)
    _verify_prompt_schema_freeze(project_root)
    if engine not in {"native", "langgraph"} or (pause_after_plan and engine != "langgraph"):
        raise ValueError("Select the LangGraph engine for a planned interruption")
    if engine == "langgraph":
        from .run_control import require_langgraph
        require_langgraph()
    binding = bind_run(source_dir, run_dir, project_root, resume=resume, engine=engine,
                       providers=[provider, paper_map_provider or provider, vision_provider],
                       options={"vision_ids": sorted(vision_evidence_ids or []), "vision_limit": vision_limit,
                                "figure_overrides": hashlib.sha256(figure_link_overrides.read_bytes()).hexdigest() if figure_link_overrides else None,
                                "staging": stage_callback is not None, "selected_tasks": sorted(only_task_ids or [])})
    recovering = resume and (run_dir / "workflow_state.json").exists()
    state = StateStore(run_dir, resume=resume)
    use_skill_core = any(
        getattr(item, "provider_name", None) == "deepseek"
        for item in (provider, paper_map_provider)
        if item is not None
    )
    if use_skill_core:
        _, active_skill = load_model_core(project_root)
        skill_manifest_path = run_dir / "skill_core_manifest.json"
        if skill_manifest_path.is_file():
            previous_skill = _load(skill_manifest_path)
            if previous_skill != active_skill:
                raise RuntimeError("The project Skill core changed; start a new run directory instead of mixing prompts on resume")
        elif resume and (run_dir / "paper_map.json").is_file():
            raise RuntimeError("This run has no Skill core manifest; start a new run directory for Skill-enabled DeepSeek prompts")
        else:
            skill_manifest_path.write_text(
                json.dumps(active_skill, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
            )
    session_id = uuid.uuid4().hex

    def prepare_corpus():
        # A resumed run may be recovering from a prior failed Paper Map attempt
        # before paper_map.json existed.  Clear that stale run-level error now;
        # task-level failures remain recorded in task_failures below.
        if state.state.get("error") is not None and not (resume and (run_dir / "paper_map.json").is_file()):
            state.state["error"] = None
            state.persist()
        if not (resume and (run_dir / "paper_map.json").is_file()):
            state.transition("INGESTING")
            ingest_paper(
                source_dir.resolve(), run_dir,
                figure_link_overrides=figure_link_overrides,
            )
            state.state["paper_id"] = _load(run_dir / "run_manifest.json")["paper_id"]
            state.persist()
        else:
            state.state["error"] = None
            state.persist()
            state.transition("TASKS_PENDING", resumed_from="paper_map.json")
        if not (run_dir / "source_quality_gate.json").is_file():
            quality = _run_source_quality_gate(source_dir.resolve(), run_dir)
        else:
            quality = _load(run_dir / "source_quality_gate.json")
            if (quality.get("quality_gate") or {}).get("status") == "blocked":
                raise RuntimeError("source quality gate blocked this paper; inspect source_quality_gate.json")
        state.state["source_quality_gate"] = {
            "status": (quality.get("quality_gate") or {}).get("status"),
            "source_fidelity": (quality.get("quality_gate") or {}).get("source_fidelity"),
            "report": str(run_dir / "source_quality_gate.json"),
        }
        state.persist()
        if vision_provider is not None:
            vision_manifest_path = run_dir / "vision" / "vision_manifest.json"
            vision_needed = not vision_manifest_path.is_file()
            if vision_manifest_path.is_file():
                previous_vision = _load(vision_manifest_path)
                vision_needed = int(previous_vision.get("failed", 0)) > 0
            if vision_needed:
                state.transition("VISION_ENRICHING")
                with measure_activity(run_dir, "agent", "vision", session_id):
                    vision_summary = enrich_figure_blocks(
                        run_dir, vision_provider, evidence_ids=vision_evidence_ids, limit=vision_limit,
                    )
                state.state["vision_enrichment"] = {
                    key: vision_summary.get(key)
                    for key in ("requested", "succeeded", "partial", "failed", "provider", "model")
                }
                state.persist()

    def plan_paper():
        if not (resume and (run_dir / "paper_map.json").is_file()):
            state.transition("PAPER_MAP_PENDING")
            _, map_prompt = prepare_paper_map(run_dir, include_skill_core=use_skill_core)
            map_schema = _load(resource_root() / "contracts" / "runtime" / "paper_map.schema.json")
            state.transition("PAPER_MAP_VALIDATING")
            try:
                _generate_with_validation(
                    paper_map_provider or provider, map_prompt, map_schema, "T00", run_dir / "model" / "T00",
                    lambda path: validate_and_publish_paper_map(path, run_dir), max_attempts,
                )
            except Exception as exc:
                # Paper Map is routing metadata.  A malformed model response
                # must not discard all downstream extraction work.  Build a
                # conservative, contract-valid local route and preserve the
                # original model failure for audit.
                fallback = build_deterministic_paper_map(run_dir)
                fallback_reason = f"model Paper Map failed: {type(exc).__name__}: {exc}"
                fallback_path = run_dir / "model" / "T00" / "deterministic_fallback.json"
                fallback_path.parent.mkdir(parents=True, exist_ok=True)
                fallback_path.write_text(json.dumps(fallback, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                validate_and_publish_paper_map(fallback_path, run_dir)
                (run_dir / "paper_map_fallback.json").write_text(json.dumps({
                    "used": True, "source": str(fallback_path),
                    "reason": fallback_reason,
                }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        paper_map = _load(run_dir / "paper_map.json")
        paper_map = build_execution_map(run_dir, paper_map)
        paper_map = _verify_execution_plan(run_dir)
        state.state["execution_plan"] = {
            "path": str(run_dir / "canonical_execution_plan.json"),
            "sha256": paper_map["plan_sha256"],
        }
        state.state["planned_task_ids"] = [task["task_id"] for task in paper_map["tasks"]
                                           if task["task_type"] != "literature_scope" and task["status"] != "blocked_by_ambiguity"
                                           and (only_task_ids is None or task["task_id"] in only_task_ids)]
        state.persist()

    def extract_tasks():
        paper_map = _verify_execution_plan(run_dir)
        all_runnable = [task for task in paper_map["tasks"] if task["task_type"] != "literature_scope" and task["status"] != "blocked_by_ambiguity"]
        if only_task_ids is not None:
            available_task_ids = {task["task_id"] for task in all_runnable}
            unknown_task_ids = only_task_ids - available_task_ids
            if unknown_task_ids:
                raise ValueError(f"Requested task IDs are not runnable in this paper: {sorted(unknown_task_ids)}")
            runnable = [task for task in all_runnable if task["task_id"] in only_task_ids]
        else:
            runnable = all_runnable
        task_ids = [task["task_id"] for task in runnable]
        state.transition("TASKS_PENDING", planned_task_ids=task_ids)
        selected_ids = set(task_ids)
        any_review = any(
            info.get("publication_ready") is False
            for task_id, info in (state.state.get("tasks") or {}).items()
            if task_id not in selected_ids
        )
        previous_failures = state.state.get("task_failures") or {}
        task_failures: dict[str, dict[str, str]] = {
            task_id: error for task_id, error in previous_failures.items()
            if task_id not in selected_ids
        }
        result_schema = _load(resource_root() / "contracts" / "runtime" / "sparse_claim_result.schema.json")
        pending: list[tuple[dict[str, Any], Path, Path, dict[str, Any]]] = []
        for task in runnable:
            task_id = task["task_id"]
            task_dir = run_dir / "tasks" / f"{task_id}_{task['task_type']}"
            if resume and (task_dir / "result.json").is_file() and (task_dir / "validation.json").is_file() and _load(task_dir / "validation.json").get("valid"):
                report = _load(task_dir / "validation.json")
                any_review = any_review or not report["publication_ready"]
                state.task(task_id, status="VALID", publication_ready=report["publication_ready"], resumed=True)
                continue
            _, prompt_path = build_task(run_dir, task_id, include_skill_core=use_skill_core)
            task_request = _load(task_dir / "request.json")
            state.task(task_id, status="EXTRACTING")
            pending.append((task, task_dir, prompt_path, task_request))

        def execute(item: tuple[dict[str, Any], Path, Path, dict[str, Any]]) -> tuple[str, Path]:
            task, task_dir, prompt_path, task_request = item
            task_id = task["task_id"]
            call_id = uuid.uuid4().hex
            record_message(run_dir, sender="coordinator", recipient=task_id, kind="task_assignment",
                           call_id=call_id, evidence_ids=[b["evidence_id"] for b in task_request["evidence_blocks"]],
                           payload={"task_type": task["task_type"], "entity_ids": task_request["entity_ids"],
                                    "target_tables": task_request["target_tables"],
                                    "request_path": (task_dir / "request.json").relative_to(run_dir).as_posix()})
            try:
                result_path, report_path, _ = _generate_with_validation(
                    provider, prompt_path, result_schema, task_id, run_dir / "model" / task_id,
                    lambda path, current=task_id: validate_and_publish_task_result(path, run_dir, current),
                    max_attempts, task_request["table_contracts"], set(task_request["entity_ids"]), task_request,
                    call_id=call_id,
                )
            except Exception as exc:
                record_message(run_dir, sender=task_id, recipient="coordinator", kind="task_failure",
                               call_id=call_id, payload={"error_type": type(exc).__name__})
                raise
            record_message(run_dir, sender=task_id, recipient="coordinator", kind="task_result",
                           call_id=call_id, payload={"result_path": result_path.relative_to(run_dir).as_posix(),
                                                    "validation_path": report_path.relative_to(run_dir).as_posix()})
            return task_id, report_path

        if pending:
            provider_limit = getattr(provider, "max_concurrency", None)
            workers = max(1, min(max_workers, len(pending), provider_limit or len(pending)))
            state.transition("EXTRACTING_PARALLEL", active_task_id=None, worker_count=workers)
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="extract") as pool:
                futures = {pool.submit(execute, item): item[0]["task_id"] for item in pending}
                for future in as_completed(futures):
                    task_id = futures[future]
                    try:
                        completed_task_id, report_path = future.result()
                        report = _load(report_path)
                        any_review = any_review or not report["publication_ready"]
                        state.task(completed_task_id, status="VALID", publication_ready=report["publication_ready"], validation=str(report_path))
                    except Exception as exc:
                        # A failed task must not discard other completed tasks.
                        # The paper remains review-only and can be resumed at
                        # task granularity.
                        task_failures[task_id] = {"type": type(exc).__name__, "message": str(exc)}
                        any_review = True
                        state.task(task_id, status="FAILED", retryable=True, error=task_failures[task_id])
        state.state["task_failures"] = task_failures
        state.persist()
        state.state["requires_task_review"] = any_review
        state.persist()

    def finalize():
        paper_map = _verify_execution_plan(run_dir)
        task_failures = state.state.get("task_failures") or {}
        any_review = bool(state.state.get("requires_task_review"))
        state.transition("COVERAGE_CHECKING", active_task_id=None)
        coverage = build_quantitative_coverage_report(run_dir)
        state.state["quantitative_coverage"] = {
            key: coverage[key] for key in ("candidate_mention_count", "covered_count", "uncovered_count", "coverage_rate")
        }
        reconciliation = reconcile_candidate_records(run_dir)
        state.state["candidate_reconciliation"] = reconciliation["summary"]
        state.persist()
        exported_tables = export_run_tables(run_dir, render_html=False)
        state.state["table_export"] = str(exported_tables)
        state.persist()
        any_review = any_review or coverage["uncovered_count"] > 0
        staged = False
        if stage_callback is not None and list((run_dir / "tasks").glob("*/result.json")):
            state.transition("STAGING")
            staging_result = stage_callback(run_dir)
            staged = True
            state.state["staging_result"] = staging_result
            state.state["staged"] = True
            state.persist()
        final = "NEEDS_REVIEW" if any_review or task_failures or paper_map["unresolved"] else "COMPLETED"
        state.transition(final, active_task_id=None, finished_at=StateStore.now(), error=None)

    stages = {"prepare_corpus": prepare_corpus, "plan_paper": plan_paper,
              "extract_tasks": extract_tasks, "finalize": finalize}
    stages = tracked_stages(run_dir, stages, session_id)
    if (engine == "langgraph" and recovering and state.state.get("status") in {"COMPLETED", "NEEDS_REVIEW"}
            and not state.state.get("task_failures")
            and run_graph(run_dir, binding["run_id"], stages, True, False, retry_failed=False, inspect_only=True) == []):
        tables = run_dir / "35_tables.json"
        if not tables.exists():
            export_run_tables(run_dir)
        elif not tables.with_suffix(".html").exists():
            render_35_tables_html(_load(tables), tables.with_suffix(".html"))
        if not (run_dir / "run_report.json").exists():
            save_report(run_dir)
        return WorkflowResult(state.state["status"], run_dir, state.state.get("planned_task_ids", []),
                              state.state.get("staged", False))
    state.state.update(run_id=binding["run_id"], engine=engine,
                       task_name=task_name or state.state.get("task_name") or "单篇文献数据挖掘",
                       resume_count=state.state.get("resume_count", 0) + int(recovering))
    state.persist()
    try:
        with measure_activity(run_dir, "session", "resume" if recovering else "start", session_id) as session:
            if engine == "langgraph":
                next_nodes = run_graph(run_dir, binding["run_id"], stages, resume, pause_after_plan,
                                       retry_failed=bool(state.state.get("task_failures")))
                state.state["next_nodes"] = next_nodes
                if next_nodes:
                    state.transition("PAUSED")
                else:
                    state.persist()
            else:
                for action in stages.values():
                    action()
            session["status"] = state.state["status"]
        return WorkflowResult(state.state["status"], run_dir, state.state.get("planned_task_ids", []),
                              state.state.get("staged", False))
    except Exception as exc:
        state.transition("FAILED", error={"type": type(exc).__name__, "message": str(exc)})
        raise
    finally:
        save_report(run_dir)
        tables = run_dir / "35_tables.json"
        if tables.is_file() and state.state["status"] in {"COMPLETED", "NEEDS_REVIEW"}:
            render_35_tables_html(_load(tables), tables.with_suffix(".html"))
