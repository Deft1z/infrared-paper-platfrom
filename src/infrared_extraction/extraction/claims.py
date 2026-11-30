"""Deterministic Claim intermediate representation for model candidates."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry, Resource


def _claim_id(task_id: str, record_id: str, table: str, field: str) -> str:
    key = f"{task_id}\0{record_id}\0{table}\0{field}".encode("utf-8")
    return "CLM-" + hashlib.sha256(key).hexdigest()[:16]


def result_to_claim_bundle(result: dict[str, Any]) -> dict[str, Any]:
    envelopes = []
    claims = []
    for record in result.get("records", []):
        envelopes.append({key: record[key] for key in ("record_temp_id", "target_table", "owner_entity_id", "record_status", "applicability_evidence_ids")})
        for field_name, field_value in record.get("fields", {}).items():
            claims.append({
                "claim_id": _claim_id(result["task_id"], record["record_temp_id"], record["target_table"], field_name),
                "paper_id": result["paper_id"], "task_id": result["task_id"],
                "record_temp_id": record["record_temp_id"], "target_table": record["target_table"],
                "owner_entity_id": record["owner_entity_id"], "field_name": field_name,
                "field_value": field_value,
            })
    return {
        "schema_version": result["schema_version"], "paper_id": result["paper_id"],
        "task_id": result["task_id"], "task_type": result["task_type"],
        "record_envelopes": envelopes, "claims": claims,
        "entity_revision_proposals": result.get("entity_revision_proposals", []),
        "unresolved": result.get("unresolved", []),
    }


def claim_bundle_to_result(bundle: dict[str, Any]) -> dict[str, Any]:
    records = [{**item, "fields": {}} for item in bundle["record_envelopes"]]
    by_id = {item["record_temp_id"]: item for item in records}
    for claim in bundle["claims"]:
        record = by_id.get(claim["record_temp_id"])
        if record is None:
            raise ValueError(f"Claim references unknown record: {claim['claim_id']}")
        if record["target_table"] != claim["target_table"] or record["owner_entity_id"] != claim["owner_entity_id"]:
            raise ValueError(f"Claim ownership differs from record envelope: {claim['claim_id']}")
        if claim["field_name"] in record["fields"]:
            raise ValueError(f"Duplicate field claim: {claim['claim_id']}")
        record["fields"][claim["field_name"]] = claim["field_value"]
    return {key: bundle[key] for key in ("schema_version", "paper_id", "task_id", "task_type")} | {
        "records": records,
        "entity_revision_proposals": bundle["entity_revision_proposals"],
        "unresolved": bundle["unresolved"],
    }


def persist_claim_layer(result: dict[str, Any], directory: Path, contract_root: Path) -> tuple[Path, Path, dict[str, Any]]:
    bundle = result_to_claim_bundle(result)
    field_schema = json.loads((contract_root / "runtime" / "field_value.schema.json").read_text(encoding="utf-8"))
    claim_schema = json.loads((contract_root / "runtime" / "candidate_claim.schema.json").read_text(encoding="utf-8"))
    registry = Registry().with_resource("field_value.schema.json", Resource.from_contents(field_schema))
    validator = Draft202012Validator(claim_schema, registry=registry)
    for claim in bundle["claims"]:
        validator.validate(claim)
    projected = claim_bundle_to_result(bundle)
    if projected != result:
        raise ValueError("Claim projection is not lossless")
    bundle_path = directory / "claim_bundle.json"
    claims_path = directory / "claims.jsonl"
    bundle_path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    claims_path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in bundle["claims"]), encoding="utf-8")
    return bundle_path, claims_path, projected
