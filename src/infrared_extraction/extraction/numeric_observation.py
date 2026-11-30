"""Project an attributable, source-reported interval into a numeric column."""

from __future__ import annotations

import json
import math
import re
import unicodedata
from decimal import Decimal
from functools import lru_cache

from infrared_extraction.paths import resource_root
from .p0_guardrails import expected_dimension, schema_is_numeric
from .unit_normalizer import ALIASES, normalize_field_unit


NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
UNIT = r"(?!to\b|and\b|e(?=[+-]\d))[a-zA-Zμ°%Ω](?:\^[+-]?\d+|[a-zA-Zμ°%Ω0-9/·*]|(?<=[a-z])-[123](?!\d))*"


def _quantity(number, unit):
    return rf"(?P<{number}>{NUMBER})(?:\s*(?P<{unit}>{UNIT}))?"


FIRST = _quantity("a", "ua")
SECOND = _quantity("b", "ub")
SHARED_POWER = re.compile(rf"\(\s*({NUMBER})\s*(?:-|~|to|至|到)\s*({NUMBER})\s*\)\s*[×x]\s*10\s*\^\s*\{{?([+-]?\d+)\}}?(.*)", re.I)
INTERVAL = re.compile(rf"(?:range\s*[:=]?\s*|范围[为：:]?\s*)?(?:from\s+)?{FIRST}\s*(?:-|~|\bto\b|至|到)\s*{SECOND}", re.I)
BETWEEN = re.compile(rf"between\s+{FIRST}\s+and\s+{SECOND}", re.I)
BOUND = re.compile(rf"(?P<op><=|>=|<|>|≤|≥)\s*{FIRST}")
ERROR = re.compile(rf"{FIRST}\s*(?:±|\+/-)\s*{SECOND}")
STAT = re.compile(rf"(?P<kind>mean|average|median|cent(?:er|re)(?:\s+value)?|均值|平均值|中位数|中心值)"
                  rf"(?:\s+(?P<quantity>(?!(?:of|was|is)\b)[A-Za-z]+(?:\s+(?!of\b|was\b|is\b)[A-Za-z]+)?))?"
                  rf"\s*(?:(?:of|was|is)\s+|[=:为是]\s*)?{FIRST}(?!\w|\.\d)", re.I)
SCAN_METHOD = re.compile(r"\bscanning\s+(?:electron|tunnell?ing|probe|transmission electron|near[- ]field optical)"
                         r"\s+microscop\w*|扫描(?:电子显微镜|电镜|隧道显微镜|探针显微镜)", re.I)
EXCLUDE = re.compile(r"\b(?:sweeps?|swept|scans?|scanned|scanning|axis|axes|respectively|confidence interval|"
                     r"different (?:devices|samples|biases|temperatures)|increas(?:ed|ing) from|decreas(?:ed|ing) from)\b"
                     r"|扫描|坐标轴|分别|置信区间|不同(?:器件|样品|偏压|温度)", re.I)
STAT_KIND = {"mean": "mean", "average": "mean", "均值": "mean", "平均值": "mean",
             "median": "median", "中位数": "median", "中心值": "center"}
OUTPUT_KEYS = ("value_qualifier", "scalar_method", "lower_value", "upper_value",
               "representative_value", "uncertainty_minus", "uncertainty_plus")


def _text(raw):
    # Keep the exponent boundary before NFKC flattens superscript numerals.
    text = re.sub(r"10(?=[⁻⁺⁰¹²³⁴⁵⁶⁷⁸⁹])", "10^", str(raw or ""))
    text = unicodedata.normalize("NFKC", text).strip().translate(str.maketrans("–—−", "---"))
    return re.sub(r"(?<=\d)\s*[×x]\s*10\s*\^\s*\{?([+-]?\d+)\}?", r"e\1", text)


def _unit(raw):
    name = _text(raw).replace("µ", "μ").replace("μ", "u")
    return ALIASES.get(name, name)


