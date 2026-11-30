import json
from pathlib import Path

import pytest

from infrared_extraction.extraction.claim_protocol import (
    ensure_sparse_claim_envelope,
    project_sparse_claim_response,
)


def request():
    return {
        "schema_version": "1.0", "paper_id": "P1", "task_id": "T02", "task_type": "material_growth",
        "entity_ids": ["S01"],
        "evidence_blocks": [{"evidence_id": "EV-a"}, {"evidence_id": "EV-b"}],
        "table_contracts": {
            "material.Sample_Master": {"properties": {"Growth_Method": {"type": "string", "enum": [
                "MBE", "LPE", "MOCVD", "ISOVPE", "HWE", "Bridgman", "THM", "SSR", "Zone_Melting", "other", "unspecified",
            ]}}},
        },
    }


def base(claims):
    return {"schema_version": "1.0", "paper_id": "P1", "task_id": "T02", "task_type": "material_growth", "claims": claims, "entity_revision_proposals": [], "unresolved": []}


def test_sparse_claim_projects_and_resolves_integer_evidence_ref():
    projected, _ = project_sparse_claim_response(base([{
        "claim_id": "C1", "owner_entity_id": "S01",
        "concept": "material.sample_master.growth_method", "record_key": "sample",
        "raw_value": "MBE", "value": "MBE", "evidence_refs": [2], "confidence": .95,
    }]), request())
    assert projected["records"][0]["target_table"] == "material.Sample_Master"
    assert projected["records"][0]["fields"]["Growth_Method"]["e"] == ["EV-b"]


def test_standalone_claim_is_preserved_as_a_partial_envelope():
    response = {
        "claim_id": "C1", "owner_entity_id": "S01",
        "concept": "material.sample_master.growth_method", "record_key": "sample",
        "raw_value": "MBE", "value": "MBE", "status": "asserted",
        "evidence_refs": [2], "confidence": .95,
    }
    envelope, envelope_repairs = ensure_sparse_claim_envelope(response, request())
    projected, projection_repairs = project_sparse_claim_response(envelope, request())
    assert len(projected["records"]) == 1
    assert projected["records"][0]["fields"]["Growth_Method"]["e"] == ["EV-b"]
    assert projected["unresolved"][0]["kind"] == "other"
    assert "no missing claims are inferred" in projected["unresolved"][0]["description"]
    assert envelope_repairs and projection_repairs


def test_invalid_owner_and_concept_are_retained_as_unresolved():
    projected, _ = project_sparse_claim_response(base([
        {"claim_id": "C1", "owner_entity_id": "S99", "concept": "material.sample_master.growth_method", "raw_value": "MBE", "evidence_refs": [1], "confidence": .8},
        {"claim_id": "C2", "owner_entity_id": "S01", "concept": "hall.effect.foo", "raw_value": "x", "evidence_refs": [1], "confidence": .8},
    ]), request())
    assert projected["records"] == []
    assert len(projected["unresolved"]) == 2
    assert {item["kind"] for item in projected["unresolved"]} == {"entity_assignment", "out_of_schema"}


def test_missing_fields_need_no_not_reported_claim():
    projected, _ = project_sparse_claim_response(base([]), request())
    assert projected["records"] == []


def test_field_scoped_long_growth_method_alias_maps_to_canonical_and_audit_note():
    projected, _ = project_sparse_claim_response(base([{
        "claim_id": "C1", "owner_entity_id": "S01",
        "concept": "material.sample_master.growth_method", "record_key": "sample",
        "raw_value": "Molecular-beam epitaxy", "value": "other", "evidence_refs": [1], "confidence": .9,
    }]), request())
    value = projected["records"][0]["fields"]["Growth_Method"]
    assert value["v"] == "MBE"
    assert value["r"] == "Molecular-beam epitaxy"
    assert "alias" in value["nn"]


def test_unknown_explicit_growth_method_is_preserved_as_vocab_candidate():
    projected, _ = project_sparse_claim_response(base([{
        "claim_id": "C1", "owner_entity_id": "S01",
        "concept": "material.sample_master.growth_method", "record_key": "sample",
        "raw_value": "gas-source epitaxy", "value": "other", "evidence_refs": [1], "confidence": .7,
    }]), request())
    assert projected["records"] == []
    issue = projected["unresolved"][0]
    assert issue["kind"] == "vocab_extension_candidate"
    assert issue["raw_value"] == "gas-source epitaxy"
    assert issue["suggested_table"] == "material.Sample_Master"
    assert issue["suggested_field"] == "Growth_Method"


def test_legacy_unspecified_is_not_accepted_as_missing_or_cv_value():
    projected, _ = project_sparse_claim_response(base([{
        "claim_id": "C1", "owner_entity_id": "S01",
        "concept": "material.sample_master.growth_method", "record_key": "sample",
        "raw_value": "unspecified", "value": "unspecified", "evidence_refs": [1], "confidence": .5,
    }]), request())
    assert projected["records"] == []
    assert projected["unresolved"][0]["kind"] == "cv_unmapped"


