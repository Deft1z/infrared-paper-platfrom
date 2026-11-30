"""Read-only view of historical candidate rows under a separately supplied field dictionary."""
from __future__ import annotations

import json
import math
import re
import unicodedata
from collections import Counter
from pathlib import Path

from infrared_extraction.paths import resource_root
from infrared_extraction.persistence.numeric_evidence import PROVENANCE_COLUMNS


_SCHEMAS = resource_root() / "contracts" / "schema"
_MISSING = {"", "na", "n/a", "unk", "unknown", "other", "unspecified", "unspecifed",
            "not reported", "not specified", "not mentioned", "未报告", "未提及", "未说明", "未知"}
_RANGE = re.compile(
    r"\d\s*(?:[a-zA-Zμµ°%]+\s*)?(?:[–—~～至到]|\bto\b|[-−])\s*[+−-]?\d"
    r"|\bbetween\b.+?\band\b|[<>≤≥±]|\+/-|\b(?:at least|at most|more than|less than)\b",
    re.IGNORECASE,
)
# Units verified against the historical scientific columns. Ambiguous names
# (for instance cm2 as area versus an inverse area) have their own entries.
_SUFFIX_UNITS = {
    "_um_per_h_avg": "μm/h", "_um_per_h_inst": "μm/h", "_C_per_min": "°C/min",
    "_A_per_sqrtHz": "A/√Hz", "_A_per_W": "A/W", "_A_W_peak": "A/W",
    "_A_W_BB": "A/W", "_A_cm2": "A/cm²", "_Ohm_cm2": "Ω·cm²",
    "_Ohm_cm": "Ω·cm", "_cm2_Vs": "cm²/(V·s)", "_mm_per_h": "mm/h",
    "_C_per_cm": "°C/cm", "_nm_per_min": "nm/min", "_arcsec": "角秒",
    "_sccm": "sccm", "_mTorr": "mTorr", "_Torr": "Torr", "_atm": "atm",
    "_deg": "°", "_cm3": "cm⁻³", "_um2": "μm²", "_Jones": "Jones",
    "_pct": "%", "_um": "μm", "_nm": "nm", "_mm": "mm", "_min": "min", "_h": "h",
    "_us": "μs", "_s": "s", "_mK": "mK", "_K": "K", "_C": "°C", "_g": "g",
    "_meV": "meV", "_keV": "keV", "_eV": "eV", "_V": "V", "_mA": "mA",
    "_A": "A", "_W": "W", "_N": "N", "_T": "T", "_Hz": "Hz",
}
_NAMED_UNITS = {
    "Year": "年", "Source_Page": "页", "Absorber_Composition_x": "摩尔分数",
    "Composition_x": "无量纲", "Melt_Composition_x": "无量纲", "Hg_Te_Flux_Ratio": "无量纲",
    "VI_II_Ratio": "无量纲", "Cd_Te_Ratio": "无量纲", "MTF_at_Nyquist": "无量纲",
    "Response_relative": "无量纲", "F_number": "无量纲", "EPD_cm2": "cm⁻²",
    "Dislocation_Density_TEM_cm2": "cm⁻²", "Implant_Dose_cm2": "cm⁻²",
    "Hillock_Density_cm2": "cm⁻²", "Microvoid_Density_cm2": "cm⁻²",
}
_QE = {"QE_external_pct", "QE_internal_pct", "Quantum_Efficiency_pct"}


def _unit_key(unit):
    key = unicodedata.normalize("NFKC", str(unit)).replace("μ", "u").replace("−", "-").strip()
    key = re.sub(r"\^(?=[+-]?\d)", "", key)
    return {"C": "°C", "degC": "°C", "摩尔分数": "1", "无量纲": "1",
            "A/sqrtHz": "A/√Hz", "ohm cm2": "Ω·cm2"}.get(key, key)


def _historical_unit(table, field):
    if (table, field) == ("material.Anneal", "Step"):
        return "序号"
    if field in _NAMED_UNITS:
        return _NAMED_UNITS[field]
    return next((unit for suffix, unit in _SUFFIX_UNITS.items() if field.endswith(suffix)), None)


def _supports_numeric_value(claim, value):
    if not claim.get("ids") or not claim.get("normalized_unit"):
        return False
    method = claim.get("scalar_method")
    low, high = claim.get("lower_value"), claim.get("upper_value")
    if claim.get("value_qualifier") == "range":
        if any(type(n) not in (float, int) or not math.isfinite(n) for n in (low, high)) or low > high:
            return False
        if method == "range_midpoint":
            return math.isclose(value, low / 2 + high / 2, rel_tol=1e-12)
        return method == "source_point" and bool(claim.get("reported_statistic")) and low <= value <= high
    return method == "source_point" and all(
        type(n) in (float, int) and math.isfinite(n) and n >= 0
        for n in (claim.get("uncertainty_minus"), claim.get("uncertainty_plus"))
    )


