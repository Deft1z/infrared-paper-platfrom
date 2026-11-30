"""Sparse model Claim protocol and deterministic 35-table projection."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from .enum_policy import is_explicit_source_term, is_forbidden_enum_fallback, load_enum_policy, resolve_known_enum_term
from .numeric_observation import combine_reported_point, source_interval


SYSTEM_FIELDS = {"Record_ID", "LIT_ID", "Sample_ID", "Device_ID"}


def concept_key(table: str, field: str) -> str:
    return f"{table}.{field}".lower()


def concept_registry(table_contracts: dict[str, Any]) -> dict[str, tuple[str, str]]:
    return {
        concept_key(table, field): (table, field)
        for table, contract in table_contracts.items()
        for field in contract.get("properties", {})
        if field not in SYSTEM_FIELDS
    }


def _unresolved(
    number: int, claim: dict[str, Any], reason: str, evidence_ids: list[str], *,
    kind: str | None = None, table: str | None = None, field: str | None = None,
) -> dict[str, Any]:
    return {
        "issue_id": f"AUTO-C{number:03d}",
        "kind": kind or ("entity_assignment" if "owner" in reason else "out_of_schema"),
        "description": reason, "raw_value": claim.get("raw_value"), "raw_unit": claim.get("raw_unit"),
        "evidence_ids": evidence_ids, "owner_entity_id": claim.get("owner_entity_id"),
        "suggested_table": table, "suggested_field": field or claim.get("concept"),
    }


def ensure_sparse_claim_envelope(
    response: dict[str, Any], request: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Wrap a provider's lone Claim object without implying task completeness."""
    if isinstance(response.get("claims"), list):
        return response, []
    if not {"claim_id", "owner_entity_id", "concept"}.issubset(response):
        return response, []
    envelope = {
        "schema_version": request.get("schema_version", "1.0"),
        "paper_id": request.get("paper_id"),
        "task_id": request.get("task_id"),
        "task_type": request.get("task_type"),
        "claims": [response],
        "entity_revision_proposals": [],
        "unresolved": [{
            "issue_id": "AUTO-STRUCTURE-001",
            "kind": "other",
            "description": (
                "The provider returned one standalone Claim instead of the full task envelope. "
                "This Claim is retained as partial; no missing claims are inferred."
            ),
            "evidence_refs": [],
        }],
    }
    return envelope, [{
        "path": "/",
        "action": "wrapped one standalone Claim as partial; remaining task claims stay unasserted",
    }]