def test_empty_enum_claim_is_dropped_without_materializing_na():
    projected, repairs = project_sparse_claim_response(base([{
        "claim_id": "C1", "owner_entity_id": "S01",
        "concept": "material.sample_master.growth_method", "record_key": "sample",
        "raw_value": None, "value": None, "evidence_refs": [1], "confidence": .5,
    }]), request())
    assert projected["records"] == []
    assert projected["unresolved"] == []
    assert "missingness remains unmaterialized" in repairs[0]["action"]


def project_growth_term(domain, table, raw, model_value, status="asserted"):
    schema_file = Path(__file__).resolve().parents[1] / "contracts" / "schema" / domain / f"{table}.schema.json"
    table_key = f"{domain}.{table}"
    req = request()
    req["table_contracts"] = {table_key: json.loads(schema_file.read_text(encoding="utf-8"))}
    req["evidence_blocks"][0]["text"] = f"The method used was {raw}."
    projected, _ = project_sparse_claim_response(base([{
        "claim_id": "C1", "owner_entity_id": "S01", "concept": f"{table_key}.Growth_Method".lower(),
        "raw_value": raw, "value": model_value, "status": status, "evidence_refs": [1], "confidence": .9,
    }]), req)
    return projected


@pytest.mark.parametrize("domain,table", [("material", "Sample_Master"), ("device", "Wafer_Source")])
@pytest.mark.parametrize("raw,model_value,expected", [
    ("Molecular beam epitaxy (MBE)", "MBE", "MBE"),
    ("LPE (liquid phase epitaxy)", "other", "LPE"),
    ("Molecular beam epitaxy", "other", "MBE"),
    ("liquid-phase epitaxy", "other", "LPE"),
    ("分子束外延", "other", "MBE"),
    ("液相外延", "other", "LPE"),
    ("分子束外延（MBE）", "MBE", "MBE"),
    ("液相外延（LPE）", "other", "LPE"),
])
def test_registered_growth_names_keep_original_and_evidence(domain, table, raw, model_value, expected):
    result = project_growth_term(domain, table, raw, model_value)
    field = result["records"][0]["fields"]["Growth_Method"]
    assert (field["v"], field["r"], field["e"]) == (expected, raw, ["EV-a"])
    assert "field-scoped alias" in field["nn"]
    assert result["unresolved"] == []


@pytest.mark.parametrize("raw,model_value", [
    ("gas-source epitaxy", "MBE"),
    ("gas-source epitaxy", "other"),
    ("modified molecular beam epitaxy (MBE)", "MBE"),
    ("改进分子束外延", "MBE"),
    ("QXZ", "MBE"),
])
def test_open_growth_field_preserves_unregistered_spelling_and_review_reason(raw, model_value):
    result = project_growth_term("material", "Sample_Master", raw, model_value)
    field = result["records"][0]["fields"]["Growth_Method"]
    assert (field["v"], field["r"], field["e"]) == (raw, raw, ["EV-a"])
    issue, = result["unresolved"]
    assert (issue["kind"], issue["raw_value"], issue["evidence_ids"]) == ("vocab_extension_candidate", raw, ["EV-a"])
    assert "outside the canonical vocabulary" in issue["description"]
    if model_value == "MBE":
        assert "'MBE' has no approved mapping" in issue["description"]


def test_conflicting_known_growth_methods_remain_unresolved():
    result = project_growth_term("device", "Wafer_Source", "LPE", "MBE")
    assert result["records"] == []
    issue, = result["unresolved"]
    assert (issue["kind"], issue["raw_value"], issue["evidence_ids"]) == ("cv_unmapped", "LPE", ["EV-a"])


@pytest.mark.parametrize("raw", ["未报告", "未说明", "not reported"])
def test_missing_growth_method_cannot_propose_vocabulary_extension(raw):
    result = project_growth_term("material", "Sample_Master", raw, "other")
    assert result["records"] == []
    issue, = result["unresolved"]
    assert (issue["kind"], issue["raw_value"], issue["evidence_ids"]) == ("cv_unmapped", raw, ["EV-a"])


@pytest.mark.parametrize("raw,status", [
    ("MBE or LPE", "asserted"),
    ("分子束外延（LPE）", "asserted"),
    ("试样生长采用分子束外延或液相外延", "asserted"),
    ("MBE-grown A and LPE-grown B", "asserted"),
    ("QXZ or ABC", "asserted"),
    ("QXZ", "uncertain"),
    ("MBE", "conflict"),
])
def test_unresolved_growth_assignment_does_not_extend_vocabulary(raw, status):
    result = project_growth_term("material", "Sample_Master", raw, "MBE", status)
    assert result["records"] == []
    issue, = result["unresolved"]
    assert (issue["kind"], issue["raw_value"], issue["evidence_ids"]) == ("cv_unmapped", raw, ["EV-a"])
    assert "requires review" in issue["description"]


def test_entity_revision_is_preserved_in_unresolved_not_free_form_output():
    payload = base([])
    payload["entity_revision_proposals"] = [{"source_entity_id": "S01", "reason": "split samples", "evidence_refs": [1]}]
    projected, _ = project_sparse_claim_response(payload, request())
    assert projected["entity_revision_proposals"] == []
    assert projected["unresolved"][0]["kind"] == "entity_assignment"
    assert projected["unresolved"][0]["evidence_ids"] == ["EV-a"]
