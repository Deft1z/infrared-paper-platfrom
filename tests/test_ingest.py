from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import pymupdf

from infrared_extraction.ingest import ingest_paper


def make_paper(tmp_path: Path) -> Path:
    paper = tmp_path / "paper-001"
    (paper / "images").mkdir(parents=True)
    with pymupdf.open() as document:
        document.new_page().insert_text((30, 40), "Methods\nHgCdTe was grown by MBE.")
        document.new_page().insert_text((30, 40), "Growth conditions\nDevice structure")
        document.save(paper / "paper.pdf")
    (paper / "images" / "figure.png").write_bytes(b"fixture-image")
    payload = {
        "title": "Fixture paper",
        "paragraphs": [
            {
                "type": "body_div",
                "paragraph_idx": 0,
                "pagenum": 0,
                "head": "Methods",
                "paragraph": "Methods",
            },
            {
                "type": "body_div",
                "paragraph_idx": 1,
                "pagenum": 0,
                "head": "",
                "paragraph": "HgCdTe was grown by MBE.",
            },
            {
                "type": "body_table_div",
                "paragraph_idx": 2,
                "pagenum": 1,
                "head": "",
                "paragraph": ["Growth conditions"],
                "html": "<table><tr><th>Temperature</th><th>Time</th></tr><tr><td>190 C</td><td>1 h</td></tr></table>",
            },
            {
                "type": "body_figure_div",
                "paragraph_idx": 3,
                "pagenum": 1,
                "head": "Fig. 1",
                "paragraph": ["Device structure"],
                "path": "images/figure.png",
                "poly": [1, 2, 3, 4],
            },
            {
                "type": "body_div",
                "paragraph_idx": 4,
                "pagenum": 1,
                "head": "",
                "paragraph": "Text following the figure.",
            },
        ],
    }
    (paper / "article.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8"
    )
    return paper