def project_sparse_claim_response(
    response: dict[str, Any], request: dict[str, Any], project_root: Path | None = None,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Resolve evidence refs/concepts and project model Claims to legacy records."""
    registry = concept_registry(request["table_contracts"])
    evidence = [item["evidence_id"] for item in request["evidence_blocks"]]
    allowed_owners = set(request["entity_ids"])
    enum_policy = load_enum_policy(project_root)
    repairs: list[dict[str, str]] = []
    unresolved: list[dict[str, Any]] = []
    groups: dict[tuple[str, str, str], list[tuple[str, dict[str, Any], list[str]]]] = defaultdict(list)
    for index, claim in enumerate(response.get("claims") or [], 1):
        refs = claim.get("evidence_refs") or []
        evidence_ids = [evidence[ref - 1] for ref in refs if isinstance(ref, int) and 1 <= ref <= len(evidence)]
        invalid_refs = [ref for ref in refs if not isinstance(ref, int) or not 1 <= ref <= len(evidence)]
        owner = claim.get("owner_entity_id")
        concept = str(claim.get("concept") or "").lower()
        if invalid_refs:
            unresolved.append(_unresolved(index, claim, f"invalid evidence refs: {invalid_refs}", evidence_ids))
            continue
        if not evidence_ids:
            unresolved.append(_unresolved(index, claim, "claim has no valid evidence reference", []))
            continue
        if owner not in allowed_owners:
            unresolved.append(_unresolved(index, claim, "claim owner is absent from this task", evidence_ids))
            continue
        target = registry.get(concept)
        if target is None:
            unresolved.append(_unresolved(index, claim, "concept is outside the fixed 35-table registry", evidence_ids))
            continue
        table, field = target
        property_schema = request["table_contracts"][table]["properties"][field]
        enum_values = property_schema.get("x-controlled-vocabulary") or property_schema.get("enum")
        if enum_values:
            raw = claim.get("raw_value")
            model_value = claim.get("value")
            raw_canonical, raw_rule = resolve_known_enum_term(
                raw, qualified_field=f"{table}.{field}", enum_values=enum_values, policy=enum_policy,
            )
            value_canonical, value_rule = resolve_known_enum_term(
                model_value, qualified_field=f"{table}.{field}", enum_values=enum_values, policy=enum_policy,
            )
            if claim.get("status") == "conflict":
                unresolved.append(_unresolved(
                    index, claim, f"{table}.{field} has a reported conflict; its assignment requires review",
                    evidence_ids, kind="cv_unmapped", table=table, field=field,
                ))
                continue
            if raw_canonical is None:
                is_placeholder = is_forbidden_enum_fallback(raw, enum_policy)
                explicit_raw = is_explicit_source_term(raw, enum_policy)
                explicit_model_value = is_explicit_source_term(model_value, enum_policy)
                if (raw is None or not str(raw).strip()) and not explicit_model_value:
                    repairs.append({
                        "path": f"/claims/{index - 1}",
                        "action": f"dropped empty {table}.{field} claim; missingness remains unmaterialized",
                    })
                    continue
                if not explicit_raw:
                    issue_reason = (
                        f"{table}.{field} source term {raw!r} is a prohibited missing/unmapped placeholder"
                        if is_placeholder and raw is not None and str(raw).strip() else
                        f"{table}.{field} has no explicit source term; model value {model_value!r} was not accepted"
                    )
                    unresolved.append(_unresolved(
                        index, claim, issue_reason, evidence_ids, kind="cv_unmapped", table=table, field=field,
                    ))
                    continue
                if raw_rule or claim.get("status") == "uncertain":
                    reason = raw_rule or f"source term is marked {claim['status']}"
                    unresolved.append(_unresolved(
                        index, claim, f"{table}.{field}: {reason}; the method or its assignment requires review",
                        evidence_ids, kind="cv_unmapped", table=table, field=field,
                    ))
                    continue
                issue_reason = f"{table}.{field} source term {raw!r} is outside the canonical vocabulary and configured alias map"
                if explicit_model_value and str(model_value).strip() != str(raw).strip():
                    issue_reason += f"; model value {model_value!r} has no approved mapping from this source term"
                closed_enum = "enum" in property_schema or property_schema.get("x-open-vocabulary") is False
                if closed_enum:
                    issue_reason += "; the closed field permits the original term only in the review queue"
                unresolved.append(_unresolved(
                    index, claim, issue_reason, evidence_ids, kind="vocab_extension_candidate", table=table, field=field,
                ))
                if closed_enum:
                    continue
                claim = dict(claim)
                claim["value"] = str(raw)
                claim["_normalization_note"] = "explicit source term retained verbatim; vocabulary extension review required"
            elif value_canonical is not None and value_canonical != raw_canonical:
                unresolved.append(_unresolved(
                    index, claim,
                    f"{table}.{field} normalized value {model_value!r} conflicts with source term {raw!r} -> {raw_canonical}",
                    evidence_ids, kind="cv_unmapped", table=table, field=field,
                ))
                continue
            # Raw source text is authoritative. This also repairs legacy model
            # fallbacks such as value='other' when the raw term has an exact,
            # field-scoped canonical or alias mapping.
            elif raw_canonical is not None and (model_value != raw_canonical or raw != raw_canonical):
                claim = dict(claim)
                claim["value"] = raw_canonical
                claim["_normalization_note"] = raw_rule or value_rule or f"canonical enum from source: {raw!r}"
        record_key = str(claim.get("record_key") or "default")
        groups[(owner, table, record_key)].append((field, claim, evidence_ids))

    records = []
    blocks_by_id = {block["evidence_id"]: block for block in request["evidence_blocks"]}
    for record_number, ((owner, table, record_key), claims) in enumerate(groups.items(), 1):
        fields: dict[str, Any] = {}
        by_field = defaultdict(list)
        for field, claim, evidence_ids in claims:
            by_field[field].append((claim, evidence_ids))
        for field, proposals in by_field.items():
            claim, evidence_ids = proposals[0]
            if len(proposals) > 1:
                spec = request["table_contracts"][table]["properties"][field]
                combined = combine_reported_point(table, field, spec, proposals, blocks_by_id)
                if combined:
                    claim, evidence_ids = combined
                else:
                    has_range = any(source_interval(item.get("raw_value")) for item, _ in proposals)
                    for duplicate, ids in proposals if has_range else proposals[1:]:
                        unresolved.append(_unresolved(len(unresolved) + 1, duplicate, f"duplicate {field} in record_key={record_key}; use distinct record_key values", ids))
                    if has_range:
                        continue
            fields[field] = {
                "s": claim.get("status", "asserted"), "r": claim.get("raw_value"),
                "u": claim.get("raw_unit"), "e": evidence_ids, "c": claim.get("confidence", 0.5),
            }
            if claim.get("source_state") is not None:
                fields[field]["source_state"] = claim["source_state"]
            if claim.get("source_state_reason") is not None:
                fields[field]["source_state_reason"] = claim["source_state_reason"]
            for key in ("source_row_id", "range_role", "reported_statistic"):
                if claim.get(key) is not None:
                    fields[field][key] = claim[key]
            if "value" in claim:
                fields[field]["v"] = claim["value"]
            if "evidence_type" in claim:
                fields[field]["et"] = claim["evidence_type"]
            if claim.get("_normalization_note"):
                fields[field]["nn"] = claim["_normalization_note"]
        if fields:
            records.append({
                "record_temp_id": f"CR-{record_number:03d}", "target_table": table,
                "owner_entity_id": owner, "record_status": "partial",
                "applicability_evidence_ids": sorted({eid for value in fields.values() for eid in value["e"]}),
                "fields": fields,
            })
    model_unresolved = []
    for index, item in enumerate(response.get("unresolved") or [], 1):
        refs = item.get("evidence_refs") or []
        ids = [evidence[ref - 1] for ref in refs if isinstance(ref, int) and 1 <= ref <= len(evidence)]
        model_unresolved.append({
            "issue_id": str(item.get("issue_id") or f"MODEL-U{index:03d}"),
            "kind": item.get("kind") if item.get("kind") in {"out_of_schema", "cv_unmapped", "vocab_extension_candidate", "entity_assignment", "source_scope", "unit_ambiguous", "figure_digitization", "other"} else "other",
            "description": str(item.get("description") or "model reported unresolved fact"),
            "raw_value": item.get("raw_value"), "raw_unit": item.get("raw_unit"),
            "evidence_ids": ids, "owner_entity_id": item.get("owner_entity_id"),
            "suggested_table": item.get("suggested_table"), "suggested_field": item.get("suggested_field") or item.get("concept"),
        })
    projected = {
        "schema_version": response.get("schema_version", "1.0"), "paper_id": response.get("paper_id"),
        "task_id": response.get("task_id"), "task_type": response.get("task_type"),
        "records": records, "entity_revision_proposals": [],
        # Entity revisions are proposals, not valid canonical entities. Keep
        # them review-visible as unresolved rather than letting free-form model
        # objects break the deterministic projection contract.
        "unresolved": [*model_unresolved, *unresolved, *[
            {
                "issue_id": f"MODEL-REV{index:03d}", "kind": "entity_assignment",
                "description": str(item.get("reason") or "model proposed an entity-map revision"),
                "raw_value": json.dumps(item, ensure_ascii=False), "raw_unit": None,
                "evidence_ids": [evidence[ref - 1] for ref in item.get("evidence_refs", []) if isinstance(ref, int) and 1 <= ref <= len(evidence)],
                "owner_entity_id": item.get("source_entity_id"), "suggested_table": None, "suggested_field": None,
            }
            for index, item in enumerate(response.get("entity_revision_proposals") or [], 1)
        ]],
    }
    repairs.append({"path": "/claims", "action": f"projected {len(response.get('claims', []))} sparse claims into {len(records)} fixed-table records"})
    return projected, repairs