def source_interval(raw):
    text = _text(raw)
    scalar = re.fullmatch(FIRST, text)
    if scalar and scalar["ua"] and re.search(r"(?:\^|[a-zA-Z])-[123]$", scalar["ua"]):
        return None  # The minus sign belongs to a unit such as cm⁻³.
    scaled = SHARED_POWER.fullmatch(text)
    if scaled and not any("e" in n.lower() for n in scaled.groups()[:2]):
        low, high, exponent, unit = scaled.groups()
        return INTERVAL.fullmatch(f"{low}e{exponent} to {high}e{exponent}{unit}")
    direct = INTERVAL.fullmatch(text) or BETWEEN.fullmatch(text)
    if direct or not STAT.search(text):
        return direct
    # A source can quote one range and its reported mean in either order.
    pieces = re.split(r"[,;，；()]|\s+with\s+", text, flags=re.I)
    ranges = [candidate for piece in pieces if (candidate := INTERVAL.fullmatch(piece.strip()) or BETWEEN.fullmatch(piece.strip()))]
    return ranges[0] if len(ranges) == 1 else None


def _qualified(raw):
    # Exponents carry signs even when a source reports just one ordinary scalar.
    text = re.sub(r"(?<=\d)e[+-]?\d+|\^[+-]?\d+", "", _text(raw), flags=re.I)
    text = re.sub(r"(?<=[a-zA-Z])-[123]\b", "", text)
    return bool(re.search(r"(?:<=|>=|[<>≤≥±≈]|\+/-|\bbetween\b|\d\s*(?:[A-Za-zμ°%/]+\s*)?(?:-|~|\bto\b|至|到)\s*[+-]?\d)", text, re.I))


@lru_cache(maxsize=1)
def _dictionary_units():
    path = resource_root() / "contracts/review/35_table_dictionary.json"
    tables = json.loads(path.read_text(encoding="utf-8"))["tables"]
    return {(t["name"], f["name"]): f.get("unit") for t in tables for f in t["fields"]}


def _converted(table, field, number, unit, spec):
    """Require a known conversion or identical target units, including case."""
    dimension = expected_dimension(field)
    target = dimension.name if dimension else _dictionary_units().get((table, field)) or spec.get("x-unit")
    number = float(number)
    source = _unit(unit)
    if target in {"无量纲", "摩尔分数", "像元", "个", "次", "序号", "行", "列", "1"}:
        target = "1"
    if not source:
        unitless = target == "1" or (target is None and "integer" in spec.get("type", []))
        if not unitless:
            raise ValueError("missing source unit")
        return number, "1"
    converted, canonical, rule = normalize_field_unit(table, field, number, source)
    # A normalized exponent has the same physical unit with or without the caret.
    if target and _unit(canonical).replace("^", "") != _unit(target).replace("^", ""):
        raise ValueError("incompatible or unsupported target unit")
    if not target and not rule:
        raise ValueError("unknown target unit")
    if not math.isfinite(converted):
        raise ValueError("non-finite endpoint")
    return converted, canonical


def _sentences(blocks, raw, field):
    """Locate the expression in its own sentences or original table rows."""
    literal = re.escape(_text(raw)).replace(r"\ ", r"\s*")
    pattern = re.compile(r"(?<![\w.])" + literal + r"(?!\w)")
    matches = []
    statistic_context = []
    named_stats = []
    subject = re.compile(r"\b[A-Z][A-Za-z0-9]*[-_][A-Za-z0-9]+\b|\b(?:[Ss]ample|[Dd]evice|[Ll]ayer|[Ss]pecimen)\s+(?:[A-Z]\d*|\d+)\b|(?:样品|器件)\s*[A-Z][\w-]*")
    for block in blocks:
        rows = block.get("table_rows") or []
        lines = [str(block.get("text") or "")]
        if rows:
            header = " | ".join(map(str, rows[0]))
            lines.extend(header + " | " + " | ".join(map(str, row)) for row in rows[1:])
            lines.append(header)
        analysis = (block.get("metadata") or {}).get("vision_analysis") or {}
        for item in analysis.get("explicit_values", []):
            lines.append(" ".join(str(item.get(k) or "") for k in ("label", "value", "unit")))
        for line in lines:
            sentences = re.split(r"(?<=[。!?;；])|(?<=\.)\s+(?=[A-Z])|\b(?:whereas|while)\b|"
                                 r",\s*(?:and\s+)?(?=(?:[Ss]ample|[Ll]ayer|[Dd]evice|[Ss]pecimen)\s+[A-Z]\b)",
                                 _text(line))
            for i, sentence in enumerate(sentences):
                if STAT.search(sentence) and any(tok in sentence.lower() for tok in field.lower().split("_") if len(tok) > 3):
                    named_stats.append(sentence)
                if pattern.search(sentence):
                    matches.append(sentence)
                    for adjacent in sentences[max(0, i - 1):i] + sentences[i + 1:i + 2]:
                        same_object = re.search(r"\b(?:this|same|its)\s+(?:sample|layer|device|group|specimen)\b"
                                                r"|同一(?:样品|对象|组)|该(?:层|样品|器件|组)", adjacent, re.I)
                        same_quantity = any(word in adjacent.lower() for word in field.lower().split("_") if len(word) > 3)
                        if same_object and same_quantity:
                            statistic_context.append(adjacent)
    owners = {name for sentence in matches for name in subject.findall(sentence)}
    statistic_context.extend(sentence for sentence in named_stats if owners.intersection(subject.findall(sentence)))
    return matches, matches + statistic_context


