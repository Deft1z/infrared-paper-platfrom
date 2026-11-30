import hashlib
import json
from pathlib import Path
from urllib.parse import unquote

import pymupdf

from infrared_extraction.pdf_highlight import prepare_pdf_evidence


def test_repeated_text_and_parser_offsets_do_not_create_false_pdf_highlights(tmp_path: Path):
    source = tmp_path / "article.pdf"
    repeated = "The same experimental conditions were applied."
    unique = "Only sample B was measured at a bias of five millivolts."
    with pymupdf.open() as doc:
        for _ in range(2):
            page = doc.new_page()
            page.insert_text((40, 70), repeated)
        page.insert_text((40, 110), unique)
        page.set_rotation(90)
        doc.save(source)
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    inventory = {"paper_dir": str(tmp_path), "files": [
        {"role": "primary_pdf", "relative_path": source.name, "sha256": digest}
    ]}
    (tmp_path / "document_inventory.json").write_text(json.dumps(inventory), encoding="utf-8")
    result = prepare_pdf_evidence(tmp_path, tmp_path / "review.html", [
        {"evidence_id": "unique", "text": unique, "parser_page_index": 0},
        {"evidence_id": "repeated", "text": repeated, "parser_page_index": 1},
        {"evidence_id": "supplement", "text": unique, "source_document": "supplement.pdf"},
    ], {"unique": ["sample B", "bias", "millivolts", "millivolt", "experimental"]})
    assert set(result["anchors"]) == {"unique"}
    anchor = result["anchors"]["unique"]
    assert anchor["page"] == 2 and anchor["precision"] == "text"
    assert set(anchor["value_rects"]) == {"sample B", "bias", "millivolts"}
    assert (tmp_path / unquote(anchor["preview_url"])).is_file()
    with pymupdf.open(tmp_path / unquote(result["pdf_url"])) as copy:
        assert not list(copy[0].annots())
        page = copy[1]
        assert [annot.info["content"] for annot in page.annots()] == ["unique"]
        assert all(page.rect.contains(pymupdf.Rect(r)) for r in anchor["rects"])
    assert hashlib.sha256(source.read_bytes()).hexdigest() == digest
    inventory["files"][0]["sha256"] = "mismatched-source"
    (tmp_path / "document_inventory.json").write_text(json.dumps(inventory), encoding="utf-8")
    assert not prepare_pdf_evidence(tmp_path, tmp_path / "review.html", [{"text": unique}])["pdf_url"]
