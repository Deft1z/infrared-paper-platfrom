from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


NUMBER_UNIT = re.compile(
    r"(?<![\w.])(?P<value>[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:\s*(?:×|x)\s*10\s*(?:\^|\*\*)?\s*[+-]?\d+)?)"
    r"\s*(?P<unit>%|°?C|K|V|mV|A/cm(?:²|2)|A|mA|µA|nA|Ω[· ]?cm(?:²|2)?|ohm[ -]?cm(?:²|2)?|cm(?:\s*\^\s*-?\d+|-2|-3|⁻²|⁻³)|µm|um|nm|mm|Hz|kHz|MHz|GHz|s|ms|µs|ns|min|h|Torr|mTorr|mbar|Pa|W|mW|eV|keV)\b",
    re.IGNORECASE,
)


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _canon(value: str) -> str:
    return re.sub(r"\s+", "", value).lower().replace("μ", "µ")


def _readable_math(text: str) -> str:
    value = (text.replace("\\mu", "µ").replace("\\Omega", "Ω")
             .replace("\\times", "×").replace("~", " "))
    value = re.sub(r"\\(?:mathrm|mathbf|mathsf|bar|hat|dot)\b", "", value)
    value = re.sub(r"[${}\\]", " ", value)
    value = re.sub(r"\bc\s+m\b", "cm", value, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", value)


def _number(value: str) -> float | None:
    value = value.replace("×", "x").replace("^", " ")
    match = re.search(r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)", value)
    if not match:
        return None
    number = float(match.group(0))
    exponent = re.search(r"x\s*10\s*([+-]?\d+)", value, flags=re.IGNORECASE)
    if exponent:
        number *= 10 ** int(exponent.group(1))
    return number


def _value_matches_mention(raw_value: Any, raw_unit: Any, mention: str) -> bool:
    """Compare one field to one mention, not merely to its whole evidence block."""
    raw = "" if raw_value is None else str(raw_value)
    unit = "" if raw_unit is None else str(raw_unit)
    raw_numbers = [_number(item.group("value")) for item in NUMBER_UNIT.finditer(_readable_math(raw))]
    raw_numbers = [item for item in raw_numbers if item is not None]
    if isinstance(raw_value, (int, float)):
        raw_numbers.append(float(raw_value))
    mention_number = _number(mention)
    if mention_number is not None and raw_numbers:
        if any(abs(item - mention_number) <= max(1e-9, abs(mention_number) * 1e-6) for item in raw_numbers):
            mention_unit = next((item.group("unit") for item in NUMBER_UNIT.finditer(mention)), None)
            if not mention_unit or not unit:
                return True
            if _canon(mention_unit) == _canon(unit):
                return True
            return _canon(mention) in _canon(raw) or _canon(raw) in _canon(mention)
    return bool(raw and _canon(raw) in _canon(mention)) or bool(raw and _canon(mention) in _canon(raw))


def build_quantitative_coverage_report(run_dir: Path) -> dict[str, Any]:
    """Report number-level coverage instead of assuming a whole block was extracted."""
    run_dir = run_dir.resolve()
    blocks = [
        json.loads(line)
        for line in (run_dir / "evidence_blocks.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    used_evidence: set[str] = set()
    cited_fields: dict[str, list[dict[str, Any]]] = {}
    field_count = 0
    fields_with_evidence = 0
    for result_path in (run_dir / "tasks").glob("*/result.json"):
        result = _load(result_path)
        for record in result.get("records", []):
            table = str(record.get("target_table") or "")
            for field_name, field in record.get("fields", {}).items():
                if field.get("status") not in {"asserted", "uncertain", "conflict"} or field.get("raw_value") is None:
                    continue
                field_count += 1
                evidence_ids = list(field.get("evidence_ids", []))
                if evidence_ids:
                    fields_with_evidence += 1
                item = {"field": f"{table}.{field_name}", "raw_value": field.get("raw_value"), "raw_unit": field.get("raw_unit")}
                for evidence_id in evidence_ids:
                    used_evidence.add(evidence_id)
                    cited_fields.setdefault(evidence_id, []).append(item)

    mentions: list[dict[str, Any]] = []
    for block in blocks:
        readable = _readable_math(str(block.get("text") or ""))
        for match in NUMBER_UNIT.finditer(readable):
            raw = match.group(0).strip()
            prefix = readable[max(0, match.start() - 8):match.start()]
            if raw.lower().replace(" ", "") == "0a" and re.search(r"R\s*_?\s*$", prefix, re.IGNORECASE):
                continue
            evidence_id = block["evidence_id"]
            candidates = cited_fields.get(evidence_id, [])
            covered_by = [item["field"] for item in candidates if _value_matches_mention(item["raw_value"], item["raw_unit"], raw)]
            mentions.append({
                "evidence_id": evidence_id,
                "source_locator": block.get("source_locator"),
                "raw_mention": raw,
                "evidence_used": evidence_id in used_evidence,
                "candidate_fields": [item["field"] for item in candidates],
                "covered_by_fields": covered_by,
                "covered": bool(covered_by),
            })

    unique = {(item["evidence_id"], item["raw_mention"]): item for item in mentions}
    mentions = list(unique.values())
    covered_count = sum(item["covered"] for item in mentions)
    used_count = sum(item["evidence_used"] for item in mentions)
    report = {
        "schema_version": "2.0",
        "candidate_mention_count": len(mentions),
        "covered_count": covered_count,
        "uncovered_count": len(mentions) - covered_count,
        "coverage_rate": covered_count / len(mentions) if mentions else 1.0,
        "cited_mention_count": used_count,
        "cited_coverage_rate": used_count / len(mentions) if mentions else 1.0,
        "field_assertion_count": field_count,
        "field_assertions_with_evidence": fields_with_evidence,
        "interpretation": "A numeric mention is covered only when a field citing the same block matches its raw value; unrelated numbers in the block remain uncovered.",
        "mentions": mentions,
    }
    output = run_dir / "quantitative_coverage.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report
