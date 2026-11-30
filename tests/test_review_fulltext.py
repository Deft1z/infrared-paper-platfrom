import hashlib
import json

from infrared_extraction.run_review import _document_reader


def test_reader_preserves_unassigned_text_and_blocks_in_source_order(tmp_path):
    article = {
        "abstracts": "A source abstract.",
        "paragraphs": [
            {"paragraph_idx": 0, "type": "body_div", "text_level": 1, "paragraph": "Introduction"},
            {"paragraph_idx": 1, "type": "body_div", "paragraph": "Never used for extraction."},
            {"paragraph_idx": 2, "type": "body_figure_div", "paragraph": ["Figure A", "Figure B"]},
        ],
        "references": [{"ref_text": "An original bibliographic entry."}],
    }
    path = tmp_path / "article.json"
    path.write_text(json.dumps(article), encoding="utf-8")
    item = {"relative_path": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    blocks = [{"evidence_id": eid, "paragraph_index": i, "source_artifact": path.name}
              for eid, i in [("fig-a", 2), ("intro", 0), ("fig-b", 2)]]
    reader = _document_reader(tmp_path, {"files": [item]}, blocks)
    assert reader["abstract"] == article["abstracts"]
    assert reader["passages"][0] == {"heading": "Introduction", "ids": ["intro"]}
    assert reader["passages"][1]["text"] == "Never used for extraction."
    assert reader["passages"][2]["ids"] == ["fig-a", "fig-b"]
    assert reader["references"] == ["An original bibliographic entry."]

    path.write_text('{"abstracts": "Different edition"}', encoding="utf-8")
    changed = _document_reader(tmp_path, {"files": [item]}, blocks)
    assert not changed["abstract"]
    assert [p["ids"] for p in changed["passages"]] == [["fig-a"], ["intro"], ["fig-b"]]
