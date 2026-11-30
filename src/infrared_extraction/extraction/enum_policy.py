"""Versioned field-scoped enum aliases and open-vocabulary policy."""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

from infrared_extraction.paths import resource_root
from typing import Any


def load_enum_policy(root: Path | None = None) -> dict[str, Any]:
    project_root = root or resource_root()
    path = project_root / "contracts" / "rules" / "enum_policy.v2.json"
    return json.loads(path.read_text(encoding="utf-8"))


def normalize_enum_term(value: Any) -> str:
    if value is None:
        return ""
    text = unicodedata.normalize("NFKC", str(value)).strip().casefold()
    text = re.sub(r"[‐‑‒–—_]+", " ", text)
    return re.sub(r"\s+", " ", text)


def is_forbidden_enum_fallback(value: Any, policy: dict[str, Any]) -> bool:
    token = normalize_enum_term(value)
    forbidden = {normalize_enum_term(item) for item in policy.get("forbidden_fallback_values", [])}
    return token in forbidden


def resolve_known_enum_term(
    value: Any,
    *,
    qualified_field: str,
    enum_values: list[Any],
    policy: dict[str, Any],
) -> tuple[str | None, str | None]:
    """Return a canonical value with its rule, or a reason for conflicting terms."""
    if value is None or is_forbidden_enum_fallback(value, policy):
        return None, None
    token = normalize_enum_term(value)
    canonical = {
        normalize_enum_term(item): str(item)
        for item in enum_values
        if item is not None and not is_forbidden_enum_fallback(item, policy)
    }
    if token in canonical:
        return canonical[token], "canonical exact match"
    mappings = policy.get("aliases", {}).get(qualified_field, {})
    recognized = dict(canonical)
    for canonical_value, aliases in mappings.items():
        if canonical_value not in enum_values:
            continue
        for alias in aliases:
            recognized.setdefault(normalize_enum_term(alias), canonical_value)
    resolved = recognized.get(token)
    if resolved is None:
        # Accept "full name (abbreviation)" in either order only when both
        # spellings already map independently to the same field-scoped value.
        pair = re.fullmatch(r"([^()]+)\(([^()]+)\)", token)
        if pair:
            left, right = (recognized.get(part.strip()) for part in pair.groups())
            if left == right:
                resolved = left
    if resolved is not None:
        return resolved, f"field-scoped alias: {str(value).strip()} -> {resolved}"
    if mappings:
        # A single field cannot assign different named techniques to owners or
        # stages. Whole registered terms may flag ambiguity, never a partial alias.
        # ASCII word boundaries allow Chinese text immediately next to an acronym.
        mentions = {
            target for term, target in recognized.items()
            if re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", token)
        }
        if len(mentions) > 1:
            return None, "multiple field vocabulary values in one source expression: " + ", ".join(sorted(mentions))
        if re.search(r"\bor\b|或者|或是|或", token):
            return None, "the source gives alternative techniques without choosing one"
    return None, None


def is_explicit_source_term(value: Any, policy: dict[str, Any]) -> bool:
    """True for a non-empty, non-placeholder source term, including new CV values."""
    return isinstance(value, (str, int, float)) and bool(str(value).strip()) and not is_forbidden_enum_fallback(value, policy)
