"""Convert one validated workflow run to the exact 35-table candidate layout.

This exporter does not correct model science. It preserves candidate values and
adds deterministic bibliographic/provenance rows so reviewers can see exactly
what the workflow produced.
"""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
import sys
from typing import Any
from urllib.parse import quote

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from infrared_extraction.paths import resource_root
from infrared_extraction.persistence.numeric_evidence import numeric_evidence
from infrared_extraction.identity import (
    build_entity_id_map,
    linked_sample_id,
    resolve_entity_id,
)


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def field_value(item: dict[str, Any] | None, property_schema: dict[str, Any] | None = None) -> Any:
    if not item or item.get("status") == "not_reported":
        return None
    value = item.get("normalized_value")
    if value is None:
        # Never place a raw expression/range/text fallback into a numeric
        # candidate column. The lossless raw claim remains in the task result
        # and unresolved queue for review.
        value_type = (property_schema or {}).get("type")
        numeric = value_type in ("number", "integer") or (isinstance(value_type, list) and any(item in {"number", "integer"} for item in value_type))
        return None if numeric else item.get("raw_value")
    value_type = (property_schema or {}).get("type")
    numeric = value_type in ("number", "integer") or (isinstance(value_type, list) and any(item in {"number", "integer"} for item in value_type))
    if numeric and (not isinstance(value, (int, float)) or isinstance(value, bool)):
        return None
    return value


BUSINESS_KEY_FIELDS: dict[str, tuple[str, ...]] = {
    "material.Literature_Meta": ("LIT_ID",),
    "device.Literature_Meta": ("LIT_ID",),
    "material.Sample_Master": ("Sample_ID",),
    "device.Device_Master": ("Device_ID",),
    "material.Anneal": ("Sample_ID", "Step"),
    "device.Anneal_Device": ("Device_ID", "Step"),
    "device.Etching_Process": ("Device_ID", "Step_No"),
    "device.Passivation": ("Device_ID", "Layer_No"),
    "device.Metallization": ("Device_ID", "Layer_No"),
    "device.Anti_Reflection": ("Device_ID", "Layer_No"),
    # Equipment is shared by multiple task families. Merge only when all
    # identity attributes are present; otherwise preserve both candidates.
    "material.Equipment": ("Sample_ID", "Equipment_Type", "Vendor_Model"),
    "device.Equipment": ("Device_ID", "Equipment_Type", "Vendor_Model"),
}


def _business_key(qualified: str, row: dict[str, Any], business_keys: dict[str, list[str]] | None = None) -> tuple[Any, ...] | None:
    fields = (business_keys or BUSINESS_KEY_FIELDS).get(qualified)
    if not fields or any(row.get(field) is None for field in fields):
        return None
    return tuple(row.get(field) for field in fields)