def _reported_point(value, snippets, table, field, common_unit, spec):
    requested = value.get("reported_statistic")
    found = []
    for snippet in snippets:
        for match in STAT.finditer(snippet):
            kind = STAT_KIND.get(match["kind"].lower(), "center")
            quantity = match["quantity"]
            if quantity and quantity.lower() != "value" and not any(
                word in field.lower().split("_") for word in quantity.lower().split()
            ):
                continue
            if requested:
                raw_number = re.fullmatch(FIRST, _text(requested.get("raw_value")))
                if (kind != requested.get("kind") or not raw_number
                        or Decimal(raw_number["a"]) != Decimal(match["a"])):
                    continue
            unit = match["ua"] or (requested or {}).get("raw_unit") or common_unit
            point, _ = _converted(table, field, match["a"], unit, spec)
            found.append((kind, match["a"], unit, point))
    unique = set(found)
    if len(unique) > 1 or (requested and not unique):
        raise ValueError("reported statistic cannot be uniquely verified")
    return next(iter(unique), None)


def apply_numeric_observation(table, field, spec, value, blocks):
    """Recompute all numeric provenance from the raw expression and its citations."""
    for key in OUTPUT_KEYS:
        value.pop(key, None)
    if not schema_is_numeric(spec) or not isinstance(value.get("raw_value"), str):
        return False
    raw = _text(value["raw_value"])
    pair = source_interval(raw)
    error = ERROR.fullmatch(raw)
    bound = BOUND.fullmatch(raw)
    match = pair or error or bound
    if not match and not _qualified(raw) and not value.get("range_role"):
        return False
    # Preserve conflict and missingness. Do not manufacture an asserted point
    # when the model marked a field uncertain or when cited evidence is absent.
    if value.get("status") not in {"asserted", "uncertain"}:
        return False
    snippets, statistic_context = _sentences(blocks, raw, field)
    try:
        if not match:
            raise ValueError("unsupported qualified expression")
        if value["status"] != "asserted" or not snippets:
            raise ValueError("the reported quantity lacks a certain attribution and a matching citation")
        if pair and re.search(r"\d\s*[-–—~至到]\s*[+-]?\d+(?:\.\d+)?\s*[×x]\s*10", value["raw_value"]):
            raise ValueError("shared scientific notation has ambiguous endpoint scaling")
        if pair and (value.get("range_role", "observation") != "observation" or
                     any(EXCLUDE.search(SCAN_METHOD.sub("", s)) for s in snippets)):
            raise ValueError("scan, axis span, separate observations or ambiguous interval")
        common = value.get("raw_unit")
        ua = match["ua"] or (match["ub"] if not bound else None) or common
        ub = (match["ub"] or ua) if not bound else None
        explicit_units = {_unit(match["ua"])}
        if not bound:
            explicit_units.add(_unit(match["ub"]))
        explicit_units.discard("")
        if common and explicit_units and _unit(common) not in explicit_units:
            raise ValueError("raw unit conflicts with the cited expression")
        if common and not match["ua"] and (bound or not match["ub"]):
            unit_text = re.compile(r"(?<![A-Za-zμ])" + re.escape(_text(common)) + r"(?![A-Za-zμ])")
            if not any(unit_text.search(snippet) for snippet in snippets):
                raise ValueError("supplied unit is absent from the cited expression or table header")
        first, target = _converted(table, field, match["a"], ua, spec)
        if not math.isfinite(first):
            raise ValueError("non-finite endpoint")
        metadata = {"normalized_unit": target}
        point = None
        if bound:
            qualifier = {"<": "lt", "<=": "le", "≤": "le", ">": "gt", ">=": "ge", "≥": "ge"}[match["op"]]
            metadata.update(value_qualifier=qualifier, scalar_method="no_point")
            metadata["lower_value" if qualifier in {"gt", "ge"} else "upper_value"] = first
        elif error:
            second, second_unit = _converted(table, field, match["b"], ub, spec)
            zero, _ = _converted(table, field, "0", ub, spec)
            width = float(Decimal(str(second)) - Decimal(str(zero)))
            if width < 0 or target != second_unit:
                raise ValueError("invalid uncertainty")
            metadata.update(value_qualifier="exact", scalar_method="source_point", uncertainty_minus=width, uncertainty_plus=width)
            point = first
        else:
            second, second_unit = _converted(table, field, match["b"], ub, spec)
            if first > second or target != second_unit:
                raise ValueError("invalid interval ordering or unit")
            metadata.update(value_qualifier="range", lower_value=first, upper_value=second)
            reported = _reported_point(value, statistic_context, table, field, ub, spec)
            if reported:
                kind, source, unit, point = reported
                if not first <= point <= second:
                    raise ValueError("reported center falls outside the cited range")
                metadata.update(scalar_method="source_point", reported_statistic=value.get("reported_statistic") or
                                {"kind": kind, "raw_value": source, "raw_unit": unit})
            else:
                point = float((Decimal(str(first)) + Decimal(str(second))) / 2)
                metadata["scalar_method"] = "range_midpoint"
        if point is not None and "integer" in spec.get("type", []):
            if point.is_integer():
                point = int(point)
            elif metadata["scalar_method"] == "range_midpoint":
                metadata["representative_value"], point = point, None
            else:
                raise ValueError("reported point cannot fit the integer target")
        if not common and len(explicit_units) == 1:
            # Keep the printed unit when a provider included it only in the
            # expression. Mixed endpoints retain their own units in raw_value.
            unit_tokens = re.findall(r"[a-zA-Zμµ°%Ω][a-zA-Zμµ°%Ω\d/⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻^·*-]*", value["raw_value"])
            original = next((token for token in reversed(unit_tokens) if _unit(token) in explicit_units), None)
            if original:
                value["raw_unit"] = original
        value.update(metadata, normalized_value=point)
        value["normalization_note"] = "numeric observation: " + metadata["scalar_method"]
    except (ValueError, OverflowError) as exc:
        value.update(status="uncertain", normalized_value=None, normalized_unit=None,
                     normalization_note=f"qualified numeric expression requires review: {exc}")
    return True


