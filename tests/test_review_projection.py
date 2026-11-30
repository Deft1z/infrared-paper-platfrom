import copy
import json

from infrared_extraction.review_projection import project_review_tables


def project(tmp_path, name, specs, source_rows, source_links=None):
    fields = [{"name": key, "type": kind, "unit": unit, "definition": key} for key, kind, unit in specs]
    dictionary = {"tables": [{"name": name, "title": "测试", "grain": "一条观测", "fields": fields}]}
    path = tmp_path / "dictionary.json"
    path.write_text(json.dumps(dictionary, ensure_ascii=False), encoding="utf-8")
    columns = list(dict.fromkeys(k for row in source_rows for k in row))
    tables = {name: {"columns": columns, "rows": source_rows, "row_metadata": [{"source_task": "T01"}]}}
    links = {name: source_links or []}
    original = copy.deepcopy((tables, links))
    result = project_review_tables(tables, links, path)
    assert original == (tables, links)
    assert result["kind"] == "historical_projection"
    return result["tables"][name], result["links"][name], result["stats"]


def test_projection_preserves_full_columns_and_original_evidence_scope(tmp_path):
    specs = [("Test_Temperature_K", "number", "K"), ("Record_ID", "string", None),
             ("Cutoff_Definition", "string", None), ("Bias_V", "number", "V")]
    rows = [{"Test_Temperature_K": 77, "Bias_V": None, "record_temp_id": "CR-001"}]
    links = [{"fields": {"Test_Temperature_K": {"ids": ["EV-field"], "raw": "77 K"}}, "context": ["EV-row"]}]
    view, evidence, stats = project(tmp_path, "device.Performance_Spectral", specs, rows, links)
    assert view["columns"] == [s[0] for s in specs]
    assert view["rows"] == [{"Test_Temperature_K": 77, "Record_ID": None, "Cutoff_Definition": None, "Bias_V": None}]
    assert view["row_metadata"][0]["source_task"] == "T01"
    assert view["row_metadata"][0]["source_row_index"] == 0
    fields = evidence[0]["fields"]
    assert evidence[0]["context"] == ["EV-row"]
    assert fields["Test_Temperature_K"]["ids"] == ["EV-field"]
    assert fields["Record_ID"]["status"] == "no_source_field"
    assert fields["Record_ID"]["ids"] == []
    assert fields["Bias_V"]["status"] == "source_empty"
    assert stats["projected_values"] == 1


def test_numeric_ranges_units_and_conflicting_ids_stay_reviewable(tmp_path):
    specs = [("Test_Temperature_K", "number", "K"), ("Bias_V", "number", "mV"), ("Device_ID", "string", None)]
    rows = [{"Test_Temperature_K": 77, "Bias_V": -0.1, "Device_ID": "D01"},
            {"Test_Temperature_K": "75–79 K"}]
    source = [{"fields": {"Test_Temperature_K": {"ids": ["EV-range"], "raw": "75–79 K"}}, "context": []}]
    view, links, _ = project(tmp_path, "device.Performance_Spectral", specs, rows, source)
    assert all(value is None for row in view["rows"] for value in row.values())
    cells = links[0]["fields"]
    assert cells["Test_Temperature_K"]["status"] == "review_required"
    assert cells["Test_Temperature_K"]["source_value"] == 77
    assert cells["Test_Temperature_K"]["ids"] == ["EV-range"]
    assert cells["Bias_V"]["status"] == "incompatible"
    assert cells["Device_ID"]["status"] == "review_required"
    assert links[1]["fields"]["Test_Temperature_K"]["status"] == "incompatible"