class IngestTests(unittest.TestCase):
    def test_pdf_gate_detects_broken_source_and_accepts_valid_pdf(self) -> None:
        from scripts.audit_source_quality_gate import inspect_pdf_file

        with tempfile.TemporaryDirectory() as directory:
            pdf = make_paper(Path(directory)) / "paper.pdf"
            self.assertEqual(inspect_pdf_file(pdf), {"file": "paper.pdf", "status": "readable", "pages": 2})
            pdf.write_bytes(b"%PDF-1.4\nfixture")
            self.assertEqual(inspect_pdf_file(pdf)["status"], "unreadable")

    def test_ingest_is_stable_and_non_destructive(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            paper = make_paper(tmp_path)
            source_before = {
                path.relative_to(paper): path.read_bytes()
                for path in paper.rglob("*")
                if path.is_file()
            }
            first_out = tmp_path / "run-1"
            second_out = tmp_path / "run-2"

            first = ingest_paper(paper, first_out)
            second = ingest_paper(paper, second_out)

            self.assertEqual(first.inventory_count, 3)
            self.assertEqual(first.evidence_count, 5)
            self.assertEqual(second.evidence_count, first.evidence_count)
            first_ids = [
                json.loads(line)["evidence_id"]
                for line in (first_out / "evidence_blocks.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
            ]
            second_ids = [
                json.loads(line)["evidence_id"]
                for line in (second_out / "evidence_blocks.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
            ]
            self.assertEqual(first_ids, second_ids)
            self.assertEqual(len(first_ids), len(set(first_ids)))
            self.assertEqual(
                source_before,
                {
                    path.relative_to(paper): path.read_bytes()
                    for path in paper.rglob("*")
                    if path.is_file()
                },
            )

    def test_output_captures_table_and_figure_locations(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            paper = make_paper(tmp_path)
            output = tmp_path / "run"
            ingest_paper(paper, output)
            blocks = [
                json.loads(line)
                for line in (output / "evidence_blocks.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
            ]

            table = next(block for block in blocks if block["source_type"] == "table")
            figure = next(block for block in blocks if block["source_type"] == "figure")
            self.assertEqual(table["source_locator"], "table@paragraph_idx=2")
            self.assertEqual(table["table_rows"][1], ["190 C", "1 h"])
            inherited = next(
                block for block in blocks if block["text"] == "HgCdTe was grown by MBE."
            )
            self.assertEqual(inherited["section"], "Methods")
            self.assertEqual(figure["source_locator"], "Fig. 1")
            self.assertEqual(figure["section"], "Methods")
            self.assertEqual(figure["image_path"], "images/figure.png")
            self.assertEqual(figure["image_polygon"], [1, 2, 3, 4])
            after_figure = next(
                block for block in blocks if block["text"] == "Text following the figure."
            )
            self.assertEqual(after_figure["section"], "Methods")

    def test_unreferenced_image_assets_are_preserved_as_figure_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            paper = make_paper(tmp_path)
            (paper / "images" / "figure-not-linked.png").write_bytes(b"fixture-image")
            output = tmp_path / "run"
            ingest_paper(paper, output)
            blocks = [
                json.loads(line)
                for line in (output / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            orphan = next(item for item in blocks if item.get("image_path") == "images/figure-not-linked.png")
            self.assertEqual(orphan["source_type"], "figure")
            self.assertTrue(orphan["metadata"]["unreferenced_image_asset"])

    def test_multiple_captions_are_split_and_image_link_is_left_unresolved(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            paper = make_paper(tmp_path)
            article_path = paper / "article.json"
            article = json.loads(article_path.read_text(encoding="utf-8"))
            article["paragraphs"][3]["head"] = "Fig. 6"
            article["paragraphs"][3]["paragraph"] = [
                "Fig. 6. Thermal image from the SWIR array.",
                "Fig. 7. Spectral response of the NIR device.",
            ]
            article_path.write_text(json.dumps(article), encoding="utf-8")

            output = tmp_path / "run"
            ingest_paper(paper, output)
            blocks = [
                json.loads(line)
                for line in (output / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            figures = [block for block in blocks if block["paragraph_index"] == 3 and block["source_type"] == "figure"]
            captions = [block for block in figures if block.get("metadata", {}).get("caption_role") == "caption_text"]
            image = next(block for block in figures if block.get("image_path"))

            self.assertEqual([block["source_locator"] for block in captions], ["Fig. 6", "Fig. 7"])
            self.assertTrue(all(block.get("image_path") is None for block in captions))
            self.assertEqual(image["text"], "")
            self.assertEqual(image["source_locator"], "figure_image@paragraph_idx=3")
            self.assertEqual(image["metadata"]["caption_association_status"], "ambiguous_multiple_captions")
            self.assertEqual(image["metadata"]["caption_candidates"], ["Fig. 6", "Fig. 7"])

    def test_concatenated_caption_heads_split_without_splitting_inline_figure_reference(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            paper = make_paper(tmp_path)
            article_path = paper / "article.json"
            article = json.loads(article_path.read_text(encoding="utf-8"))
            article["paragraphs"][3]["head"] = "Fig. 6"
            article["paragraphs"][3]["paragraph"] = (
                "Fig. 6. Thermal image. Fig. 7. Spectral response. "
                "The earlier study is discussed in Fig. 3."
            )
            article_path.write_text(json.dumps(article), encoding="utf-8")

            output = tmp_path / "run"
            ingest_paper(paper, output)
            blocks = [
                json.loads(line)
                for line in (output / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            captions = [
                block for block in blocks
                if block["paragraph_index"] == 3 and block["source_type"] == "figure"
                and block.get("metadata", {}).get("caption_role") == "caption_text"
            ]
            self.assertEqual([block["source_locator"] for block in captions], ["Fig. 6", "Fig. 7"])
            self.assertIn("discussed in Fig. 3", captions[1]["text"])

    def test_hash_guarded_override_links_the_selected_caption_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            paper = make_paper(tmp_path)
            article_path = paper / "article.json"
            article = json.loads(article_path.read_text(encoding="utf-8"))
            article["paragraphs"][3]["head"] = "Fig. 6"
            article["paragraphs"][3]["paragraph"] = [
                "Fig. 6. Thermal image from the SWIR array.",
                "Fig. 7. Spectral response of the NIR device.",
            ]
            article_path.write_text(json.dumps(article), encoding="utf-8")
            image_path = paper / "images" / "figure.png"
            import hashlib
            image_hash = hashlib.sha256(image_path.read_bytes()).hexdigest()
            override = {
                "version": 1,
                "links": [{
                    "decision_id": "fixture-visual-review-1",
                    "paper_id": paper.name,
                    "paragraph_idx": 3,
                    "image_path": "images/figure.png",
                    "image_sha256": image_hash,
                    "caption_label": "Fig. 7",
                    "expected_caption_text": "Fig. 7. Spectral response of the NIR device.",
                    "rationale": "Fixture visual review confirms the crop is the spectral-response plot.",
                }],
            }

            output = tmp_path / "run"
            ingest_paper(paper, output, figure_link_overrides=override)
            blocks = [
                json.loads(line)
                for line in (output / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            figures = [block for block in blocks if block["paragraph_index"] == 3 and block["source_type"] == "figure"]
            linked = next(block for block in figures if block.get("image_path"))
            fig6 = next(block for block in figures if block["source_locator"] == "Fig. 6")

            self.assertEqual(linked["source_locator"], "Fig. 7")
            self.assertEqual(linked["text"], "Fig. 7. Spectral response of the NIR device.")
            self.assertEqual(linked["metadata"]["caption_association_status"], "manually_verified")
            self.assertEqual(linked["metadata"]["caption_link_decision_id"], "fixture-visual-review-1")
            self.assertIsNone(fig6.get("image_path"))
            manifest = json.loads((output / "run_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(len(manifest["figure_link_adjudication"]["applied"]), 1)

    def test_adjacent_single_caption_figures_keep_their_own_image_links(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            paper = make_paper(tmp_path)
            (paper / "images" / "figure-2.png").write_bytes(b"second-fixture-image")
            article_path = paper / "article.json"
            article = json.loads(article_path.read_text(encoding="utf-8"))
            first = article["paragraphs"][3]
            first["head"] = "Fig. 1"
            first["paragraph"] = ["Fig. 1. First device image."]
            second = dict(first)
            second.update({
                "paragraph_idx": 4,
                "head": "Fig. 2",
                "paragraph": ["Fig. 2. Second spectral plot."],
                "path": "images/figure-2.png",
                "poly": [5, 6, 7, 8],
            })
            article["paragraphs"].insert(4, second)
            article_path.write_text(json.dumps(article), encoding="utf-8")

            output = tmp_path / "run"
            ingest_paper(paper, output)
            blocks = [
                json.loads(line)
                for line in (output / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            figures = [block for block in blocks if block["source_type"] == "figure" and block.get("image_path")]
            self.assertEqual(
                [(block["source_locator"], block["image_path"], block["text"]) for block in figures],
                [
                    ("Fig. 1", "images/figure.png", "Fig. 1. First device image."),
                    ("Fig. 2", "images/figure-2.png", "Fig. 2. Second spectral plot."),
                ],
            )


if __name__ == "__main__":
    unittest.main()
