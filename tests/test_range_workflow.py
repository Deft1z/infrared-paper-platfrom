"""Exercise interval-valued scientific records from the saved response to the PDF reader."""

import json
import re

import pymupdf
import pytest

from infrared_extraction.ingest.pipeline import stable_evidence_id
from infrared_extraction.llm import ReplayProvider
from infrared_extraction.persistence import build_candidate_snapshot
from infrared_extraction.workflow import run_paper_workflow


TABLE = "material.Sample_Master"
FIELD = "Layer_Thickness_um"
RAW_RANGE = "8 to 12 µm"


def make_range_run(directory, *, role=None, report_mean=False):
    paper = directory / "iris-layer"
    paper.mkdir()
    observation = f"The measured thickness of the Iris-R layer ranged from {RAW_RANGE}."
    if report_mean:
        observation += " The authors report a mean thickness of 9 µm for this layer."
    if role == "scan_span":
        observation = f"The instrument scanned a depth interval of {RAW_RANGE} in Iris-R."
    passages = ["We grew one HgCdTe epitaxial layer named Iris-R by molecular beam epitaxy.", observation]
    title = "Thickness of the fictional Iris-R epitaxial layer"
    article = {"title": title, "paragraphs": []}
    evidence_ids = []
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((36, 40), title)
        for i, paragraph in enumerate(passages):
            article["paragraphs"].append({
                "type": "body_div", "paragraph_idx": i, "pagenum": 0,
                "head": "Methods" if i == 0 else "Results", "paragraph": paragraph,
            })
            page.insert_textbox((36, 90 + 140 * i, 540, 190 + 140 * i), paragraph, fontsize=11)
            evidence_ids.append(stable_evidence_id(paper.name, "article.json", "paragraph",
                                                   f"paragraph_idx={i}", paragraph, None))
        pdf.save(paper / "article.pdf")
    (paper / "article.json").write_text(json.dumps(article, ensure_ascii=False), encoding="utf-8")
    plan = {
        "schema_version": "1.0", "paper_id": paper.name, "scope": "original_experiment",
        "source_state": "original_experiment", "scope_evidence_ids": evidence_ids[:1],
        "domains": {"material_growth": True, "material_characterization": False,
                    "device_performance": False, "device_fabrication": False},
        "entities": {"samples": [{
            "temp_id": "S01", "description": "Iris-R epitaxial layer", "aliases": ["Iris-R"],
            "object_type": "epitaxial_layer", "entity_status": "explicit", "inclusion_status": "include",
            "source_state": "original_experiment", "evidence_ids": evidence_ids[:1],
            "source_state_evidence_ids": evidence_ids[:1],
        }], "devices": []},
        "tasks": [{"task_id": "T01", "task_type": "material_growth", "entity_ids": ["S01"],
                   "target_tables": [TABLE], "evidence_ids": evidence_ids,
                   "status": "recommended", "rationale": "Identify the layer and extract its reported thickness."}],
        "relations": [], "unresolved": [],
    }
    claim = {
        "claim_id": "C1", "owner_entity_id": "S01", "concept": f"{TABLE}.{FIELD}".lower(),
        "record_key": "iris-layer", "status": "asserted", "raw_value": RAW_RANGE, "raw_unit": "µm",
        "source_state": "original_experiment", "evidence_refs": [2], "confidence": 1,
    }
    if role:
        claim["range_role"] = role
    if report_mean and role is not None:
        claim["reported_statistic"] = {"kind": "mean", "raw_value": "9 µm", "raw_unit": "µm"}
    growth_claim = {
        "claim_id": "C2", "owner_entity_id": "S01", "concept": "material.sample_master.growth_method",
        "record_key": "iris-layer", "status": "asserted", "raw_value": "molecular beam epitaxy",
        "value": "MBE", "source_state": "original_experiment", "evidence_refs": [1], "confidence": 1,
    }
    response = {"schema_version": "1.0", "paper_id": paper.name, "task_id": "T01",
                "task_type": "material_growth", "claims": [claim, growth_claim], "unresolved": [],
                "entity_revision_proposals": []}
    provider = ReplayProvider({"T00": plan, "T01": response})
    run = directory / "run"
    run_paper_workflow(paper, run, provider)
    assert provider.calls == ["T00", "T01"]
    assert json.loads((run / "tasks/T01_material_growth/validation.json").read_text(encoding="utf-8"))["valid"]
    return run, evidence_ids[1]


@pytest.mark.parametrize(("role", "report_mean", "expected", "method"), [
    (None, False, 10, "range_midpoint"),
    ("observation", False, 10, "range_midpoint"),
    (None, True, 9, "source_point"),
    ("observation", True, 9, "source_point"),
])
def test_observed_thickness_reaches_scientific_column_and_projected_provenance(
    tmp_path, role, report_mean, expected, method,
):
    run, evidence_id = make_range_run(tmp_path, role=role, report_mean=report_mean)
    payload = json.loads((run / "35_tables.json").read_text(encoding="utf-8"))
    html = (run / "35_tables.html").read_text(encoding="utf-8")
    data = json.loads(re.search(r'<script type="application/json" id="runData">(.*?)</script>', html, re.S)[1])
    assert len(payload["tables"]) == 35
    assert payload["tables"][TABLE]["rows"][0][FIELD] == expected
    projected = data["projection"]["tables"]
    assert projected[TABLE]["rows"][0][FIELD] == expected
    provenance = next(row for row in projected["material.Quality_Tag_Provenance"]["rows"]
                      if row["Field_Name"] == FIELD)
    assert (provenance["Lower_Value"], provenance["Upper_Value"]) == (8, 12)
    assert provenance["Scalar_Method"] == method and provenance["Value_Qualifier"] == "range"
    assert provenance["Normalized_Unit"] in ("um", "µm", "μm")
    assert provenance["Raw_Value"] == RAW_RANGE
    snapshot = build_candidate_snapshot(run)
    staged = next(f for row in snapshot["records"] for f in row["fields"]
                  if f["qualified_field_name"] == f"{TABLE}.{FIELD}")
    assert (staged["lower_value"], staged["upper_value"], staged["normalized_value"]) == (8, 12, expected)
    assert staged["scalar_method"] == method and staged["evidence_ids"] == [evidence_id]
    link = data["links"][TABLE][0]["fields"][FIELD]
    assert link["raw"] == RAW_RANGE and link["ids"] == [evidence_id]
    assert link["scalar_method"] == method
    anchor = data["pdf"]["anchors"][evidence_id]
    assert anchor["page"] == 1 and anchor["value_rects"][RAW_RANGE]


def test_instrument_scan_never_creates_a_layer_thickness_midpoint(tmp_path):
    run, _ = make_range_run(tmp_path, role="scan_span")
    tables = json.loads((run / "35_tables.json").read_text(encoding="utf-8"))["tables"]
    sample, = tables[TABLE]["rows"]
    assert sample["Growth_Method"] == "MBE" and sample[FIELD] is None
