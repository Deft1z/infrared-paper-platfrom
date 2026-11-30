"""Render one persisted run, preserving field- and record-level evidence separately."""
from __future__ import annotations

import json
import hashlib
import re
from collections import defaultdict
from pathlib import Path

from infrared_extraction.paths import resource_root
from infrared_extraction.persistence.numeric_evidence import numeric_evidence


def _read(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else default


def _rows(path: Path):
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]


def _asset_url(directory: Path, name):
    if not name:
        return None
    path = (directory / str(name)).resolve()
    if not path.is_relative_to(directory.resolve()) or not path.is_file():
        return None
    return path.as_uri()


def _record_index(directory: Path):
    index = defaultdict(list)
    path = directory / "candidate_reconciliation.json"
    if path.is_file():
        candidates = _read(path, {}).get("records", [])
        for item in candidates:
            record = item["record"]
            task = item.get("source_task") or (item.get("metadata") or {}).get("source_task")
            index[(task, record.get("target_table"), record.get("record_temp_id"), record.get("owner_entity_id"))].append(record)
    else:
        for path in sorted((directory / "tasks").glob("*/result.json")):
            result = _read(path, {})
            for record in result.get("records", []):
                index[(result.get("task_id"), record.get("target_table"), record.get("record_temp_id"), record.get("owner_entity_id"))].append(record)
    return index


def _link_rows(tables, directory: Path):
    index = _record_index(directory)
    linked = {}
    for name, table in tables.items():
        metadata = table.get("row_metadata", [])
        result = []
        for i, row in enumerate(table["rows"]):
            meta = metadata[i] if i < len(metadata) else {}
            key = (meta.get("source_task"), name, meta.get("record_temp_id"), meta.get("owner_temporary_id"))
            matches = index.get(key, [])
            record = matches[0] if key[2] and len(matches) == 1 else {}
            fields = {}
            for field in table["columns"]:
                claim = (record.get("fields") or {}).get(field) or {}
                ids = list((meta.get("field_evidence_ids") or {}).get(field, []))
                if claim.get("status") != "not_reported":
                    ids.extend(claim.get("evidence_ids") or [])
                if ids:
                    observations = (meta.get("numeric_fields") or {}).get(field, [])
                    support = dict(observations[0]) if observations else numeric_evidence(claim)
                    fields[field] = {
                        **support, "ids": list(dict.fromkeys(ids)), "raw": support.get("raw", claim.get("raw_value")),
                    }
                    if len(observations) > 1:
                        fields[field]["observations"] = observations
            record_ids = [*(record.get("applicability_evidence_ids") or []), *(meta.get("source_evidence_ids") or [])]
            if name.endswith(".Quality_Tag_Provenance"):
                # The legacy exporter persisted the evidence identifier in Notes,
                # bound to this particular provenance row.
                record_ids.extend(re.findall(r"\bevidence_id=(EV-[a-zA-Z0-9_-]+)", str(row.get("Notes") or "")))
            result.append({"fields": fields, "context": list(dict.fromkeys(record_ids))})
        linked[name] = result
    return linked


def _document_reader(source_dir, inventory, blocks):
    """Use the run's source edition for reading, including text with no extracted claim."""
    files = {item["relative_path"]: item for item in inventory.get("files", [])}

    def source_bytes(name):
        record = files.get(name)
        if not record or not _asset_url(source_dir, name):
            return None
        content = (source_dir / name).read_bytes()
        if record.get("sha256") and hashlib.sha256(content).hexdigest() != record["sha256"]:
            return None
        return content

    def source_json(name):
        raw = source_bytes(name)
        if not raw:
            return {}
        try:
            doc = json.loads(raw)
        except (ValueError, UnicodeError):
            return {}
        return doc if isinstance(doc, dict) else {}

    article = source_json("article.json")
    metadata = source_json("record.json").get("article")
    if not isinstance(metadata, dict):
        metadata = {}
    passages = []
    by_index = defaultdict(list)
    remaining = {b["evidence_id"]: b for b in blocks}
    for b in blocks:
        if b.get("source_artifact") == "article.json":
            by_index[b.get("paragraph_index")].append(b["evidence_id"])
    for i, paragraph in enumerate(article.get("paragraphs") or []):
        if not isinstance(paragraph, dict) or not paragraph:
            continue
        index = paragraph.get("paragraph_idx")
        ids = [eid for eid in by_index.get(index if isinstance(index, int) else i, []) if eid in remaining]
        text = paragraph.get("paragraph") or paragraph.get("latex") or ""
        if isinstance(text, list):
            text = "\n".join(str(s) for s in text if s)
        heading = str(text).strip() if paragraph.get("text_level") and paragraph.get("type") == "body_div" else None
        if ids:
            for eid in ids:
                remaining.pop(eid)
            passages.append({"ids": ids, "heading": heading})
        elif text or paragraph.get("path") or paragraph.get("html"):
            passages.append({"text": str(text), "heading": heading,
                             "image": _asset_url(source_dir, paragraph.get("path")),
                             "table_text": re.sub("<[^>]+>", " ", str(paragraph.get("html", "")))})
    for eid, block in remaining.items():
        group = block.get("section")
        passages.append({"ids": [eid], "heading": group if group and group == block.get("text") else None})
    markdown = next((key for key, item in files.items() if item.get("role") == "markdown_text"), None)
    raw_markdown = source_bytes(markdown) if markdown else None
    pdfs = [key for key, item in files.items() if item.get("role") == "primary_pdf"]
    refs = [r["ref_text"] for r in article.get("references") or [] if isinstance(r, dict) and r.get("ref_text")]
    return {"title": metadata.get("title") or article.get("title"), "doi": metadata.get("doi"),
            "authors": article.get("authors") or [], "abstract": article.get("abstracts") or metadata.get("abstract"),
            "passages": passages, "references": refs, "has_article": bool(article.get("paragraphs")),
            "raw_markdown": raw_markdown.decode("utf-8-sig", errors="replace") if raw_markdown else None,
            "primary_pdf": _asset_url(source_dir, pdfs[0]) if len(pdfs) == 1 else None}


