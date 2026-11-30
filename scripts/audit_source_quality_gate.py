#!/usr/bin/env python3
"""Audit PDF integrity and the parsed evidence of one paper."""
from __future__ import annotations

import argparse
import json
import re
import pymupdf
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


OCR_PATTERNS = [
    ("OCR_SUSPECT_WORD", re.compile(r"\b(?:difusion|difussion|interdifusion|Oor)\b", re.I)),
    ("OCR_SUSPECT_RELATION", re.compile(r"\\(?:angle|leq|geq)\b|\b(?:temperature|temperatures|T)\s+(?:angle|leq|geq)\b", re.I)),
    ("OCR_REPLACEMENT_CHARACTER", re.compile("�")),
    ("OCR_BROKEN_SYMBOL_SEQUENCE", re.compile(r"(?:Ã|Â|â€™|â€“|â€”|âˆ)")),
]
NUMERIC_UNIT = re.compile(
    r"(?<![A-Za-z])(?:\d+(?:\.\d+)?|\.\d+)\s*(?:°?C|K|eV|keV|MeV|μm|um|nm|cm|mm|A/W|W|Hz|s|h|Pa|T|V|Ω|ohm|%)\b",
    re.I,
)


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def as_text(value: Any) -> str:
    if isinstance(value, list):
        return " ".join(str(x) for x in value if x is not None)
    return "" if value is None else str(value)


def compact(value: str) -> str:
    return re.sub(r"[^0-9a-zA-Z\u3400-\u9fff]+", "", value).lower()


def kind_of(item: dict[str, Any]) -> str | None:
    typ = str(item.get("type") or "")
    if typ == "body_figure_div":
        return "figure"
    if typ == "body_table_div":
        return "table"
    if typ == "body_formula_div":
        return "formula"
    if as_text(item.get("paragraph")).strip():
        return "paragraph"
    return None


def source_items(article: dict[str, Any]) -> list[dict[str, Any]]:
    output = []
    for raw in article.get("paragraphs", []) or []:
        if not isinstance(raw, dict):
            continue
        typ = kind_of(raw)
        if typ:
            item = dict(raw)
            item["_source_type"] = typ
            output.append(item)
    return output


def source_markdown(source_dir: Path, paper_id: str) -> Path | None:
    preferred = source_dir / f"{paper_id}.md"
    if preferred.is_file():
        return preferred
    files = sorted(source_dir.glob("*.md"))
    return files[0] if files else None


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    if not path.is_file():
        return rows
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            row["_line_no"] = line_no
            rows.append(row)
        except json.JSONDecodeError as exc:
            rows.append({"_line_no": line_no, "_parse_error": str(exc)})
    return rows


def inspect_pdf_file(path: Path) -> dict[str, Any]:
    """Open the local PDF and verify that its pages can actually be read."""
    try:
        with pymupdf.open(path) as document:
            if not document.is_pdf or document.needs_pass or not document.page_count:
                return {"file": path.name, "status": "unreadable", "error": "Not a readable, unlocked PDF with pages"}
            for page in document:
                page.get_contents()
            return {"file": path.name, "status": "readable", "pages": document.page_count}
    except (OSError, RuntimeError, ValueError) as exc:
        return {"file": path.name, "status": "unreadable", "error": str(exc)}


def flag(flags: list[dict[str, Any]], code: str, severity: str, message: str, **extra: Any) -> None:
    item = {"code": code, "severity": severity, "message": message}
    item.update(extra)
    flags.append(item)


def inspect_text(items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[int, set[str]]]:
    flags: list[dict[str, Any]] = []
    by_index: dict[int, set[str]] = defaultdict(set)
    for item in items:
        idx = item.get("paragraph_idx")
        text = as_text(item.get("paragraph")) or as_text(item.get("latex"))
        for code, pattern in OCR_PATTERNS:
            if pattern.search(text):
                by_index[int(idx)].add(code)
                flag(flags, code, "warning", f"Possible parser/OCR anomaly in paragraph_idx={idx}.",
                     paragraph_index=idx, excerpt=text[:300])
        if NUMERIC_UNIT.search(text) and any(x in text for x in ("\\mathbf", "\\mathrm", "^{", "_{")):
            by_index[int(idx)].add("MATH_UNIT_REVIEW")
            flag(flags, "MATH_UNIT_REVIEW", "info",
                 f"Scientific notation/unit markup needs visual confirmation in paragraph_idx={idx}.",
                 paragraph_index=idx, excerpt=text[:300])
    return flags, by_index


