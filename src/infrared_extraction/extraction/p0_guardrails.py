"""Shared deterministic P0 guardrails for candidate extraction.

The model is allowed to propose claims, but it is not allowed to decide
whether a claim is safe for a fixed physical field or for experimental
publication.  This module contains the small, schema-aware checks that are
shared by normalization, validation, and export.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


SCALAR_NUMBER_RE = re.compile(r"(?<![A-Za-z])[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?(?![A-Za-z])")
RANGE_OR_INEQUALITY_RE = re.compile(
    r"(?:<=|>=|<|>|\bto\b|\bbetween\b|\s[-–]\s|\d\s*[-–]\s*\d)",
    re.IGNORECASE,
)
ARITHMETIC_RE = re.compile(
    r"(?:Δ|delta\s*[a-z]|\b(?:increase|decrease|difference|sum|total|combined|overall|"
    r"plus|minus|calculated|computed|inferred|derived|estimated)\b|"
    r"\d\s*[+*]\s*\d|\d\s*/\s*\d)",
    re.IGNORECASE,
)
LAYER_WORD_RE = re.compile(
    r"\b(active|absorber|cap(?:ping)?|buffer|epi(?:layer)?|layer|quantum\s+well)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class DimensionSpec:
    name: str
    accepted_units: frozenset[str]


def unit_key(value: Any) -> str:
    """Canonicalize unit spelling for comparison only; no conversion occurs."""
    text = str(value or "").strip().lower()
    text = (
        text.replace("μ", "u")
        .replace("µ", "u")
        .replace("°", "")
        .replace("²", "2")
        .replace("³", "3")
        .replace("⁻", "-")
        .replace("−", "-")
        .replace("ω", "ohm")
        .replace("Ω", "ohm")
        .replace("·", "")
        .replace("⋅", "")
    )
    text = re.sub(r"\s+", "", text)
    text = text.replace("per", "/")
    aliases = {
        "angstrom": "a",
        "å": "a",
        "micron": "um",
        "microns": "um",
        "nanometer": "nm",
        "nanometers": "nm",
        "millimeter": "mm",
        "millimeters": "mm",
        "seconds": "s",
        "second": "s",
        "sec": "s",
        "minutes": "min",
        "minute": "min",
        "mins": "min",
        "hours": "h",
        "hour": "h",
        "hrs": "h",
        "hr": "h",
        "millivolt": "mv",
        "milliamperes": "ma",
        "milliamps": "ma",
        "microamp": "ua",
        "microamps": "ua",
        "nanoamp": "na",
        "nanamps": "na",
    }
    return aliases.get(text, text)


def schema_is_numeric(property_schema: dict[str, Any] | None) -> bool:
    if not isinstance(property_schema, dict):
        return False
    value_type = property_schema.get("type")
    if isinstance(value_type, list):
        return "number" in value_type or "integer" in value_type
    return value_type in {"number", "integer"}


def expected_dimension(field_name: str) -> DimensionSpec | None:
    """Return an unambiguous physical dimension encoded by a field name."""
    name = str(field_name or "")
    lower = name.lower()
    # Specific compound dimensions must precede generic suffix matching.
    if lower in {"response_a_per_w", "responsivity_a_w_peak", "responsivity_a_w_bb"}:
        return DimensionSpec("A/W", frozenset({"a/w", "a/watt", "aw-1", "a*w-1"}))
    if "noise_current_a_per_sqrthz" in lower or "noise_current_a_per_sqrthz" in lower.replace("sqrt", "sqrt"):
        return DimensionSpec("A/sqrtHz", frozenset({"a/sqrthz", "a/hz0.5", "a/hz^0.5", "a*hz-0.5"}))
    if lower.endswith("_density_a_cm2"):
        return DimensionSpec("A/cm2", frozenset({"a/cm2", "a/cm^2", "a*cm-2"}))
    if lower.endswith("_ohm_cm2"):
        return DimensionSpec("ohm cm2", frozenset({"ohmcm2", "ohmcm^2", "ωcm2", "ohm·cm2"}))
    if lower.endswith("_cm2_v_s") or lower.endswith("_cm2_vs"):
        return DimensionSpec("cm2/Vs", frozenset({"cm2/vs", "cm^2/vs", "cm2v-1s-1", "cm2v^-1s^-1", "cm^2v^-1s^-1"}))
    if lower.endswith("_cm3") or lower.endswith("_cm_3"):
        return DimensionSpec("cm-3", frozenset({"cm-3", "cm^-3", "cm3", "1/cm3", "cm−3"}))
    if lower.endswith("_epd_cm2"):
        return DimensionSpec("cm-2", frozenset({"cm-2", "cm^-2", "cm**-2", "1/cm2", "1/cm^2"}))
    if re.search(r"(?:density|dose)_cm2$", lower):
        return DimensionSpec("cm-2", frozenset({"cm-2", "cm^-2", "cm**-2", "1/cm2", "1/cm^2"}))
    if lower.endswith("_cm2") and not lower.endswith("_a_cm2"):
        return DimensionSpec("cm2", frozenset({"cm2", "cm^2", "um2", "um^2", "mm2", "mm^2"}))
    if lower.endswith("_um2"):
        return DimensionSpec("um2", frozenset({"um2", "um^2", "nm2", "nm^2", "mm2", "mm^2"}))
    if lower.endswith("_nm2"):
        return DimensionSpec("nm2", frozenset({"nm2", "nm^2", "um2", "um^2", "mm2", "mm^2"}))
    if lower.endswith("_pct") or lower.endswith("_percent"):
        return DimensionSpec("%", frozenset({"%", "pct", "percent"}))
    if lower.endswith("_atm"):
        return DimensionSpec("atm", frozenset({"atm", "bar", "kpa", "pa"}))
    if lower.endswith("_mtorr"):
        return DimensionSpec("mTorr", frozenset({"mtorr", "torr", "mbar", "pa"}))
    if lower.endswith("_torr"):
        return DimensionSpec("Torr", frozenset({"torr", "mtorr", "mbar", "pa"}))
    if lower.endswith("_sqrt_hz") or lower.endswith("_sqrthz"):
        return DimensionSpec("sqrtHz", frozenset({"sqrthz", "hz0.5", "hz^0.5"}))
    suffixes: tuple[tuple[str, str, frozenset[str]], ...] = (
        ("_um_per_h", "um/h", frozenset({"um/h", "umh-1", "umh^-1", "umh**-1"})),
        ("_um", "um", frozenset({"um", "nm", "mm"})),
        ("_nm", "nm", frozenset({"nm", "um", "mm"})),
        ("_us", "us", frozenset({"us", "ms", "s"})),
        ("_min", "min", frozenset({"min", "h", "s"})),
        ("_duration_h", "h", frozenset({"h", "min", "s"})),
        ("_time_h", "h", frozenset({"h", "min", "s"})),
        ("_time_s", "s", frozenset({"s", "min", "h"})),
        ("_c", "C", frozenset({"c", "k"})),
        ("_k", "K", frozenset({"k", "c"})),
        ("_mv", "mV", frozenset({"mv", "v"})),
        ("_v", "V", frozenset({"v", "mv", "kv"})),
        ("_ma", "mA", frozenset({"ma", "a", "ua", "na"})),
        ("_a", "A", frozenset({"a", "ma", "ua", "na"})),
        ("_khz", "kHz", frozenset({"khz", "hz", "mhz", "ghz"})),
        ("_hz", "Hz", frozenset({"hz", "khz", "mhz", "ghz"})),
        ("_kev", "keV", frozenset({"kev", "ev"})),
        ("_ev", "eV", frozenset({"ev", "kev"})),
        ("_mw", "mW", frozenset({"mw", "w"})),
        ("_w", "W", frozenset({"w", "mw"})),
    )
    for suffix, target, accepted in suffixes:
        if lower.endswith(suffix):
            return DimensionSpec(target, accepted)
    return None


def scalar_from_raw(value: Any) -> float | None:
    text = str(value or "")
    if not text or RANGE_OR_INEQUALITY_RE.search(text):
        return None
    match = SCALAR_NUMBER_RE.search(text)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def _latex_plain_text(value: Any) -> str:
    """Recover compact chemical notation from common OCR/LaTeX spacing."""
    text = str(value or "")
    text = re.sub(
        r"\\(?:mathrm|mathsf|text)\s*\{\s*([A-Za-z](?:\s*[A-Za-z])?)\s*\}",
        lambda match: re.sub(r"\s+", "", match.group(1)), text,
    )
    text = re.sub(r"\\(?:left|right)\b", "", text)
    text = text.replace("$", "").replace("\\(", "").replace("\\)", "")
    text = re.sub(r"_\s*\{\s*([^{}]+?)\s*\}", r"_\1", text)
    text = re.sub(r"\s+", "", text)
    return text.replace("{", "").replace("}", "")


def composition_x_from_formula(value: Any) -> float | None:
    """Read the Cd subscript from an explicit Hg_aCd_bTe formula.

    Only a numeric formula whose Hg and Cd coefficients sum to one is mapped.
    Variable formulae, deltas, ranges, and ambiguous/multiple compositions are
    left for review.
    """
    text = _latex_plain_text(value)
    number = r"(?:[0-9Oo]+(?:\.[0-9Oo]*)?|\.[0-9Oo]+)"
    pattern = re.compile(rf"(?i)Hg_?({number})Cd_?({number})Te")
    values: set[float] = set()
    for match in pattern.finditer(text):
        hg_raw = match.group(1).replace("O", "0").replace("o", "0")
        cd_raw = match.group(2).replace("O", "0").replace("o", "0")
        try:
            hg, cd = float(hg_raw), float(cd_raw)
        except ValueError:
            continue
        if 0 <= hg <= 1 and 0 <= cd <= 1 and abs(hg + cd - 1) <= 0.02:
            values.add(cd)
    return next(iter(values)) if len(values) == 1 else None


def _composition_scalar(value: Any) -> float | None:
    """Parse an explicit alloy formula or scalar x, tolerating OCR O-for-zero."""
    formula_x = composition_x_from_formula(value)
    if formula_x is not None:
        return formula_x
    text = str(value or "").strip()
    text = re.sub(r"(?i)(?<![A-Za-z0-9])O(?=\.\d)", "0", text)
    return scalar_from_raw(text)


def _explicit_composition_values(context_text: str) -> set[float]:
    """Return values in a directly assigned x list, e.g. ``x=0.1, 0.29, 0.4``.

    Only comma/and-separated numeric tokens immediately following an x or
    composition assignment are accepted. Arithmetic expressions are excluded
    so a base x plus a delta cannot masquerade as a directly reported value.
    """
    context = str(context_text or "").replace("$", "")
    assignment = re.compile(
        r"(?<![A-Za-zΔ])(?:x|composition(?:\s+fraction)?)\s*=\s*", re.IGNORECASE,
    )
    number = re.compile(r"(?:[Oo]?\.\d+|\d+(?:\.\d*)?)")
    values: set[float] = set()
    for match in assignment.finditer(context):
        prefix = context[max(0, match.start() - 40):match.start()]
        if re.search(r"(?:Δ|delta\s*)$", prefix, re.IGNORECASE):
            continue
        if re.search(r"(?:inferred|calculated|computed|derived|estimated)\s+as\s*$", prefix, re.IGNORECASE):
            continue
        tail = re.sub(r"\s+", "", context[match.end():])
        pos = 0
        parsed: list[float] = []
        while True:
            token_match = number.match(tail, pos)
            if token_match is None:
                break
            token = token_match.group(0).replace("O", "0").replace("o", "0")
            try:
                parsed.append(float(token))
            except ValueError:
                break
            pos = token_match.end()
            if pos >= len(tail):
                break
            if tail[pos] in "+−-*/":
                # x=0.2+0.01 is an expression, not an explicit list.
                parsed.clear()
                break
            separator = re.match(r"(?:[,;&]+(?:and)?|and)", tail[pos:], re.IGNORECASE)
            if separator is None:
                break
            pos += separator.end()
        values.update(parsed)
    formula_x = composition_x_from_formula(context)
    if formula_x is not None:
        values.add(formula_x)
    return values


def numeric_field_violation(
    table: str,
    field_name: str,
    value: dict[str, Any],
    property_schema: dict[str, Any] | None = None,
    context_text: str = "",
) -> str | None:
    """Return a hard reason when a numeric claim cannot be stored safely."""
    if not schema_is_numeric(property_schema):
        return None
    status = value.get("status")
    if status == "not_reported":
        return None
    normalized = value.get("normalized_value")
    if normalized is not None and (not isinstance(normalized, (int, float)) or isinstance(normalized, bool)):
        return f"{table}.{field_name} is numeric, but normalized_value is not a scalar number"
    raw = value.get("raw_value")
    boundary_only = value.get("scalar_method") == "no_point" and value.get("value_qualifier") in {"lt", "le", "gt", "ge"}
    evidence_point = value.get("scalar_method") == "range_midpoint" and value.get("representative_value") is not None
    if status in {"asserted", "uncertain"} and normalized is None and not (boundary_only or evidence_point):
        if scalar_from_raw(raw) is None:
            return f"{table}.{field_name} contains a range, inequality, or non-numeric expression; no scalar value may be written"
    is_composition_x = field_name.lower().endswith("composition_x")
    raw_scalar = _composition_scalar(raw) if is_composition_x else scalar_from_raw(raw)
    if (
        raw_scalar is not None
        and not value.get("scalar_method")
        and isinstance(normalized, (int, float))
        and not isinstance(normalized, bool)
        and not value.get("raw_unit")
        and abs(float(normalized) - raw_scalar) > max(1e-9, abs(raw_scalar) * 0.02)
    ):
        return f"{table}.{field_name} normalized value differs from the raw scalar without an explicit source unit; unit inference is forbidden"
    if raw is not None and ARITHMETIC_RE.search(str(raw)):
        return f"{table}.{field_name} contains undeclared arithmetic, aggregation, or inferred value"
    if is_composition_x and re.search(
        r"(?:Δ\s*x|delta\s*x|increase|decrease|from\s+x\s*=|base\s+x|\bx\s*=.*[+−-])",
        context_text or "",
        re.IGNORECASE,
    ):
        # A block may contain both a directly reported base composition and a
        # separate delta used for a cap layer. Keep the directly labelled
        # scalar; quarantine only an absolute value that is not explicitly
        # written next to x/composition.
        raw_scalar = _composition_scalar(raw)
        direct_composition = (
            raw_scalar is not None
            and any(abs(value - raw_scalar) <= max(1e-9, abs(raw_scalar) * 1e-9)
                    for value in _explicit_composition_values(context_text))
        )
        if not direct_composition:
            return f"{table}.{field_name} is supported only by a composition change or arithmetic context; absolute x may not be inferred"
    expected = expected_dimension(field_name)
    if expected:
        for key in ("raw_unit", "normalized_unit"):
            supplied = value.get(key)
            if supplied and unit_key(supplied) not in expected.accepted_units:
                return f"{table}.{field_name} expects dimension {expected.name}, but {key}={supplied!r} is incompatible"
    return None


def total_thickness_violation(field_name: str, raw_value: Any, context_text: str = "") -> str | None:
    if not str(field_name or "").lower().endswith("total_thickness_um"):
        return None
    combined = f"{raw_value or ''} {context_text or ''}"
    if LAYER_WORD_RE.search(combined):
        return "A named layer thickness cannot populate a total-thickness field without an explicit total value"
    return None


SOURCE_STATES = {
    "original_experiment", "review_background", "cited_literature",
    "simulation", "design_target", "uncertain",
}
SIMULATION_RE = re.compile(
    r"\b(simulat(?:e|ed|ion)|modeled|modelled|numerical|finite[- ]element|calculated|"
    r"assuming|assumed|theoretical|prediction|predicted)\b", re.IGNORECASE,
)
EXPERIMENT_RE = re.compile(
    r"\b(we (?:grew|fabricated|measured|report|present)|experiment(?:al|ally)?|"
    r"fabricated|measured|grown|was measured|experimental result)\b", re.IGNORECASE,
)
CITED_RE = re.compile(
    r"\b(previously reported|reported by|as reported|according to|literature|"
    r"cited in|refs?\.?\s*\[?\d+|from (?:ref|reference))\b", re.IGNORECASE,
)
DESIGN_RE = re.compile(r"\b(design(?:ed)?|target(?:ed)?|proposed|assume|assumed)\b", re.IGNORECASE)


def classify_source_state(
    scope: Any,
    evidence_blocks: list[dict[str, Any]],
    field_value: dict[str, Any] | None = None,
) -> tuple[str, str]:
    """Conservatively classify the origin of a candidate claim.

    This is a publication gate, not a scientific inference.  Ambiguous or
    mixed evidence is deliberately marked uncertain.
    """
    scope_value = str(scope or "uncertain").strip().lower()
    text = "\n".join(str(block.get("text", "")) for block in evidence_blocks)
    declared_state = str((field_value or {}).get("source_state") or "").strip().lower()
    declared_reason = str((field_value or {}).get("source_state_reason") or "").strip()
    if field_value:
        evidence_type = str(field_value.get("evidence_type") or "").lower()
        if evidence_type in {"figure_estimate", "mixed", "unknown"}:
            if declared_state not in SOURCE_STATES - {"original_experiment"}:
                return "uncertain", f"field evidence_type={evidence_type} is not a direct textual/table assertion"
    has_sim = bool(SIMULATION_RE.search(text))
    has_exp = bool(EXPERIMENT_RE.search(text))
    has_cited = bool(CITED_RE.search(text))
    has_design = bool(DESIGN_RE.search(text))
    if declared_state in SOURCE_STATES:
        if declared_state == "original_experiment":
            if has_sim or has_cited or has_design and not has_exp:
                return "uncertain", "claim was declared experimental but its evidence includes model/citation/design signals"
            if scope_value == "original_experiment" or has_exp:
                return "original_experiment", declared_reason or "entity/claim-level source classification"
            return "uncertain", "experimental origin was declared but is not explicit in the claim evidence"
        return declared_state, declared_reason or "entity/claim-level source classification"
    if has_sim and not has_exp:
        return "simulation", "simulation/modeling wording in cited evidence"
    if has_cited and not has_exp:
        return "cited_literature", "citation/literature wording in cited evidence"
    if has_design and not has_exp and scope_value == "mixed":
        return "design_target", "design/target wording in mixed-scope evidence"
    if scope_value == "review_or_background":
        return "review_background", "篇内抽取规划 scope=review_or_background"
    if scope_value == "original_experiment" and not has_sim and not has_cited:
        return "original_experiment", "篇内抽取规划 scope=original_experiment"
    if scope_value == "mixed" and has_exp and not has_sim and not has_cited:
        return "original_experiment", "experimental wording in mixed-scope evidence"
    return "uncertain", f"scope={scope_value}; evidence origin is not exclusive"


def publication_blocked(source_state: str) -> bool:
    return source_state != "original_experiment"