def combine_reported_point(table, field, spec, proposals, blocks_by_id):
    """Combine a range with its independently cited author statistic, in either order."""
    intervals = [(claim, ids) for claim, ids in proposals if source_interval(claim.get("raw_value"))]
    if len(proposals) != 2 or len(intervals) != 1:
        return None
    interval, range_ids = intervals[0]
    point, point_ids = next(item for item in proposals if item[0] is not interval)
    if any(claim.get("status", "asserted") != "asserted" for claim in (interval, point)):
        return None
    if any(interval.get(key) and point.get(key) and interval[key] != point[key]
           for key in ("source_state", "source_row_id")):
        return None
    point_raw = _text(point.get("raw_value"))
    point_match = re.fullmatch(FIRST, point_raw) or STAT.fullmatch(point_raw)
    if not point_match or not _sentences([blocks_by_id[e] for e in point_ids], point_raw, field)[0]:
        return None
    ids = list(dict.fromkeys([*range_ids, *point_ids]))
    merged = dict(interval)
    candidate = {**interval, "status": "asserted"}
    apply_numeric_observation(table, field, spec, candidate, [blocks_by_id[e] for e in ids])
    if candidate.get("scalar_method") != "source_point" or not candidate.get("reported_statistic"):
        return None
    unit = point_match["ua"] or point.get("raw_unit")
    try:
        reported, _ = _converted(table, field, point_match["a"], unit, spec)
    except (ValueError, OverflowError):
        return None
    if reported != candidate["normalized_value"]:
        return None
    merged["reported_statistic"] = candidate["reported_statistic"]
    return merged, ids