def write_run_review(payload: dict, run_dir: Path, output: Path, *, pricing: dict | None = None,
                     review_schema: Path | None = None) -> Path:
    from infrared_extraction.pdf_highlight import prepare_pdf_evidence
    from infrared_extraction.tracing import collect_run_trace

    run_dir = run_dir.resolve()
    output = output.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    manifest = _read(run_dir / "run_manifest.json", {})
    if manifest.get("paper_id") != payload.get("paper_id"):
        raise ValueError("导出表与运行记录的论文标识不一致")
    source_dir = Path(manifest["paper_dir"])
    blocks = _rows(run_dir / "evidence_blocks.jsonl")
    tables = payload["tables"]
    links = _link_rows(tables, run_dir)
    evidence_values = defaultdict(set)
    for rows in links.values():
        for row in rows:
            for field in row["fields"].values():
                value = field.get("raw")
                if type(value) in (str, float, int) and str(value).strip():
                    for key in field["ids"]:
                        evidence_values[key].add(str(value))
    pdf = prepare_pdf_evidence(run_dir, output, blocks, {key: sorted(values) for key, values in evidence_values.items()})
    source_blocks = []
    for block in blocks:
        item = {k: block.get(k) for k in ("evidence_id", "source_type", "source_locator", "text", "table_rows", "section", "pdf_page_number")}
        item["image"] = _asset_url(source_dir, block.get("image_path"))
        metadata = block.get("metadata") or {}
        item["footnotes"] = (metadata.get("table_footnotes") or []) + (metadata.get("image_footnotes") or [])
        source_blocks.append(item)
    trace = collect_run_trace(run_dir, pricing=pricing)
    for call in trace.get("calls", []):
        call["prompt_url"] = _asset_url(run_dir, call.get("prompt_path"))
        call["response_url"] = _asset_url(run_dir, call.get("response_path"))
    task_artifacts = []
    vocabulary_reviews = []
    for req in sorted((run_dir / "tasks").glob("*/request.json")):
        item = _read(req, {})
        task_id = item.get("task_id") or req.parent.name
        task_artifacts.append({
            "id": task_id, "type": item.get("task_type"),
            "request": req.as_uri(), "prompt": _asset_url(req.parent, "prompt.md"),
            "result": _asset_url(req.parent, "result.json"),
            "evidence_ids": [b.get("evidence_id") for b in item.get("evidence_blocks", []) if b.get("evidence_id")],
        })
        for issue in _read(req.parent / "result.json", {}).get("unresolved") or []:
            if issue.get("kind") in {"vocab_extension_candidate", "cv_unmapped"}:
                vocabulary_reviews.append({**issue, "source_task": task_id})
    first_map = run_dir / "paper_map_request.json"
    if first_map.is_file():
        task_artifacts.insert(0, {"id": "T00", "type": "篇内抽取规划", "request": first_map.as_uri(),
                                  "prompt": _asset_url(run_dir, "paper_map_prompt.md"),
                                  "result": _asset_url(run_dir, "paper_map.json"), "evidence_ids": []})
    data = {"paper_id": payload["paper_id"], "tables": tables, "links": links,
            "blocks": source_blocks, "pdf": pdf, "trace": trace, "events": _rows(run_dir / "workflow_events.jsonl"),
            "artifacts": task_artifacts, "vocabulary_reviews": vocabulary_reviews,
            "reader": _document_reader(source_dir, _read(run_dir / "document_inventory.json", {}), blocks),
            "document": _asset_url(source_dir, next((p.name for p in sorted(source_dir.glob("*.md"))), None)),
            "source_path": source_dir.as_uri() if source_dir.is_absolute() and source_dir.is_dir() else None}
    from infrared_extraction.review_projection import project_review_tables

    dictionary = review_schema or resource_root() / "contracts" / "review" / "35_table_dictionary.json"
    data["projection"] = project_review_tables(tables, data["links"], dictionary)
    template = resource_root() / "frontend" / "human-review" / "single-run.html"
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    timeline = template.with_name("run-timeline.js")
    html = template.read_text(encoding="utf-8").replace("/*RUN_TIMELINE*/", timeline.read_text(encoding="utf-8"))
    html = html.replace("/*DOCUMENT_READER*/", template.with_name("document-reader.js").read_text(encoding="utf-8"))
    html = html.replace("/*READER_STYLE*/", template.with_name("reader.css").read_text(encoding="utf-8"))
    output.write_text(html.replace("<!--RUN_DATA-->", encoded), encoding="utf-8")
    return output
