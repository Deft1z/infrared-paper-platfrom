import pytest

from infrared_extraction.extraction.claim_protocol import project_sparse_claim_response
from infrared_extraction.workflow.runner import normalize_model_result


def candidate(field, raw, context, unit=None, *, table="device.Performance_IV", kind="number", **extra):
    request = {"records": [{"target_table": table, "owner_entity_id": "D01", "fields": {
        field: {"s": "asserted", "r": raw, "u": unit, "v": 9999, "c": .9, "e": ["EV-1"], **extra}
    }}]}
    contracts = {table: {"properties": {field: {"type": [kind, "null"]}}}}
    data, _ = normalize_model_result(request, contracts, [{"evidence_id": "EV-1", "text": context}])
    return data["records"][0]["fields"][field]


@pytest.mark.parametrize(("raw", "low", "high"), [
    ("−250 to −50 mV", -.25, -.05),
    ("−250 mV to 0.05 V", -.25, .05),
    ("1e-4 to 3e-4 V", .0001, .0003),
    ("1 × 10⁻⁴ to 3 × 10⁻⁴ V", .0001, .0003),
])
def test_signed_scientific_and_mixed_unit_bias(raw, low, high):
    result = candidate("Bias_V", raw, "The operating bias for sample A was " + raw + ".")
    assert result["lower_value"] == low
    assert result["upper_value"] == high
    assert result["normalized_value"] == pytest.approx((low + high) / 2)
    assert result["scalar_method"] == "range_midpoint" and result["normalized_unit"] == "V"


@pytest.mark.parametrize(("raw", "expected"), [
    ("(1–3) × 10¹⁴ cm⁻³", 2e14),
    ("1 × 10¹⁴ – 3 × 10¹⁴ cm⁻³", 2e14),
    ("1–3 × 10¹⁴ cm⁻³", None),
])
def test_explicit_and_ambiguous_common_power(raw, expected):
    result = candidate("Carrier_Concentration_active_cm3", raw, f"The concentration was {raw}.",
                       table="material.Electrical_Properties")
    assert result["normalized_value"] == expected
    if expected:
        assert result["lower_value"] == 1e14 and result["upper_value"] == 3e14
    else:
        assert result["status"] == "uncertain"


def test_signed_unit_exponent_is_not_an_interval_on_a_single_scalar():
    field = "Carrier_Concentration_active_cm3"
    result = candidate(field, "1e15 cm⁻³", "The concentration was 1e15 cm⁻³.", "cm⁻³",
                       table="material.Electrical_Properties", v=1e15)
    assert result["normalized_value"] == 1e15 and "scalar_method" not in result


def test_sem_method_does_not_turn_layer_observation_into_scanned_coordinate():
    field = "Layer_Thickness_um"
    for sentence in ["Scanning electron microscopy showed that the thickness was 8–12 μm.",
                     "扫描电镜测得该层的厚度为 8–12 μm。"]:
        result = candidate(field, "8–12 μm", sentence, table="material.Sample_Master")
        assert result["normalized_value"] == 10


@pytest.mark.parametrize(("raw", "source", "unit"), [
    ("10–20 mV", "The bias was swept from 10–20 mV.", "mV"),
    ("10–20 mV", "The x-axis covered 10–20 mV.", "mV"),
    ("10–20 mV", "The two bias settings were 10–20 mV respectively.", "mV"),
    ("10–20 mV", "The observed bias was 11–19 mV.", "mV"),
    ("10–20", "The bias was 10–20.", None),
    ("10–20 nm", "The film thickness was 10–20 nm.", "nm"),
    ("10–20 mV", "The bias was 10–20 mV.", "MV"),
    ("10–20 across the two devices", "10–20 across the two devices", None),
])
def test_unqualified_range_never_passes_through_suggested_model_point(raw, source, unit):
    value = candidate("Bias_V", raw, source, unit)
    assert value["normalized_value"] is None and "scalar_method" not in value


def test_one_sided_and_error_keep_separate_meanings():
    upper = candidate("Bias_V", "<20 mV", "The bias was <20 mV.", "mV")
    assert (upper["normalized_value"], upper["upper_value"], upper["scalar_method"]) == (None, .02, "no_point")
    assert "lower_value" not in upper
    error = candidate("Bias_V", "15 ± 2 mV", "The bias was 15 ± 2 mV.", "mV")
    assert error["normalized_value"] == .015 and error["scalar_method"] == "source_point"
    assert error["uncertainty_minus"] == error["uncertainty_plus"] == .002


def test_integer_midpoint_is_never_rounded():
    odd = candidate("IMP_Cycle_Count", "2–5", "2–5 cycles", table="material.MOCVD_Growth", kind="integer")
    assert odd["normalized_value"] is None and odd["representative_value"] == 3.5
    even = candidate("IMP_Cycle_Count", "2–6", "2–6 cycles", table="material.MOCVD_Growth", kind="integer")
    assert even["normalized_value"] == 4 and "representative_value" not in even


@pytest.mark.parametrize("reverse", [False, True])
def test_two_claims_for_same_observation_keep_the_reported_statistic_in_either_order(reverse):
    table, field = "material.Sample_Master", "Layer_Thickness_um"
    common = {"concept": (table + "." + field).lower(), "record_key": "R", "owner_entity_id": "S01",
              "source_state": "original_experiment", "confidence": .9, "raw_unit": "μm"}
    claims = [{**common, "claim_id": "C1", "raw_value": "8–12 μm", "evidence_refs": [1]},
              {**common, "claim_id": "C2", "raw_value": "9 μm", "evidence_refs": [2]}]
    response = {"schema_version": "1.0", "paper_id": "P1", "task_id": "T01", "task_type": "material_growth",
                "claims": claims[::-1] if reverse else claims}
    request = {**response, "entity_ids": ["S01"], "evidence_blocks": [
        {"evidence_id": "EV-1", "text": "Layer A had thickness 8–12 μm."},
        {"evidence_id": "EV-2", "text": "Layer A had a mean thickness of 9 μm."}
    ], "table_contracts": {table: {"properties": {field: {"type": ["number", "null"]}}}}}
    projected, _ = project_sparse_claim_response(response, request)
    normalized, _ = normalize_model_result(projected, request["table_contracts"], request["evidence_blocks"])
    assert not normalized["unresolved"]
    value = normalized["records"][0]["fields"][field]
    assert value["raw_value"] == "8–12 μm" and value["scalar_method"] == "source_point"
    assert value["normalized_value"] == 9 and value["evidence_ids"] == ["EV-1", "EV-2"]
