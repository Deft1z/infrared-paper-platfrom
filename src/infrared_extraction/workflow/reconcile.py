"""Paper-level candidate reconciliation and publication provenance gates.

Task calls are intentionally independent, but the candidate library is not:
cross-task foreign keys and source state must be checked after all task results
are available. This deterministic post-pass keeps missing-parent records as
reviewable candidates and never invents a master row.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from infrared_extraction.extraction.p0_guardrails import (
    classify_source_state,
    publication_blocked,
)


MASTER_TABLES = {
    "material": "material.Sample_Master",
    "device": "device.Device_Master",
}
SYSTEM_TABLES = {
    "material.Literature_Meta",
    "device.Literature_Meta",
    "material.Quality_Tag_Provenance",
    "device.Quality_Tag_Provenance",
}
TASK_RESULT_DIR_RE = re.compile(r"^(?P<task_id>T[^_]+)_")


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _evidence_text(block: dict[str, Any]) -> str:
    rows = block.get("table_rows") or []
    return f"{block.get('text', '')}\n" + "\n".join(" | ".join(str(cell) for cell in row) for row in rows)


def _scope_to_record_state(scope: Any) -> str:
    value = str(scope or "uncertain").lower()
    return {
        "original_experiment": "original_experiment",
        "review_or_background": "review_background",
        "mixed": "uncertain",
    }.get(value, "uncertain")


def _paper_map_source_state(paper_map: dict[str, Any]) -> str:
    state = str(paper_map.get("source_state") or "").strip().lower()
    if state in {"original_experiment", "review_background", "cited_literature", "simulation", "design_target", "uncertain"}:
        return state
    return _scope_to_record_state(paper_map.get("scope"))


def _entity_index(paper_map: dict[str, Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for entity_type, group in (("sample", "samples"), ("device", "devices")):
        for entity in paper_map.get("entities", {}).get(group, []):
            result[str(entity.get("temp_id"))] = {**entity, "entity_type": entity_type}
    return result


def _field_evidence(record: dict[str, Any], evidence_by_id: dict[str, dict[str, Any]], field_value: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    ids: list[str] = []
    if field_value:
        ids.extend(str(item) for item in field_value.get("evidence_ids") or [])
    else:
        ids.extend(str(item) for item in record.get("applicability_evidence_ids") or [])
        for value in (record.get("fields") or {}).values():
            if isinstance(value, dict):
                ids.extend(str(item) for item in value.get("evidence_ids") or [])
    return [evidence_by_id[item] for item in dict.fromkeys(ids) if item in evidence_by_id]


def _record_source_metadata(
    record: dict[str, Any],
    paper_map: dict[str, Any],
    evidence_by_id: dict[str, dict[str, Any]],
    entities: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    entity = entities.get(str(record.get("owner_entity_id") or ""), {})
    entity_state = str(entity.get("source_state") or "").strip().lower()
    field_states: list[tuple[str, str, str]] = []
    for field_name, field_value in (record.get("fields") or {}).items():
        if not isinstance(field_value, dict) or field_value.get("status") == "not_reported":
            continue
        claim_state = str(field_value.get("source_state") or "").strip().lower()
        effective_value = dict(field_value)
        if entity_state and claim_state and entity_state != claim_state:
            effective_value["source_state"] = "uncertain"
            effective_value["source_state_reason"] = f"entity source_state={entity_state} conflicts with claim source_state={claim_state}"
        else:
            effective_value.setdefault("source_state", entity_state or None)
            effective_value.setdefault("source_state_reason", entity.get("source_state_reason"))
        state, reason = classify_source_state(
            paper_map.get("scope"),
            _field_evidence(record, evidence_by_id, field_value),
            effective_value,
        )
        field_value["source_state"] = state
        field_value["source_state_reason"] = reason
        field_states.append((field_name, state, reason))
    if not field_states:
        evidence = _field_evidence(record, evidence_by_id)
        if entity_state:
            state, reason = entity_state, str(entity.get("source_state_reason") or "entity-level Paper Map source classification")
        else:
            state, reason = classify_source_state(paper_map.get("scope"), evidence)
        if not evidence and paper_map.get("source_state"):
            state = entity_state or _paper_map_source_state(paper_map)
            reason = f"entity/paper source_state={state} propagated to record without field-level evidence"
    else:
        states = {item[1] for item in field_states}
        if len(states) == 1:
            state = next(iter(states))
            reason = field_states[0][2]
        else:
            state = "uncertain"
            reason = "record contains claims with different or incompatible source states"
    evidence_ids = sorted({
        evidence_id
        for field_value in (record.get("fields") or {}).values()
        if isinstance(field_value, dict)
        for evidence_id in field_value.get("evidence_ids") or []
    } | set(record.get("applicability_evidence_ids") or []))
    return {
        "source_scope": paper_map.get("scope", "uncertain"),
        "paper_map_source_state": _paper_map_source_state(paper_map),
        "entity_source_state": entity_state or "uncertain",
        "entity_object_type": entity.get("object_type", "other"),
        "entity_inclusion_status": entity.get("inclusion_status", "unresolved"),
        "source_state": state,
        "source_state_reason": reason,
        "source_evidence_ids": evidence_ids,
        "publish_as_experimental": not publication_blocked(state),
        "publication_blocked": publication_blocked(state),
        "field_source_states": {
            name: {"source_state": field_state, "reason": field_reason}
            for name, field_state, field_reason in field_states
        },
    }


def _unresolved_for_record(record: dict[str, Any], reason: str) -> list[dict[str, Any]]:
    unresolved: list[dict[str, Any]] = []
    for field_name, value in (record.get("fields") or {}).items():
        if not isinstance(value, dict) or value.get("status") not in {"asserted", "uncertain", "conflict"}:
            continue
        unresolved.append({
            "issue_id": f"RECON-U{len(unresolved) + 1:04d}",
            "kind": "entity_assignment",
            "description": f"{reason}; original_field={field_name}",
            "raw_value": value.get("raw_value"),
            "raw_unit": value.get("raw_unit"),
            "evidence_ids": list(value.get("evidence_ids") or []),
            "owner_entity_id": record.get("owner_entity_id"),
            "suggested_table": record.get("target_table"),
            "suggested_field": field_name,
        })
    return unresolved


def _cross_task_foreign_key_issues(
    records: list[dict[str, Any]], entities: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Check candidate master/child/link references after every task completes.

    Missing parents do not discard a source-supported candidate. They attach a
    review issue and keep the row out of final publication until reconciliation.
    """
    master_rows: dict[str, set[str]] = {table: set() for table in MASTER_TABLES.values()}
    for item in records:
        record = item["record"]
        table = str(record.get("target_table") or "")
        if table in master_rows:
            master_rows[table].add(str(record.get("owner_entity_id") or ""))

    all_issues: list[dict[str, Any]] = []
    for item in records:
        record = item["record"]
        table = str(record.get("target_table") or "")
        domain = table.split(".", 1)[0] if "." in table else ""
        owner = str(record.get("owner_entity_id") or "")
        entity = entities.get(owner, {})
        master_table = MASTER_TABLES.get(domain)
        issues: list[dict[str, str]] = []
        if master_table and table != master_table and owner not in master_rows.get(master_table, set()):
            issues.append({
                "code": "PARENT_MASTER_ROW_MISSING",
                "description": f"{table} candidate has no cross-task {master_table} candidate for owner {owner}",
            })
        if table == "device.Device_Master":
            link = entity.get("sample_link") or {}
            linked_sample = str(link.get("sample_temp_id") or "")
            if link.get("status") != "linked" or not linked_sample:
                issues.append({
                    "code": "DEVICE_SAMPLE_LINK_UNRESOLVED",
                    "description": f"Device {owner} has no evidence-backed linked material sample for the Device_Master.Sample_ID foreign key",
                })
            elif linked_sample not in entities or entities[linked_sample].get("entity_type") != "sample":
                issues.append({
                    "code": "LINKED_SAMPLE_ENTITY_MISSING",
                    "description": f"Device {owner} links to a sample absent from the canonical Paper Map",
                })
            elif linked_sample not in master_rows[MASTER_TABLES["material"]]:
                issues.append({
                    "code": "LINKED_SAMPLE_MASTER_ROW_MISSING",
                    "description": f"Device {owner} links to {linked_sample}, but that sample has no material.Sample_Master candidate from any task",
                })
        metadata = item.setdefault("metadata", {})
        metadata["cross_task_fk_status"] = "needs_review" if issues else "verified"
        metadata["cross_task_fk_issues"] = issues
        for issue in issues:
            all_issues.append({
                "issue_id": f"FK-{len(all_issues) + 1:04d}",
                "kind": "entity_assignment",
                "description": issue["description"],
                "raw_value": None,
                "raw_unit": None,
                "evidence_ids": list(dict.fromkeys(
                    list(record.get("applicability_evidence_ids") or [])
                    + list((entity.get("sample_link") or {}).get("evidence_ids") or [])
                )),
                "owner_entity_id": owner,
                "suggested_table": table,
                "suggested_field": "Sample_ID" if table == "device.Device_Master" else None,
                "cross_task_fk_code": issue["code"],
            })
    return all_issues


