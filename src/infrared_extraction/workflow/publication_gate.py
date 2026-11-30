"""Final-only business completeness and cross-task FK audit.

Candidate extraction is intentionally permissive. This gate writes an audit
report; it never publishes rows or rejects candidates from staging.
"""

from __future__ import annotations

import json
import argparse
from pathlib import Path

from infrared_extraction.paths import resource_root
from typing import Any


GENERATED_FIELDS = {"Record_ID", "LIT_ID", "Sample_ID", "Device_ID"}
ALLOWED_SOURCE_STATES = {"original_experiment"}
DETECTOR_TYPES = {"detector", "detector_array"}
SAMPLE_MASTER_TYPES = {"material_sample", "epitaxial_layer", "substrate"}


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _entity_index(paper_map: dict[str, Any]) -> dict[str, dict[str, Any]]:
    entities: dict[str, dict[str, Any]] = {}
    for entity_type, key in (("sample", "samples"), ("device", "devices")):
        for item in paper_map.get("entities", {}).get(key, []):
            entities[str(item.get("temp_id"))] = {**item, "entity_type": entity_type}
    return entities


def _business_required_fields(schema: dict[str, Any]) -> set[str]:
    # x-spec-required is the explicit database NOT NULL marker. Workflow IDs
    # are generated during a future publication promotion.
    return {
        name for name, spec in (schema.get("properties") or {}).items()
        if spec.get("x-spec-required") is True and name not in GENERATED_FIELDS
    }


