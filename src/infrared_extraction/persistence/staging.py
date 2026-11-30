from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .numeric_evidence import numeric_evidence


PAPER_MAP_SOURCE_STATES = {
    "original_experiment": "original_experiment",
    "review_or_background": "review_background",
    "mixed": "uncertain",
    "uncertain": "uncertain",
}


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _canonical_hash(files: list[Path], base: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(files, key=lambda item: item.relative_to(base).as_posix()):
        digest.update(path.relative_to(base).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _value_hash(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def build_candidate_snapshot(run_dir: Path) -> dict[str, Any]:
    """Project replayable JSON artifacts into five generic staging relations."""
    run_dir = run_dir.resolve()
    manifest = _load(run_dir / "run_manifest.json")
    paper_map = _load(run_dir / "paper_map.json")
    result_files = sorted((run_dir / "tasks").glob("*/result.json"))
    if not result_files:
        raise ValueError("No validated professional task results were found")
    prompt_files = [path.parent / "prompt_manifest.json" for path in result_files]
    missing_prompts = [path for path in prompt_files if not path.is_file()]
    if missing_prompts:
        raise ValueError(f"Validated results are missing prompt provenance: {missing_prompts}")
    from infrared_extraction.workflow.reconcile import reconcile_candidate_records

    reconciliation = reconcile_candidate_records(run_dir)
    run_key = _value_hash({
        "paper_id": manifest["paper_id"],
        "source_package_sha256": manifest.get("source_package_sha256"),
        "paper_map": paper_map,
        "prompt_manifests": [_load(path) for path in prompt_files],
        "results": [_load(path) for path in result_files],
        "candidate_reconciliation": reconciliation,
    })
    prompt_bundle_hash = _canonical_hash(prompt_files, run_dir)

    entities: list[dict[str, Any]] = []
    for entity_type, key in (("sample", "samples"), ("device", "devices")):
        for item in paper_map["entities"][key]:
            link = item.get("sample_link") or {}
            entities.append({
                "entity_type": entity_type,
                "temporary_id": item["temp_id"],
                "aliases": item["aliases"],
                "description": item["description"],
                "entity_status": item["entity_status"],
                "object_type": item.get("object_type", "other"),
                "inclusion_status": item.get("inclusion_status", "unresolved"),
                "source_state": item.get("source_state", "uncertain"),
                "source_state_reason": item.get("source_state_reason"),
                "source_state_evidence_ids": item.get("source_state_evidence_ids", []),
                "linked_temporary_id": link.get("sample_temp_id"),
                "link_status": link.get("status"),
            })

    records: list[dict[str, Any]] = []
    any_review = False
    record_items = reconciliation.get("records", [])

    task_cache: dict[str, tuple[dict[str, Any], dict[str, Any], dict[str, Any]]] = {}
    contract_version = str(manifest.get("contract_version") or "unknown")
    for item_wrapper in record_items:
        item = item_wrapper["record"]
        task_id = str(item_wrapper.get("source_task") or (item_wrapper.get("metadata") or {}).get("source_task") or "")
        if task_id not in task_cache:
            if item_wrapper.get("_result") is not None:
                result = item_wrapper["_result"]
                validation = item_wrapper.get("_validation") or {}
                request = _load((run_dir / "tasks" / f"{task_id}_{result.get('task_type')}" / "request.json")) if (run_dir / "tasks" / f"{task_id}_{result.get('task_type')}" / "request.json").is_file() else {"table_contracts": {}}
            else:
                result_path = next((run_dir / "tasks").glob(f"{task_id}_*/result.json"), None)
                if result_path is not None:
                    result = _load(result_path)
                    validation_path = result_path.parent / "validation.json"
                    validation = _load(validation_path) if validation_path.is_file() else {}
                    request = _load(result_path.parent / "request.json") if (result_path.parent / "request.json").is_file() else {"table_contracts": {}}
                else:
                    result, validation, request = ({"paper_id": paper_map["paper_id"], "task_id": task_id}, {}, {"table_contracts": {}})
            task_cache[task_id] = (result, validation, request)
            contract_version = str(
                request.get("contract_versions", {}).get("business_contract")
                or contract_version
            )
        result, _validation, request = task_cache[task_id]
        metadata = item_wrapper.get("metadata") or {}
        target = item["target_table"]
        # Candidate staging is deliberately permissive. Database-required
        # fields are evaluated only by the separate publication gate.
        missing: list[str] = []
        conflicts = sorted(name for name, value in item["fields"].items() if value["status"] == "conflict")
        blocked_by_source = bool(metadata.get("publication_blocked", True))
        fk_issues = metadata.get("cross_task_fk_issues") or []
        if blocked_by_source:
            eligibility = "source_not_publishable"
        elif fk_issues or metadata.get("cross_task_fk_status") != "verified":
            eligibility = "needs_fk_review"
        elif conflicts:
            eligibility = "conflict"
        elif result.get("entity_revision_proposals") or result.get("unresolved"):
            eligibility = "needs_review"
        else:
            eligibility = "eligible_candidate"
        any_review = any_review or bool(fk_issues) or bool(conflicts) or bool(result.get("entity_revision_proposals")) or bool(result.get("unresolved"))
        fields = []
        for name, value in item["fields"].items():
            fields.append({
                **numeric_evidence(value),
                "field_name": name,
                "qualified_field_name": f"{target}.{name}",
                "field_status": value["status"],
                "raw_value": value["raw_value"],
                "raw_unit": value["raw_unit"],
                "normalized_value": value["normalized_value"],
                "normalized_unit": value["normalized_unit"],
                "confidence": value["confidence"],
                "missing_reason": value.get("missing_reason"),
                "normalization_note": value.get("normalization_note"),
                "source_state": value.get("source_state", metadata.get("source_state", "uncertain")),
                "source_state_reason": value.get("source_state_reason", metadata.get("source_state_reason")),
                "source_row_id": value.get("source_row_id"),
                "evidence_ids": value["evidence_ids"],
            })
        records.append({
            "source_task_id": result["task_id"],
            "source_record_temp_id": item["record_temp_id"],
            "owner_temporary_id": item["owner_entity_id"],
            "target_domain": target.split(".", 1)[0],
            "target_table": target.split(".", 1)[1],
            "record_status": item["record_status"],
            "eligibility_status": eligibility,
            "publication_ready": False,
            "publication_gate_status": "not_run",
            "source_scope": metadata.get("source_scope", paper_map.get("scope", "uncertain")),
            "paper_map_source_state": metadata.get(
                "paper_map_source_state",
                paper_map.get("source_state") or PAPER_MAP_SOURCE_STATES.get(paper_map.get("scope"), "uncertain"),
            ),
            "source_state": metadata.get("source_state", "uncertain"),
            "source_state_reason": metadata.get("source_state_reason"),
            "publication_blocked": blocked_by_source,
            "cross_task_fk_status": metadata.get("cross_task_fk_status", "unverified"),
            "cross_task_fk_issues": fk_issues,
            "missing_core_fields": missing,
            "conflict_fields": conflicts,
            "applicability_evidence_ids": item["applicability_evidence_ids"],
            "fields": fields,
        })

    return {
        "run": {
            "run_key": run_key,
            "paper_id": paper_map["paper_id"],
            "pipeline_version": str(manifest.get("pipeline_version", "unknown")),
            "contract_version": contract_version,
            "prompt_version": prompt_bundle_hash,
            "model_name": None,
            # This database is a candidate store. Even a clean candidate is
            # not formally published; reserve ``published`` for a future,
            # separately reviewed promotion operation.
            "run_status": "needs_review" if any_review else "candidate",
            "source_run_dir": str(run_dir),
        },
        "entities": entities,
        "records": records,
    }


def initialize_staging(connection: Any, ddl_path: Path) -> None:
    sql = ddl_path.read_text(encoding="utf-8")
    cursor = connection.cursor()
    try:
        for statement in (part.strip() for part in sql.split(";")):
            if statement:
                cursor.execute(statement)
        connection.commit()
    finally:
        cursor.close()


def import_candidate_run(connection: Any, run_dir: Path) -> dict[str, int | str]:
    snapshot = build_candidate_snapshot(run_dir)
    run = snapshot["run"]
    cursor = connection.cursor()
    try:
        cursor.execute(
            """INSERT INTO infrared_staging.extraction_run
               (Run_Key, Paper_ID, Pipeline_Version, Contract_Version, Prompt_Version,
                Model_Name, Run_Status, Source_Run_Dir)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
               ON DUPLICATE KEY UPDATE Run_ID=LAST_INSERT_ID(Run_ID),
                 Run_Status=VALUES(Run_Status), Source_Run_Dir=VALUES(Source_Run_Dir),
                 Imported_At=CURRENT_TIMESTAMP""",
            (run["run_key"], run["paper_id"], run["pipeline_version"], run["contract_version"],
             run["prompt_version"], run["model_name"], run["run_status"], run["source_run_dir"]),
        )
        run_id = int(cursor.lastrowid)
        cursor.execute("DELETE FROM infrared_staging.candidate_entity WHERE Run_ID=%s", (run_id,))

        entity_ids: dict[str, int] = {}
        ordered = sorted(snapshot["entities"], key=lambda item: item["entity_type"] != "sample")
        for entity in ordered:
            cursor.execute(
                """INSERT INTO infrared_staging.candidate_entity
                   (Run_ID, Entity_Type, Temporary_ID, Aliases_JSON, Description,
                    Entity_Status, Object_Type, Inclusion_Status, Source_State,
                    Source_State_Reason, Source_State_Evidence_JSON, Link_Status)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (run_id, entity["entity_type"], entity["temporary_id"],
                 json.dumps(entity["aliases"], ensure_ascii=False), entity["description"],
                 entity["entity_status"], entity["object_type"], entity["inclusion_status"],
                 entity["source_state"], entity.get("source_state_reason"),
                 json.dumps(entity["source_state_evidence_ids"], ensure_ascii=False), entity["link_status"]),
            )
            entity_ids[entity["temporary_id"]] = int(cursor.lastrowid)
        for entity in ordered:
            linked = entity["linked_temporary_id"]
            if linked:
                cursor.execute(
                    "UPDATE infrared_staging.candidate_entity SET Linked_Entity_ID=%s WHERE Run_ID=%s AND Temporary_ID=%s",
                    (entity_ids[linked], run_id, entity["temporary_id"]),
                )

        field_count = evidence_count = 0
        for record in snapshot["records"]:
            cursor.execute(
                """INSERT INTO infrared_staging.candidate_record
                   (Run_ID, Entity_ID, Source_Task_ID, Source_Record_Temp_ID,
                   Target_Domain, Target_Table, Record_Status, Eligibility_Status,
                    Publication_Ready, Publication_Gate_Status, Source_Scope, Paper_Map_Source_State, Source_State,
                    Source_State_Reason, Publication_Blocked, Cross_Task_FK_Status,
                    Cross_Task_FK_Issues_JSON, Missing_Core_Fields_JSON, Conflict_Fields_JSON)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (run_id, entity_ids[record["owner_temporary_id"]], record["source_task_id"],
                 record["source_record_temp_id"], record["target_domain"], record["target_table"],
                 record["record_status"], record["eligibility_status"], int(record["publication_ready"]),
                 record["publication_gate_status"],
                 record["source_scope"], record["paper_map_source_state"], record["source_state"],
                 record.get("source_state_reason"),
                 int(record["publication_blocked"]),
                 record["cross_task_fk_status"],
                 json.dumps(record["cross_task_fk_issues"], ensure_ascii=False),
                 json.dumps(record["missing_core_fields"], ensure_ascii=False),
                 json.dumps(record["conflict_fields"], ensure_ascii=False)),
            )
            record_id = int(cursor.lastrowid)
            for evidence_id in record["applicability_evidence_ids"]:
                cursor.execute(
                    "INSERT INTO infrared_staging.candidate_evidence (Candidate_Record_ID, Candidate_Field_ID, Evidence_ID, Evidence_Role) VALUES (%s,NULL,%s,'applicability')",
                    (record_id, evidence_id),
                )
                evidence_count += 1
            for field in record["fields"]:
                normalized = None if field["normalized_value"] is None else json.dumps(field["normalized_value"], ensure_ascii=False)
                cursor.execute(
                    """INSERT INTO infrared_staging.candidate_field
                       (Candidate_Record_ID, Field_Name, Qualified_Field_Name, Field_Status,
                        Raw_Value, Raw_Unit, Normalized_Value_JSON, Normalized_Unit,
                        Confidence, Missing_Reason, Normalization_Note, Source_State,
                        Source_State_Reason, Source_Row_ID)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (record_id, field["field_name"], field["qualified_field_name"], field["field_status"],
                     field["raw_value"], field["raw_unit"], normalized, field["normalized_unit"],
                     field["confidence"], field["missing_reason"], field["normalization_note"],
                     field["source_state"], field.get("source_state_reason"), field.get("source_row_id")),
                )
                field_id = int(cursor.lastrowid)
                field_count += 1
                if field.get("scalar_method"):
                    statistic = field.get("reported_statistic")
                    cursor.execute(
                        """INSERT INTO infrared_staging.candidate_numeric_evidence
                           (Candidate_Field_ID, Scalar_Method, Value_Qualifier, Lower_Value,
                            Upper_Value, Uncertainty_Minus, Uncertainty_Plus, Representative_Value, Reported_Statistic_JSON)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                        (field_id, field["scalar_method"], field["value_qualifier"], field.get("lower_value"),
                         field.get("upper_value"), field.get("uncertainty_minus"), field.get("uncertainty_plus"),
                         field.get("representative_value"), json.dumps(statistic, ensure_ascii=False) if statistic else None),
                    )
                for evidence_id in field["evidence_ids"]:
                    cursor.execute(
                        "INSERT INTO infrared_staging.candidate_evidence (Candidate_Record_ID, Candidate_Field_ID, Evidence_ID, Evidence_Role) VALUES (%s,%s,%s,'primary')",
                        (record_id, field_id, evidence_id),
                    )
                    evidence_count += 1
        connection.commit()
        return {"run_id": run_id, "run_key": run["run_key"], "entities": len(snapshot["entities"]), "records": len(snapshot["records"]), "fields": field_count, "evidence_links": evidence_count}
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