def _checked_value(table, field, source_field, row, claim, old_spec, target_names, source_description):
    name = field["name"]
    value = row.get(source_field)
    if value is None or value == "":
        if claim.get("scalar_method") == "no_point":
            return None, "source_empty", "论文只报告了边界，可在字段证据中查看。"
        if claim.get("representative_value") is not None:
            return None, "source_empty", "整数列无法无损表示该中点，数值保存在字段证据的 Representative_Value。"
        return None, "source_empty", "历史候选在该列没有值。"
    if name not in {"Raw_Value", "Raw_Unit", "Source_Excerpt"} and isinstance(value, str) and value.strip().casefold() in _MISSING:
        return None, "review_required", "历史占位符的缺失或其他含义须复核。"
    if name in {"Sample_ID", "Device_ID"} and isinstance(value, str):
        wrong_prefix = "D-" if name == "Sample_ID" else "S-"
        if re.fullmatch(r"[SD]\d+|CR-\d+", value, re.I) or value.upper().startswith(wrong_prefix):
            return None, "review_required", "历史编号是篇内临时编号或与对象类型不符，缺少稳定标识。"
    if table.endswith(".Quality_Tag_Provenance") and name in {"Target_Table", "Field_Name"}:
        parts = str(value).rsplit(".", 1)
        if len(parts) == 2 and parts[0].split(".")[0] == table.split(".")[0] and parts[1] in target_names.get(parts[0], set()):
            return parts[0 if name == "Target_Table" else 1], "projected", "旧证据行的完整字段路径可解析为新版表名和列名。"
        return None, "review_required", "旧字段路径缺少分域、目标表或有效新版列名。"
    if name == "Authors_Full" and isinstance(value, str):
        # Historical contract explicitly separates authors with semicolons.
        return [part.strip() for part in re.split("[;；]", value) if part.strip()], "projected", "按历史著录列的分号分隔规则保留署名顺序。"
    kind = field["type"]
    old_types = old_spec.get("type", [])
    old_types = old_types if isinstance(old_types, list) else [old_types]
    if kind not in old_types:
        return None, "incompatible", "历史字段与新版类型或结构不同，需依据原文重新提取。"
    if kind in {"integer", "number"}:
        if isinstance(value, bool) or not isinstance(value, (float, int)) or (isinstance(value, float) and not math.isfinite(value)):
            return None, "incompatible", "历史值不是可直接投影的有限数值。"
        if kind == "integer" and not isinstance(value, int):
            return None, "incompatible", "历史值未按整数保存。"
        if name == "Source_Page" and value < 1:
            return None, "incompatible", "新版页码从 1 开始，历史值未给出有效物理页。"
        if name in {"Composition_x", "Absorber_Composition_x", "Melt_Composition_x"} and not 0 <= value <= 1:
            return None, "incompatible", "摩尔分数应在 0 至 1 之间，历史列的数值口径待核。"
        raw = claim.get("raw")
        documented = _supports_numeric_value(claim, value)
        if (claim.get("scalar_method") or isinstance(raw, str) and _RANGE.search(raw)) and not documented:
            return None, "review_required", "原词含范围、界限或误差；须核实代表值及对应证据。"
        unit = field.get("unit")
        historical_unit = _historical_unit(table, name)
        if documented and historical_unit is None:
            historical_unit = claim["normalized_unit"]
        if documented and claim["normalized_unit"] == "1" and unit in {"个", "次", "序号", "行", "列", "像元"}:
            if historical_unit == unit:
                historical_unit = "1"
            unit = "1"
        if _unit_key(unit) != _unit_key(historical_unit):
            return None, "incompatible", "新旧单位不同或旧单位无法核实。"
        if claim.get("normalized_unit") and unit and _unit_key(claim["normalized_unit"]) != _unit_key(unit):
            return None, "incompatible", "历史候选标注的归一单位与新版字段不一致。"
        if source_description and old_spec.get("description") != source_description:
            return None, "review_required", "该历史数值列的定义与核对依据不同，单位和口径需复查。"
        if name in _QE and not documented:
            percentages = re.findall(r"(?<![\w.])([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*[%％]", str(raw or ""))
            if len(percentages) != 1 or not math.isclose(float(percentages[0]), value, rel_tol=1e-10):
                return None, "review_required", "旧量子效率必须与原词中唯一明确的百分数一致。"
        if name == "Response_relative" and not row.get("Normalization_Basis"):
            return None, "review_required", "新版要求明确归一基准，历史行没有相应条件。"
        if table == "material.Optical_Properties" and name == "Quantum_Efficiency_pct":
            return None, "review_required", "需区分材料量子产率与器件量子效率并核对原文定义。"
        if table == "material.Characterization_Others" and name == "Value" and not row.get("Unit"):
            return None, "review_required", "此长表数值的单位缺少来源。"
        if documented:
            return value, "projected", "已按该字段的数值证据核对代表值和单位。"
    elif name == "D_star_BLIP" and re.search(r"\b(?:near|close to|approach\w*)\b|接近|趋于", str(claim.get("raw") or ""), re.I):
        return None, "review_required", "接近背景限的表述不能直接确立是否已达到背景限。"
    elif (kind == "boolean" and not isinstance(value, bool)) or (kind == "string" and not isinstance(value, str)):
        return None, "incompatible", "历史原值类型与新版字段不同。"
    elif kind not in {"boolean", "string"}:
        return None, "review_required", "结构化值的各项含义尚未核实。"
    return value, "projected", "沿用同表同名、类型与口径相符的历史候选。"