def reconcile_candidate_records(run_dir: Path) -> dict[str, Any]:
    """Reconcile task candidates and persist a run-level candidate manifest."""
    run_dir = run_dir.resolve()
    paper_map = _load(run_dir / "paper_map.json")
    blocks = [
        json.loads(line)
        for line in (run_dir / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    evidence_by_id = {str(block["evidence_id"]): block for block in blocks}
    entities = _entity_index(paper_map)
    records: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    task_validation: dict[str, dict[str, Any]] = {}
    for result_path in sorted((run_dir / "tasks").glob("*/result.json")):
        result = _load(result_path)
        # Re-apply the current normalizer when reconciling an older/resumed
        # run.  This keeps the final candidate manifest safe even if the task
        # result predates the latest P0 code; the original task result is not
        # overwritten.
        request_path = result_path.parent / "request.json"
        if request_path.is_file():
            request = _load(request_path)
            from infrared_extraction.workflow.runner import normalize_model_result
            result, _ = normalize_model_result(
                result,
                request.get("table_contracts") or {},
                request.get("evidence_blocks") or [],
            )
        task_id = str(result.get("task_id") or result_path.parent.name.split("_", 1)[0])
        validation_path = result_path.parent / "validation.json"
        task_validation[task_id] = _load(validation_path) if validation_path.is_file() else {}
        unresolved.extend(result.get("unresolved") or [])
        for record in result.get("records") or []:
            owner = str(record.get("owner_entity_id") or "")
            qualified = str(record.get("target_table") or "")
            domain = qualified.split(".", 1)[0] if "." in qualified else ""
            expected_type = "sample" if domain == "material" else "device" if domain == "device" else None
            if expected_type and (owner not in entities or entities[owner].get("entity_type") != expected_type):
                unresolved.extend(_unresolved_for_record(record, "child/master owner is absent from the canonical Paper Map or has the wrong entity type"))
                continue
            metadata = _record_source_metadata(record, paper_map, evidence_by_id, entities)
            metadata.update({
                "source_task": task_id,
                "record_temp_id": record.get("record_temp_id"),
                "task_publication_ready": bool(task_validation[task_id].get("publication_ready")),
            })
            records.append({"source_task": task_id, "record": record, "metadata": metadata})

    # Cross-task FK checks run only after all successful task outputs are in.
    # Missing parent rows stay as reviewable candidates; reconciliation never
    # fabricates a master row just to make the reference appear valid.
    fk_issues = _cross_task_foreign_key_issues(records, entities)
    unresolved.extend(fk_issues)

    # Give every unresolved item a clear non-publishable provenance marker in
    # the run-level queue without changing the strict task-result schema.
    for item in unresolved:
        evidence = [
            evidence_by_id[evidence_id]
            for evidence_id in item.get("evidence_ids") or []
            if evidence_id in evidence_by_id
        ]
        owner = entities.get(str(item.get("owner_entity_id") or ""), {})
        declared = item.get("source_state") or owner.get("source_state")
        inferred_state, inferred_reason = classify_source_state(
            paper_map.get("scope"), evidence,
            {
                "source_state": declared,
                "source_state_reason": item.get("source_state_reason") or owner.get("source_state_reason"),
            },
        )
        item.setdefault("source_scope", paper_map.get("scope", "uncertain"))
        item.setdefault("paper_map_source_state", _paper_map_source_state(paper_map))
        item.setdefault("source_state", inferred_state)
        item.setdefault("source_state_reason", inferred_reason)
        item.setdefault("publication_blocked", True)

    payload = {
        "schema_version": "1.0",
        "paper_id": paper_map.get("paper_id"),
        "source_scope": paper_map.get("scope", "uncertain"),
        "policy": {
            "numeric_and_dimension_gate": "hard",
            "foreign_key_policy": "cross_task_check_keep_candidate_mark_unresolved_no_synthetic_master",
            "non_experimental_publication": "blocked",
        },
        "records": records,
        "unresolved": unresolved,
        "summary": {
            "task_record_count": sum(1 for item in records if item["source_task"] != "RECONCILIATION"),
            "synthetic_master_count": 0,
            "synthetic_master_entities": [],
            "cross_task_fk_issue_count": len(fk_issues),
            "unresolved_count": len(unresolved),
            "non_experimental_record_count": sum(1 for item in records if item["metadata"].get("publication_blocked")),
        },
    }
    _write(run_dir / "candidate_reconciliation.json", payload)
    _write(run_dir / "unresolved_reconciliation.json", {
        "paper_id": paper_map.get("paper_id"),
        "items": unresolved,
        "count": len(unresolved),
    })
    return payload