def test_projection_checks_midpoint_and_author_statistic_before_showing_range(tmp_path):
    specs = [("Bias_V", "number", "V")]
    base = {"ids": ["EV-1"], "raw": "10–20 mV", "normalized_unit": "V", "lower_value": .010,
            "upper_value": .020, "value_qualifier": "range", "scalar_method": "range_midpoint"}
    source = [base, base, {**base, "ids": []}, {**base, "scalar_method": "source_point",
              "reported_statistic": {"kind": "mean", "raw_value": "13", "raw_unit": "mV"}}]
    rows = [{"Bias_V": value} for value in (.015, .014, .015, .013)]
    linked = [{"fields": {"Bias_V": c}, "context": []} for c in source]
    view, links, _ = project(tmp_path, "device.Performance_IV", specs, rows, linked)
    assert [r["Bias_V"] for r in view["rows"]] == [.015, None, None, .013]
    assert links[0]["fields"]["Bias_V"]["upper_value"] == .020
    assert links[-1]["fields"]["Bias_V"]["reported_statistic"]["kind"] == "mean"


def test_quantum_efficiency_requires_agreement_with_reported_percentage(tmp_path):
    specs = [("QE_external_pct", "number", "%")]
    inputs = [{"QE_external_pct": 0.8}, {"QE_external_pct": 80}]
    links = [{"fields": {"QE_external_pct": {"ids": ["EV-1"], "raw": "80%"}}, "context": []}] * 2
    view, _, _ = project(tmp_path, "device.Performance_Detectivity", specs, inputs, links)
    assert [row["QE_external_pct"] for row in view["rows"]] == [None, 80]


def test_concentration_midpoint_recognizes_equivalent_inverse_unit_notations(tmp_path):
    claim = {"ids": ["EV-1"], "raw": "2e13–4e13 cm^-3", "normalized_unit": "cm^-3",
             "lower_value": 2e13, "upper_value": 4e13, "value_qualifier": "range", "scalar_method": "range_midpoint"}
    field = "Concentration_cm3"
    view, _, _ = project(tmp_path, "device.Doping_Profile", [(field, "number", "cm⁻³")],
                         [{field: 3e13}], [{"fields": {field: claim}, "context": []}])
    assert view["rows"][0][field] == 3e13


def test_provenance_columns_keep_bounds_and_fractional_integer_representative(tmp_path):
    name = "device.Quality_Tag_Provenance"
    fields = [
        {"name": key, "type": kind, "unit": None, "definition": key}
        for key, kind in (("Raw_Value", "string"), ("Lower_Value", "number"), ("Upper_Value", "number"),
                          ("Normalized_Unit", "string"), ("Scalar_Method", "string"),
                          ("Representative_Value", "number"), ("Uncertainty_Minus", "number"))
    ]
    dictionary = tmp_path / "dictionary.json"
    dictionary.write_text(json.dumps({"tables": [{"name": name, "fields": fields, "title": "出处", "grain": "字段"}]}),
                          encoding="utf-8")
    bounds = {"scalar_method": "range_midpoint", "value_qualifier": "range", "lower_value": 1,
              "upper_value": 2, "normalized_unit": "1", "representative_value": 1.5}
    single = {"scalar_method": "no_point", "value_qualifier": "lt", "upper_value": 20, "normalized_unit": "nm"}
    source = {name: {"columns": ["Raw_Value"], "rows": [{"Raw_Value": "1–2"}, {"Raw_Value": "<20 nm"}],
                     "row_metadata": [{"numeric_evidence": n, "source_evidence_ids": [f"EV-{i}"]}
                                      for i, n in enumerate((bounds, single))]}}
    projected = project_review_tables(source, {}, dictionary)
    first, second = projected["tables"][name]["rows"]
    links = projected["links"][name]
    assert first["Representative_Value"] == 1.5
    assert second["Upper_Value"] == 20 and second["Lower_Value"] is None and second["Representative_Value"] is None
    assert links[0]["fields"]["Representative_Value"]["ids"] == ["EV-0"]
    assert links[1]["fields"]["Raw_Value"]["ids"] == ["EV-1"]


def test_dictionary_preserves_empty_table_structure(tmp_path):
    specs = [("Step", "integer", "序号"), ("Record_ID", "string", None)]
    view, evidence, stats = project(tmp_path, "material.Anneal", specs, [])
    assert view["columns"] == ["Step", "Record_ID"]
    assert not view["rows"] and not evidence
    assert stats["field_count"] == 2 and stats["row_count"] == 0