def audit_publication_gate(run_dir: Path, project_root: Path | None = None) -> dict[str, Any]:
    """Write a record-by-record report for final publication review."""
    run_dir = run_dir.resolve()
    root = (project_root or resource_root()).resolve()
    paper_map = _load(run_dir / "paper_map.json")
    reconciliation_path = run_dir / "candidate_reconciliation.json"
    from infrared_extraction.workflow.reconcile import reconcile_candidate_records

    reconcile_candidate_records(run_dir)
    reconciliation = _load(reconciliation_path)
    entities = _entity_index(paper_map)
    results: list[dict[str, Any]] = []
    total_issues = 0

    for wrapper in reconciliation.get("records", []):
        record = wrapper.get("record") or {}
        metadata = wrapper.get("metadata") or {}
        target = str(record.get("target_table") or "")
        if "." not in target:
            continue
        domain, table = target.split(".", 1)
        schema_path = root / "contracts" / "schema" / domain / f"{table}.schema.json"
        issues: list[dict[str, str]] = []
        if not schema_path.is_file():
            issues.append({"code": "UNKNOWN_TABLE_SCHEMA", "message": f"No formal schema found for {target}"})
            required: set[str] = set()
        else:
            schema = _load(schema_path)
            required = _business_required_fields(schema)

        owner_id = str(record.get("owner_entity_id") or "")
        entity = entities.get(owner_id, {})
        if entity.get("inclusion_status") != "include":
            issues.append({
                "code": "ENTITY_NOT_INCLUDED",
                "message": f"Owner entity {owner_id} has inclusion_status={entity.get('inclusion_status', 'missing')}",
            })
        if domain == "device" and table == "Device_Master" and entity.get("object_type") not in DETECTOR_TYPES:
            issues.append({
                "code": "DEVICE_MASTER_NOT_DETECTOR",
                "message": f"Device_Master owner {owner_id} has object_type={entity.get('object_type', 'missing')}; only detector/detector_array can publish as an IR device",
            })
        if domain == "material" and table == "Sample_Master" and entity.get("object_type") not in SAMPLE_MASTER_TYPES:
            issues.append({
                "code": "SAMPLE_MASTER_NOT_MATERIAL_SAMPLE",
                "message": f"Sample_Master owner {owner_id} has object_type={entity.get('object_type', 'missing')}; buffer layers and comparison/simulation objects cannot publish as sample masters",
            })

        fields = record.get("fields") or {}
        missing: list[str] = []
        for field_name in sorted(required):
            value = fields.get(field_name)
            if not isinstance(value, dict) or value.get("status") != "asserted" or value.get("normalized_value") is None:
                missing.append(field_name)
        if missing:
            issues.append({
                "code": "DATABASE_REQUIRED_FIELDS_MISSING",
                "message": "Missing asserted values for database-required fields: " + ", ".join(missing),
            })

        bad_sources = sorted({
            str(value.get("source_state") or metadata.get("source_state") or "uncertain")
            for value in fields.values()
            if isinstance(value, dict)
            and value.get("status") in {"asserted", "uncertain", "conflict"}
            and str(value.get("source_state") or metadata.get("source_state") or "uncertain") not in ALLOWED_SOURCE_STATES
        })
        if bad_sources:
            issues.append({
                "code": "CLAIM_SOURCE_NOT_PUBLISHABLE",
                "message": "Claims include non-original or uncertain source states: " + ", ".join(bad_sources),
            })

        conflicting = sorted(name for name, value in fields.items() if isinstance(value, dict) and value.get("status") == "conflict")
        uncertain = sorted(name for name, value in fields.items() if isinstance(value, dict) and value.get("status") == "uncertain")
        needs_review = sorted(
            name for name, value in fields.items()
            if isinstance(value, dict) and value.get("review_status") == "needs_review"
        )
        if conflicting:
            issues.append({"code": "CONFLICTING_CLAIMS", "message": "Conflicting field claims need resolution: " + ", ".join(conflicting)})
        if uncertain:
            issues.append({"code": "UNCERTAIN_CLAIMS", "message": "Uncertain field claims need resolution: " + ", ".join(uncertain)})
        if needs_review:
            issues.append({"code": "CLAIMS_NEED_REVIEW", "message": "Claims marked needs_review: " + ", ".join(needs_review)})

        fk_status = metadata.get("cross_task_fk_status", "unverified")
        fk_issues = metadata.get("cross_task_fk_issues") or []
        if fk_status != "verified" or fk_issues:
            issues.append({
                "code": "CROSS_TASK_FOREIGN_KEY_UNVERIFIED",
                "message": "; ".join(item.get("description", "unresolved cross-task FK") for item in fk_issues)
                or f"Cross-task FK status is {fk_status}",
            })
        if metadata.get("publication_blocked", True):
            issues.append({
                "code": "SOURCE_SCOPE_BLOCKED",
                "message": str(metadata.get("source_state_reason") or "Record is not classified as original experimental evidence"),
            })

        total_issues += len(issues)
        results.append({
            "source_task": wrapper.get("source_task"),
            "record_temp_id": record.get("record_temp_id"),
            "owner_entity_id": owner_id,
            "target_table": target,
            "required_fields": sorted(required),
            "missing_required_fields": missing,
            "cross_task_fk_status": fk_status,
            "ready": not issues,
            "publication_gate_status": "ready" if not issues else "blocked",
            "issues": issues,
        })

    report = {
        "schema_version": "1.0",
        "paper_id": paper_map.get("paper_id"),
        "purpose": "final_publication_gate_only",
        "candidate_count": len(results),
        "ready_count": sum(1 for item in results if item["ready"]),
        "blocked_count": sum(1 for item in results if not item["ready"]),
        "issue_count": total_issues,
        "ready": bool(results) and total_issues == 0,
        "records": results,
    }
    (run_dir / "publication_gate.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit final database completeness and cross-task foreign keys.")
    parser.add_argument("--run-dir", required=True, type=Path, help="Directory containing run_manifest.json and paper_map.json")
    args = parser.parse_args()
    report = audit_publication_gate(args.run_dir)
    print(json.dumps({key: report[key] for key in ("paper_id", "candidate_count", "ready_count", "blocked_count", "issue_count", "ready")}, ensure_ascii=False, indent=2))
    print(f"report={args.run_dir.resolve() / 'publication_gate.json'}")
    return 0 if report["ready"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