def project_review_tables(tables: dict, links: dict, dictionary_path: Path) -> dict:
    """Return a historical projection; never synthesize a paper fact, stable key, or evidence link."""
    dictionary = json.loads(Path(dictionary_path).read_text(encoding="utf-8-sig"))
    definitions = dictionary["tables"]
    target_names = {t["name"]: {f["name"] for f in t["fields"]} for t in definitions}
    index = json.loads((_SCHEMAS / "schema_index.json").read_text(encoding="utf-8"))["schemas"]
    source_schemas = {f"{entry['domain']}.{entry['table']}": _SCHEMAS.parent.parent / entry["path"] for entry in index}
    projected = {}
    projected_links = {}
    counts = Counter()
    for definition in definitions:
        table = definition["name"]
        domain, name = table.split(".", 1)
        source = tables.get(table, {})
        historical = json.loads(source_schemas[table].read_text(encoding="utf-8"))["properties"] if table in source_schemas else {}
        columns = [field["name"] for field in definition["fields"]]
        if len(set(columns)) != len(columns) or table in projected:
            raise ValueError(f"重复的表名或字段名：{table}")
        view = {"domain": domain, "table": name, "title": definition["title"], "description": definition["grain"],
                "columns": columns, "column_descriptions": {f["name"]: f["definition"] for f in definition["fields"]},
                "rows": [], "row_metadata": []}
        projected[table] = view
        projected_links[table] = []
        row_links = links.get(table, [])
        row_metadata = source.get("row_metadata", [])
        counts["field_count"] += len(columns)
        for i, row in enumerate(source.get("rows", [])):
            original = row_links[i] if i < len(row_links) else {}
            meta = row_metadata[i] if i < len(row_metadata) else {}
            values, cells = {}, {}
            quantity = meta.get("numeric_evidence", {}) if name == "Quality_Tag_Provenance" else {}
            for field in definition["fields"]:
                dest = field["name"]
                runtime_key = PROVENANCE_COLUMNS.get(dest)
                if runtime_key in quantity:
                    values[dest] = quantity[runtime_key]
                    cells[dest] = {
                        **quantity, "ids": list(meta.get("source_evidence_ids") or []), "raw": row.get("Raw_Value"),
                        "source_field": None, "source_value": quantity[runtime_key], "status": "projected",
                        "reason": "该字段的数值来源记录随候选一并保存。",
                    }
                    counts["projected"] += 1
                    continue
                src = "Field_Name" if name == "Quality_Tag_Provenance" and dest == "Target_Table" else dest
                claim = original.get("fields", {}).get(src, {})
                if quantity and dest in {"Raw_Value", "Raw_Unit"}:
                    claim = {**quantity, "ids": list(meta.get("source_evidence_ids") or []), "raw": row.get("Raw_Value")}
                if src not in historical or src not in source.get("columns", []):
                    value, status, reason = None, "no_source_field", "历史契约未提供可核对的对应列。"
                    if dest in {"Record_ID", "Evidence_ID", "Target_Record_ID"}:
                        reason = "缺少新版稳定行标识；历史运行行号和证据块编号不能代替。"
                    src = None
                else:
                    value, status, reason = _checked_value(table, field, src, row, claim, historical[src], target_names,
                                                           source.get("column_descriptions", {}).get(src))
                values[dest] = value
                cells[dest] = {**(claim if src else {}), "ids": list(claim.get("ids") or []) if src else [], "raw": claim.get("raw") if src else None,
                               "source_field": src, "source_value": row.get(src), "status": status, "reason": reason}
                counts[status] += 1
            view["rows"].append(values)
            view["row_metadata"].append({**meta, "source_row_index": i, "projection_kind": "historical_projection"})
            projected_links[table].append({"fields": cells, "context": list(original.get("context") or [])})
            counts["row_count"] += 1
    return {"kind": "historical_projection", "tables": projected, "links": projected_links,
            "stats": {"table_count": len(projected), "field_count": counts["field_count"], "row_count": counts["row_count"],
                      "projected_values": counts["projected"], "unmapped_values": counts["incompatible"] + counts["review_required"],
                      "cell_status_counts": {k: counts[k] for k in ("projected", "source_empty", "no_source_field", "incompatible", "review_required")}}}