def _compatible_merge(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return all(
        left.get(key) is None or right.get(key) is None or left.get(key) == right.get(key)
        for key in set(left) | set(right)
    )


def _deduplicate_tables(tables: dict[str, dict[str, Any]], business_keys: dict[str, list[str]] | None = None) -> dict[str, int]:
    """Merge compatible cross-task duplicates without hiding conflicts."""
    report: dict[str, int] = {}
    for qualified, table in tables.items():
        rows = table.get("rows", [])
        metadata = table.get("row_metadata", [])
        kept_rows: list[dict[str, Any]] = []
        kept_metadata: list[dict[str, Any]] = []
        by_key: dict[tuple[Any, ...], int] = {}
        removed = 0
        for index, row in enumerate(rows):
            key = _business_key(qualified, row, business_keys)
            if key is None:
                key = ("exact", json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
            target_index = by_key.get(key)
            if target_index is not None and _compatible_merge(kept_rows[target_index], row):
                for name, value in row.items():
                    if kept_rows[target_index].get(name) is None and value is not None:
                        kept_rows[target_index][name] = value
                previous = kept_metadata[target_index]
                current = metadata[index] if index < len(metadata) else {}
                tasks = list(previous.get("source_tasks", []))
                task = current.get("source_task")
                if task and task not in tasks:
                    tasks.append(task)
                previous["source_tasks"] = tasks
                for field, refs in current.get("field_evidence_ids", {}).items():
                    linked = previous.setdefault("field_evidence_ids", {}).setdefault(field, [])
                    linked.extend(ref for ref in refs if ref not in linked)
                for field, observations in current.get("numeric_fields", {}).items():
                    stored = previous.setdefault("numeric_fields", {}).setdefault(field, [])
                    stored.extend(observation for observation in observations if observation not in stored)
                previous_state = previous.get("source_state")
                current_state = current.get("source_state")
                if previous_state and current_state and previous_state != current_state:
                    previous["source_state"] = "uncertain"
                    previous["source_state_reason"] = "deduplicated candidates carried different source states"
                    previous["publish_as_experimental"] = False
                    previous["publication_blocked"] = True
                previous["deduplicated_rows"] = int(previous.get("deduplicated_rows", 0)) + 1
                removed += 1
                continue
            if target_index is None:
                by_key[key] = len(kept_rows)
            kept_rows.append(dict(row))
            kept_metadata.append(dict(metadata[index]) if index < len(metadata) else {})
        if removed:
            report[qualified] = removed
        table["rows"] = kept_rows
        table["row_metadata"] = kept_metadata
    return report


def export_run_tables(
    run_dir: Path, project_root: Path | None = None, output: Path | None = None,
    *, pricing: dict | None = None, review_schema: Path | None = None, render_html: bool = True,
) -> Path:
    """Export a completed candidate run into the fixed 35-table review layout."""
    run_dir = run_dir.resolve()
    root = (project_root or resource_root()).resolve()
    output = (output or run_dir / "35_tables.json").resolve()
    index = load(root / "contracts" / "schema" / "schema_index.json")
    paper_map = load(run_dir / "paper_map.json")
    source_manifest = load(run_dir / "run_manifest.json")
    paper_id = str(source_manifest["paper_id"])
    source_dir = Path(source_manifest["paper_dir"])
    source_pdf = str(next(source_dir.glob("*.pdf"), ""))
    id_map = build_entity_id_map(paper_id, paper_map)
    (run_dir / "entity_id_map.json").write_text(
        json.dumps(id_map, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    evidence = {
        row["evidence_id"]: row
        for row in (
            json.loads(line)
            for line in (run_dir / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    }
    tables: dict[str, dict[str, Any]] = {}
    schemas_by_table: dict[str, dict[str, Any]] = {}
    for entry in index["schemas"]:
        qualified = f'{entry["domain"]}.{entry["table"]}'
        schema = load(root / entry["path"])
        schemas_by_table[qualified] = schema
        tables[qualified] = {
            "domain": entry["domain"],
            "table": entry["table"],
            "description": schema.get("x-source-table", ""),
            "columns": list(schema["properties"]),
            "column_descriptions": {
                name: definition.get("description", "")
                for name, definition in schema["properties"].items()
            },
            "rows": [],
            "row_metadata": [],
        }

    reconciliation_path = run_dir / "candidate_reconciliation.json"
    if reconciliation_path.is_file():
        reconciliation = load(reconciliation_path)
        record_items = reconciliation.get("records", [])
    else:
        record_items = []
        for result_path in sorted((run_dir / "tasks").glob("*/result.json")):
            result = load(result_path)
            validation_path = result_path.parent / "validation.json"
            validation = load(validation_path) if validation_path.is_file() else {}
            for record in result.get("records", []):
                record_items.append({
                    "source_task": result.get("task_id"),
                    "record": record,
                    "metadata": {
                        "source_task": result.get("task_id"),
                        "task_publication_ready": bool(validation.get("publication_ready")),
                    },
                    "_result": result,
                    "_validation": validation,
                })

    task_cache: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for item in record_items:
        record = item["record"]
        task_id = str(item.get("source_task") or (item.get("metadata") or {}).get("source_task") or "")
        if task_id not in task_cache:
            if item.get("_result") is not None:
                task_cache[task_id] = (item["_result"], item.get("_validation") or {})
            else:
                task_dir = next((run_dir / "tasks").glob(f"{task_id}_*/result.json"), None)
                if task_dir is not None:
                    result = load(task_dir)
                    validation_path = task_dir.parent / "validation.json"
                    task_cache[task_id] = (result, load(validation_path) if validation_path.is_file() else {})
                else:
                    task_cache[task_id] = ({"paper_id": paper_id, "task_id": task_id}, {})
        result, validation = task_cache[task_id]
        record_metadata = dict(item.get("metadata") or {})
        qualified = record["target_table"]
        target = tables[qualified]
        row = {name: None for name in target["columns"]}
        owner = record.get("owner_entity_id")
        expected_owner_type = "sample" if qualified.startswith("material.") else "device"
        resolved_owner, owner_resolution = resolve_entity_id(owner, expected_owner_type, id_map)
        # A material row is owned by its Sample_ID.  In Device_Master,
        # Sample_ID is an optional cross-library link and must never be
        # manufactured from the device owner identifier.
        if "Sample_ID" in row and qualified.startswith("material."):
            row["Sample_ID"] = resolved_owner
        if "Device_ID" in row:
            row["Device_ID"] = resolved_owner
        if "LIT_ID" in row:
            row["LIT_ID"] = result["paper_id"]
        linked_sample_global, linked_sample_status = (None, "not_applicable")
        if qualified == "device.Device_Master":
            linked_sample_global, linked_sample_status = linked_sample_id(owner, id_map)
            if linked_sample_status == "linked":
                row["Sample_ID"] = linked_sample_global
        numeric_fields = {}
        for name, value in record.get("fields", {}).items():
            # System IDs are never model-owned fields.  They are assigned
            # from the extraction plan and this resolver so an accidental legacy
            # ID in a model response cannot overwrite a safe link.
            if name in {"Record_ID", "LIT_ID", "Sample_ID", "Device_ID"}:
                continue
            if name in row:
                parsed = field_value(value, schemas_by_table[qualified].get("properties", {}).get(name))
                row[name] = parsed
                quantity = numeric_evidence(value or {})
                if quantity:
                    numeric_fields[name] = [{
                        **quantity, "raw": value.get("raw_value"), "raw_unit": value.get("raw_unit"),
                        "ids": list(value.get("evidence_ids") or []),
                    }]
        target["rows"].append(row)
        target["row_metadata"].append({
            **({"numeric_fields": numeric_fields} if numeric_fields else {}),
            "record_temp_id": record.get("record_temp_id"),
            "field_evidence_ids": {
                name: list(value["evidence_ids"])
                for name, value in record.get("fields", {}).items()
                if value and value.get("evidence_ids") and value.get("status") != "not_reported"
            },
            "owner_temporary_id": owner,
            "owner_global_id": resolved_owner,
            "id_resolution": owner_resolution,
            "linked_sample_global_id": linked_sample_global,
            "linked_sample_resolution": linked_sample_status,
            "record_status": record.get("record_status"),
            "eligibility_status": "publication_ready" if validation.get("publication_ready") else "needs_review",
            "publication_ready": bool(validation.get("publication_ready", False)),
            "source_task": result.get("task_id"),
            "source_pdf": source_pdf,
            "source_scope": record_metadata.get("source_scope"),
            "paper_map_source_state": record_metadata.get("paper_map_source_state"),
            "source_state": record_metadata.get("source_state", "uncertain"),
            "source_state_reason": record_metadata.get("source_state_reason"),
            "source_evidence_ids": record_metadata.get("source_evidence_ids", []),
            "publish_as_experimental": bool(record_metadata.get("publish_as_experimental", False)),
            "publication_blocked": bool(record_metadata.get("publication_blocked", True)),
            "master_anchor": bool(record_metadata.get("master_anchor", False)),
        })

        domain = qualified.split(".", 1)[0]
        prov = tables[f"{domain}.Quality_Tag_Provenance"]
        for name, value in record.get("fields", {}).items():
            if not value or value.get("status") == "not_reported":
                continue
            for evidence_id in value.get("evidence_ids", []):
                block = evidence.get(evidence_id, {})
                prow = {column: None for column in prov["columns"]}
                owner_key = "Sample_ID" if domain == "material" else "Device_ID"
                prow[owner_key] = resolved_owner
                prow["Field_Name"] = f"{qualified}.{name}"
                prow["Source_Page"] = block.get("pdf_page_number")
                # Source_Locator is a specification field.  Keep the complete
                # runtime locator; source type/label remain runtime-only data.
                prow["Source_Locator"] = block.get("source_locator")
                prow["Raw_Value"] = value.get("raw_value")
                prow["Raw_Unit"] = value.get("raw_unit")
                prow["Confidence"] = value.get("confidence")
                model_name = "unknown"
                model_meta = sorted((run_dir / "model" / str(result.get("task_id"))).glob("*.meta.json"))
                if model_meta:
                    model_name = str(load(model_meta[-1]).get("model") or "unknown")
                prow["Extracted_By"] = model_name
                prow["Conflict_Flag"] = value.get("status") in {"uncertain", "conflict"}
                prow["Notes"] = (
                    f"candidate evidence_id={evidence_id}; status={value.get('status')}; "
                    f"evidence_type={value.get('evidence_type') or 'unknown'}; "
                    f"review_status={value.get('review_status') or 'unreviewed'}; "
                    f"source_scope={record_metadata.get('source_scope') or 'uncertain'}; "
                    f"source_state={record_metadata.get('source_state') or 'uncertain'}"
                )
                quantity = numeric_evidence(value)
                if quantity:
                    prow["Notes"] += "; " + json.dumps(quantity, ensure_ascii=False, sort_keys=True)
                prov["rows"].append(prow)
                prov["row_metadata"].append({
                    **({"numeric_evidence": quantity, "source_evidence_ids": [evidence_id]} if quantity else {}),
                    "source_task": result.get("task_id"),
                    "source_scope": record_metadata.get("source_scope"),
                    "paper_map_source_state": record_metadata.get("paper_map_source_state"),
                    "source_state": record_metadata.get("source_state", "uncertain"),
                    "publication_blocked": bool(record_metadata.get("publication_blocked", True)),
                })

    business_key_path = root / "contracts" / "rules" / "business_keys.json"
    business_keys = load(business_key_path).get("keys", {}) if business_key_path.is_file() else None
    deduplication = _deduplicate_tables(tables, business_keys)
    record_path = source_dir / "record.json"
    if record_path.is_file():
        meta = load(record_path)
        article = meta.get("article", {})
        source = meta.get("source", {})
        contributors = meta.get("contributor", [])
        authors = "; ".join(item.get("name", "") for item in contributors if item.get("name"))
        def first_value(*values: Any) -> Any:
            return next((value for value in values if value not in (None, "", [])), None)

        common = {
            "DOI": article.get("doi"),
            "Title": first_value(article.get("title-en"), article.get("title")),
            "First_Author": contributors[0].get("last-name") if contributors else None,
            "Authors_Full": authors or None,
            "Affiliation_First": (meta.get("institution") or [{}])[0].get("name"),
            "Country_First": (meta.get("institution") or [{}])[0].get("country"),
            "Journal_or_Source": source.get("title-en") or source.get("title"),
            "Year": int(article["pub-year"]) if article.get("pub-year") else None,
            "Volume / Issue / Pages": " / ".join(filter(None, [source.get("volume"), source.get("issue"), article.get("page-range")])),
            "Document_Type": first_value(article.get("document-type"), article.get("document_type"), meta.get("document_type")),
            "Language": first_value(article.get("language"), meta.get("language")),
            "Funding": first_value(article.get("funding"), meta.get("funding"), article.get("grants"), meta.get("grants")),
            "PDF_Path": str(next(source_dir.glob("*.pdf"), "")).replace("\\", "/") or None,
            "OCR_Status": first_value(source_manifest.get("ocr_status"), meta.get("ocr_status"), article.get("ocr_status")),
            "Ingest_Date": str(source_manifest.get("generated_at", ""))[:10] or None,
        }
        for domain in ("material", "device"):
            target = tables[f"{domain}.Literature_Meta"]
            row = {name: common.get(name) for name in target["columns"]}
            row["LIT_ID"] = paper_id
            if domain == "device":
                row["Linked_Material_Lib"] = bool(tables["material.Sample_Master"]["rows"])
            target["rows"] = [row]
            scope = str(paper_map.get("scope") or "uncertain")
            source_state = {
                "original_experiment": "original_experiment",
                "review_or_background": "review_background",
            }.get(scope, "uncertain")
            target["row_metadata"] = [{
                "source_task": "deterministic_record_json",
                "source_scope": scope,
                "paper_map_source_state": source_state,
                "source_state": source_state,
                "source_state_reason": "文献元数据记录沿用篇内抽取规划确定的研究范围",
                "publish_as_experimental": False,
                "publication_blocked": True,
            }]

    payload = {
        "paper_id": load(run_dir / "run_manifest.json")["paper_id"],
        "run_dir": str(run_dir),
        "source_pdf": str(next(source_dir.glob("*.pdf"), "")),
        "table_count": len(tables),
        "deduplication": deduplication,
        "source_policy": load(reconciliation_path).get("policy") if reconciliation_path.is_file() else {
            "non_experimental_publication": "review_required",
        },
        "tables": tables,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if render_html:
        render_35_tables_html(payload, output.with_suffix(".html"), pricing=pricing, review_schema=review_schema)
    return output


def render_35_tables_html(payload: dict[str, Any], output: Path, *, pricing: dict | None = None,
                          review_schema: Path | None = None) -> Path:
    """Render the fixed 35-table candidate payload as a human-review page."""
    if payload.get("paper_id") and payload.get("run_dir") and not payload.get("paper_count"):
        run_dir = Path(payload["run_dir"])
        if (run_dir / "run_manifest.json").is_file():
            from infrared_extraction.run_review import write_run_review

            return write_run_review(payload, run_dir, output, pricing=pricing, review_schema=review_schema)
    tables = payload["tables"]
    table_count = len(tables)
    nonempty = sum(1 for table in tables.values() if table["rows"])
    row_count = sum(len(table["rows"]) for table in tables.values())

    def esc(value: Any) -> str:
        if value is None:
            return ""
        if isinstance(value, bool):
            return "是" if value else "否"
        return html.escape(str(value))

    def cell(value: Any) -> str:
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False)
        return f"<td>{esc(value)}</td>"

    def file_href(value: Any) -> str:
        path = str(value or "").strip()
        if not path:
            return ""
        # The review pages are local file:// artifacts. Convert the native
        # Windows path to a browser-safe local-file URL without exposing it as
        # unescaped HTML or altering the original stored path.
        normalized = path.replace("\\", "/")
        if len(normalized) >= 2 and normalized[1] == ":":
            return "file:///" + quote(normalized, safe="/:@-._~")
        if normalized.startswith("//"):
            return "file:" + quote(normalized, safe="/:@-._~")
        # Keep relative paths relative. This is required by portable review
        # packages whose HTML and copied paper folders share one root.
        return quote(normalized, safe="/:@-._~")

    def source_link(value: Any, label: str = "打开原文") -> str:
        href = file_href(value)
        return f'<a href="{esc(href)}" target="_blank" rel="noopener">{esc(label)}</a>' if href else "<span class='empty'>原文路径不可用</span>"

    def metadata_value(item: dict[str, Any]) -> str:
        parts = [f"task={esc(item.get('source_task') or '')}"]
        if item.get("source_paper_id"):
            parts.insert(0, f"paper={esc(item['source_paper_id'])}")
        if item.get("source_pdf"):
            parts.append(source_link(item["source_pdf"]))
        local_id = item.get("owner_temporary_id")
        global_id = item.get("owner_global_id")
        resolution = item.get("id_resolution")
        if local_id is not None:
            parts.append(f"local={esc(local_id)}")
            parts.append(f"global={esc(global_id or '未解析')}")
            parts.append(f"status={esc(resolution)}")
        if item.get("linked_sample_global_id"):
            parts.append(f"linked_sample={esc(item['linked_sample_global_id'])}")
        if item.get("source_state"):
            parts.append(f"source_state={esc(item['source_state'])}")
        if item.get("source_scope"):
            parts.append(f"scope={esc(item['source_scope'])}")
        if item.get("publication_blocked"):
            parts.append("发布=禁止")
        if item.get("master_anchor"):
            parts.append("主表锚点=自动补齐")
        return " | ".join(parts)

    sections: list[str] = []
    for qualified, table in tables.items():
        columns = table["columns"]
        rows = table["rows"]
        metadata = table.get("row_metadata", [])
        body = "".join(
            "<tr>"
            + "".join(cell(row.get(column)) for column in columns)
            + f"<td>{metadata_value(metadata[index]) if index < len(metadata) else ''}</td>"
            + "</tr>"
            for index, row in enumerate(rows)
        )
        if not body:
            body = f'<tr><td class="empty" colspan="{len(columns) + 1}">本次候选结果没有生成记录</td></tr>'
        head = "".join(
            f'<th title="{esc(table["column_descriptions"].get(column, ""))}">{esc(column)}</th>'
            for column in columns
        )
        head += "<th>来源任务</th>"
        status = f"{len(rows)} 条记录" if rows else "空表"
        sections.append(
            f'<section class="table-section" id="{esc(qualified.replace(".", "-"))}">'
            f'<h2>{esc(qualified)} <span class="count">{status}</span></h2>'
            f'<p class="description">{esc(table.get("description"))}</p>'
            f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'
            "</section>"
        )

    included_runs = [item for item in payload.get("included_runs", []) if item.get("status") == "included"]
    paper_catalog = ""
    if included_runs:
        paper_items = "".join(
            f"<li><code>{esc(item.get('paper_id'))}</code>　{source_link(item.get('source_pdf'))}</li>"
            for item in included_runs
        )
        paper_catalog = f"<details class='catalog'><summary>论文原文目录（{len(included_runs)} 篇）</summary><ol>{paper_items}</ol></details>"

    document = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>35张表候选结果 - {esc(payload.get('paper_id') or (str(payload.get('paper_count')) + '篇论文'))}</title>
<style>
body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'Microsoft YaHei', sans-serif; margin: 0; color: #1f2937; background: #f5f7fb; }}
main {{ max-width: 1800px; margin: 0 auto; padding: 28px; }}
.hero {{ background: white; border: 1px solid #d9e0ea; border-radius: 12px; padding: 24px; margin-bottom: 18px; }}
h1 {{ margin: 0 0 8px; font-size: 25px; }} h2 {{ margin: 0 0 6px; font-size: 19px; }}
.muted, .description {{ color: #64748b; }} .description {{ margin: 0 0 10px; }}
.metrics {{ display: flex; flex-wrap: wrap; gap: 10px; margin: 18px 0; }}
.metric {{ background: #eef4ff; border-radius: 8px; padding: 9px 13px; }}
.review {{ background: #fff8e6; border-left: 4px solid #d97706; padding: 12px 15px; line-height: 1.55; }}
.catalog {{ background: #f8fbff; border: 1px solid #d9e7f7; border-radius: 8px; padding: 10px 14px; margin: 12px 0 18px; }} .catalog ol {{ columns: 2; margin: 8px 0 0; }} .catalog li {{ margin: 4px 0; break-inside: avoid; }}
.table-section {{ background: white; border: 1px solid #d9e0ea; border-radius: 10px; padding: 17px; margin: 16px 0; }}
.count {{ font-size: 13px; font-weight: normal; color: #2563eb; margin-left: 8px; }}
.scroll {{ overflow: auto; max-height: 560px; border: 1px solid #e5e7eb; }}
table {{ border-collapse: collapse; min-width: 100%; font-size: 12px; }}
th, td {{ border-bottom: 1px solid #e5e7eb; border-right: 1px solid #eef0f3; padding: 7px 9px; text-align: left; vertical-align: top; white-space: pre-wrap; max-width: 360px; }}
th {{ position: sticky; top: 0; background: #e8f0fb; z-index: 1; white-space: nowrap; }}
tr:hover td {{ background: #fafcff; }} .empty {{ color: #94a3b8; text-align: center; padding: 18px; }}
a {{ color: #2563eb; }} code {{ background: #f1f5f9; padding: 2px 4px; border-radius: 4px; }}
</style></head><body><main>
<div class="hero">
 <h1>35 张规范表：{esc(str(payload.get('paper_count')) + ' 篇论文' if payload.get('paper_count') is not None else '候选抽取结果')}</h1>
<div class="muted">{esc('论文：' + str(payload.get('paper_id')) if payload.get('paper_id') else '本页为多论文聚合结果')}　|　输出：{esc(payload.get('run_dir') or '')}</div>
<div class="metrics"><span class="metric">论文数：{esc(payload.get('paper_count') if payload.get('paper_count') is not None else 1)}</span><span class="metric">规范表总数：{table_count}</span><span class="metric">有记录：{nonempty}</span><span class="metric">空表：{table_count - nonempty}</span><span class="metric">候选行数：{row_count}</span></div>
{paper_catalog}
<div class="review"><strong>发布门：</strong>这是候选抽取结果。记录同时保留来源任务、实体解析、验证状态和证据指针；任何 needs_review、冲突、未解析事实或未覆盖数字都不能直接发布到正式 MySQL 业务表。请先查看各任务 validation.json 和 unresolved 队列。</div>
<p class="muted">说明：每张表都按正式规范 Schema 展示；“空表”表示当前论文没有足够证据形成该表记录，不代表规范删除了该表。表头悬停可查看字段说明。</p>
</div>
{''.join(sections)}
</main></body></html>\n"""
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(document, encoding="utf-8")
    return output


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--project-root", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--view-only", action="store_true", help="Build an offline HTML from this run's existing 35_tables.json")
    parser.add_argument("--pricing", type=Path, help="Optional JSON rate card keyed by provider and model (same as export_run_trace.py)")
    parser.add_argument("--review-schema", type=Path, help="Optional review-schema JSON for projecting this historical run")
    args = parser.parse_args()
    options = {"pricing": json.loads(args.pricing.read_text(encoding="utf-8-sig")) if args.pricing else None,
               "review_schema": args.review_schema}
    if args.view_only:
        from infrared_extraction.run_review import write_run_review

        target = args.output or args.run_dir / "35_tables.html"
        if target.suffix.lower() != ".html":
            parser.error("--view-only output must be an .html file")
        print(write_run_review(load(args.run_dir / "35_tables.json"), args.run_dir, target, **options))
        return
    print(export_run_tables(args.run_dir, args.project_root, args.output, **options))


if __name__ == "__main__":
    main()