def inspect(paper_id: str, source_dir: Path, run_dir: Path) -> dict[str, Any]:
    flags: list[dict[str, Any]] = []
    article_path = source_dir / "article.json"
    md_path = source_markdown(source_dir, paper_id)
    pdfs = sorted(list(source_dir.glob("*.pdf")) + list(source_dir.glob("*.PDF")))
    pdf_checks = [inspect_pdf_file(path) for path in pdfs]
    image_dir = source_dir / "images"
    images = sorted(p for p in image_dir.iterdir() if p.is_file()) if image_dir.is_dir() else []
    evidence_path = run_dir / "evidence_blocks.jsonl"

    resources = {
        "article_json": article_path.is_file(),
        "markdown": md_path is not None,
        "markdown_name": md_path.name if md_path else None,
        "pdf_count": len(pdfs),
        "pdf_names": [p.name for p in pdfs],
        "pdf_checks": pdf_checks,
        "image_count": len(images),
        "content_list_process": (source_dir / "content_list_process.json").is_file(),
    }

    article: dict[str, Any] = {}
    items: list[dict[str, Any]] = []
    if not article_path.is_file():
        flag(flags, "NO_ARTICLE_JSON", "warning", "article.json is absent; fallback source precedence is required.")
    else:
        try:
            article = load(article_path)
            items = source_items(article)
        except (OSError, json.JSONDecodeError) as exc:
            flag(flags, "INVALID_ARTICLE_JSON", "error", f"article.json cannot be parsed: {exc}")

    evidence = read_jsonl(evidence_path)
    if not evidence_path.is_file():
        flag(flags, "MISSING_EVIDENCE_BLOCKS", "error", "evidence_blocks.jsonl is missing.")
    if any("_parse_error" in row for row in evidence):
        flag(flags, "INVALID_EVIDENCE_JSONL", "error", "At least one evidence block is invalid JSON.")

    source_by_idx = {item.get("paragraph_idx"): item for item in items}
    evidence_by_idx: dict[Any, list[dict[str, Any]]] = defaultdict(list)
    for row in evidence:
        if "paragraph_index" in row:
            evidence_by_idx[row["paragraph_index"]].append(row)
    sort_index = lambda value: (value is None, str(value))
    missing = sorted(set(source_by_idx) - set(evidence_by_idx), key=sort_index)
    extra = sorted(
        (idx for idx in set(evidence_by_idx) - set(source_by_idx) if idx is not None),
        key=sort_index,
    )
    if missing:
        flag(flags, "EVIDENCE_MISSING_SOURCE_OBJECT", "error",
             f"{len(missing)} source objects have no evidence block.", paragraph_indices=missing[:50])
    if extra:
        flag(flags, "EVIDENCE_EXTRA_SOURCE_OBJECT", "warning",
             f"{len(extra)} evidence blocks have no matching source object.", paragraph_indices=extra[:50])

    expected_types = Counter(item["_source_type"] for item in items)
    actual_indexed_types = Counter(
        row.get("source_type")
        for row in evidence
        if "_parse_error" not in row and row.get("paragraph_index") is not None
    )
    accepted_types = {
        "paragraph": {"paragraph"},
        "table": {"table"},
        "figure": {"figure"},
        # The current evidence builder represents formula images as either a
        # paragraph block or a figure block, while retaining the source index.
        "formula": {"paragraph", "figure"},
    }
    incompatible = []
    for idx, item in source_by_idx.items():
        observed = {row.get("source_type") for row in evidence_by_idx.get(idx, [])}
        if observed and not (observed & accepted_types.get(item["_source_type"], {item["_source_type"]})):
            incompatible.append({"paragraph_index": idx, "expected": item["_source_type"], "actual": sorted(observed)})
    if incompatible:
        flag(flags, "EVIDENCE_TYPE_NOT_COMPATIBLE", "warning",
             "Some indexed evidence blocks do not represent the source object type.",
             objects=incompatible[:50])

    ids = [row.get("evidence_id") for row in evidence if row.get("evidence_id")]
    duplicates = sorted(k for k, v in Counter(ids).items() if v > 1)
    if duplicates:
        flag(flags, "DUPLICATE_EVIDENCE_ID", "error", "Evidence IDs are not unique.", evidence_ids=duplicates)

    text_flags, item_flags = inspect_text(items)
    flags.extend(text_flags)

    article_image_paths = {
        str(item["path"]).replace("\\", "/").lstrip("./")
        for item in items if item.get("path")
    }
    evidence_image_paths = {
        str(row["image_path"]).replace("\\", "/").lstrip("./")
        for row in evidence if row.get("image_path")
    }
    for row in evidence:
        if row.get("image_path") and not (source_dir / row["image_path"]).is_file():
            flag(flags, "MISSING_IMAGE_ASSET", "error",
                 f"Image referenced by evidence is missing: {row['image_path']}",
                 evidence_id=row.get("evidence_id"))
        if not row.get("source_locator"):
            flag(flags, "MISSING_SOURCE_LOCATOR", "error",
                 "Evidence block has no source_locator.", evidence_id=row.get("evidence_id"))
    indexed_evidence = [row for row in evidence if row.get("paragraph_index") is not None]
    if not article_path.is_file() and not md_path and not pdfs:
        flag(flags, "NO_READABLE_SOURCE", "error", "No PDF, article.json, or Markdown source is available.")
    if pdfs:
        page_gaps = [row.get("evidence_id") for row in indexed_evidence if row.get("pdf_page_number") is None]
        bbox_gaps = [row.get("evidence_id") for row in indexed_evidence if row.get("pdf_bbox") is None]
        if page_gaps:
            flag(flags, "PDF_PAGE_LOCATOR_GAP", "warning",
                 f"{len(page_gaps)} indexed evidence blocks have no calibrated PDF page number.",
                 evidence_ids=page_gaps[:100])
        if bbox_gaps:
            flag(flags, "PDF_BBOX_LOCATOR_GAP", "info",
                 f"{len(bbox_gaps)} indexed evidence blocks have no PDF bounding box.",
                 evidence_ids=bbox_gaps[:100])
    unrepresented = sorted(article_image_paths - evidence_image_paths)
    if unrepresented:
        flag(flags, "IMAGE_NOT_IN_EVIDENCE_LAYER", "warning",
             f"{len(unrepresented)} article image references are not in the evidence layer.",
             paths=unrepresented)

    if pdfs:
        for pdf_check in pdf_checks:
            if pdf_check.get("status") in {"unreadable", "error"}:
                flag(flags, "PDF_UNREADABLE", "error",
                     f"PDF integrity check failed for {pdf_check['file']}.", **pdf_check)
        flag(flags, "PDF_PRESENT_UNVERIFIED", "info",
             "PDF exists, but this run does not claim independent visual PDF verification.",
             pdf_names=[p.name for p in pdfs])
    else:
        flag(flags, "NO_PDF_SOURCE", "warning",
             "No PDF exists; PDF-level fidelity and page coordinates cannot be verified.")
    if md_path is None:
        flag(flags, "MISSING_MARKDOWN", "warning", "Markdown fallback is missing.")
    markdown_compact = compact(md_path.read_text(encoding="utf-8", errors="replace")) if md_path else ""
    markdown_gap_indices = []
    for item in items:
        if item.get("_source_type") != "paragraph":
            continue
        raw_text = as_text(item.get("paragraph"))
        probe = compact(raw_text)
        if len(probe) >= 80 and markdown_compact and probe[:80] not in markdown_compact and probe[-80:] not in markdown_compact:
            markdown_gap_indices.append(item.get("paragraph_idx"))
    if markdown_gap_indices:
        flag(flags, "ARTICLE_MARKDOWN_TEXT_GAP", "warning",
             f"{len(markdown_gap_indices)} article paragraphs are not found in the Markdown fallback.",
             paragraph_indices=markdown_gap_indices[:100])

    evidence_text_mismatches = []
    for idx, item in source_by_idx.items():
        raw_text = as_text(item.get("paragraph")) or as_text(item.get("latex"))
        probe = compact(raw_text)
        if len(probe) < 80:
            continue
        matching_rows = evidence_by_idx.get(idx, [])
        if item.get("_source_type") == "formula" and any(row.get("image_path") for row in matching_rows):
            continue
        joined = compact(" ".join(as_text(row.get("text")) for row in matching_rows))
        if not joined or (probe[:80] not in joined and probe[-80:] not in joined):
            evidence_text_mismatches.append(idx)
    if evidence_text_mismatches:
        flag(flags, "EVIDENCE_TEXT_MISMATCH", "warning",
             f"{len(evidence_text_mismatches)} indexed source objects do not text-match their evidence blocks.",
             paragraph_indices=evidence_text_mismatches[:100])
    if items and any(item.get("pagenum") is None for item in items):
        flag(flags, "PARSER_PAGE_GAP", "warning", "Some source objects have no parser page index.")

    severity = Counter(x["severity"] for x in flags)
    warning_codes = {x["code"] for x in flags if x["severity"] == "warning"}
    limited_only = bool(warning_codes) and warning_codes <= {"NO_PDF_SOURCE", "PDF_PAGE_LOCATOR_GAP"}
    status = "blocked" if severity.get("error", 0) else (
        "review_required" if severity.get("warning", 0) and not limited_only else
        ("pass_limited" if limited_only else "pass")
    )
    if article_path.is_file():
        fidelity = "pdf_available_unverified" if pdfs else "structured_text_only_no_pdf"
    elif md_path:
        fidelity = "markdown_only_no_article_json"
    elif pdfs:
        fidelity = "pdf_only_unstructured"
    else:
        fidelity = "missing_structured_source"

    annotated = []
    for row in evidence:
        if "_parse_error" in row:
            annotated.append(row)
            continue
        copy = dict(row)
        idx = row.get("paragraph_index")
        block_flags = sorted(item_flags.get(idx, set())) if isinstance(idx, int) else []
        copy["quality_gate"] = {
            "source_fidelity": fidelity,
            "status": "review_required" if block_flags else ("blocked" if status == "blocked" else status),
            "ocr_suspect": any(x.startswith("OCR_") for x in block_flags),
            "flags": block_flags,
            "visual_review_required": bool(block_flags) or row.get("source_type") in {"figure", "table"} or bool(row.get("image_path")),
        }
        annotated.append(copy)

    return {
        "paper_id": paper_id,
        "source_dir": str(source_dir),
        "run_dir": str(run_dir),
        "checked_at": now(),
        "resources": resources,
        "parser": {
            "evidence_source_artifact": "article.json",
            "source_precedence": "article.json_structured_then_markdown_fallback",
        },
        "quality_gate": {
            "status": status,
            "source_fidelity": fidelity,
            "severity_counts": dict(severity),
            "flags": flags,
            "rule": "This gate never auto-corrects a scientific value; flags are routed to visual/manual review.",
        },
        "counts": {
            "article_source_objects": len(items),
            "evidence_blocks": len([x for x in evidence if "_parse_error" not in x]),
            "article_type_counts": dict(expected_types),
            "evidence_type_counts": dict(actual_indexed_types),
            "supplemental_evidence_blocks": len([x for x in evidence if x.get("paragraph_index") is None and "_parse_error" not in x]),
            "missing_evidence_objects": len(missing),
            "extra_evidence_objects": len(extra),
            "duplicate_evidence_ids": len(duplicates),
            "paragraphs_with_ocr_or_symbol_flags": len(item_flags),
            "ocr_suspect_paragraphs": sum(any(code.startswith("OCR_") for code in codes) for codes in item_flags.values()),
            "math_unit_review_paragraphs": sum("MATH_UNIT_REVIEW" in codes for codes in item_flags.values()),
            "article_image_references": len(article_image_paths),
            "evidence_image_references": len(evidence_image_paths),
            "source_images": len(images),
            "markdown_text_gap_objects": len(markdown_gap_indices),
            "evidence_text_mismatch_objects": len(evidence_text_mismatches),
        },
        "evidence_blocks_quality": annotated,
    }


def write_outputs(result: dict[str, Any], run_dir: Path) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    annotated = result.pop("evidence_blocks_quality")
    (run_dir / "source_quality_gate.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    with (run_dir / "evidence_blocks_quality.jsonl").open("w", encoding="utf-8") as f:
        for row in annotated:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    map_path = run_dir / "evidence_map.json"
    if map_path.is_file():
        try:
            evidence_map = load(map_path)
            qualities = {x.get("evidence_id"): x.get("quality_gate", {}) for x in annotated if x.get("evidence_id")}
            for evidence_id, value in evidence_map.items():
                value["quality_gate"] = qualities.get(evidence_id, {"status": "unmapped"})
            (run_dir / "evidence_map_quality.json").write_text(
                json.dumps(evidence_map, ensure_ascii=False, indent=2), encoding="utf-8")
        except (OSError, json.JSONDecodeError):
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Check the source package of one extraction run.")
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--paper-id", required=True)
    parser.add_argument("--run-dir", type=Path, required=True)
    args = parser.parse_args()
    result = inspect(args.paper_id, args.source_root / args.paper_id, args.run_dir)
    write_outputs(result, args.run_dir)
    print(json.dumps({"paper_id": args.paper_id, "run_dir": str(args.run_dir),
                      "quality_gate": result["quality_gate"]}, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
