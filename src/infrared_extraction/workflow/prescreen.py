"""Fast local paper-level screening before expensive semantic extraction.

The gate is intentionally high-recall: it only says "do not send" when the
available source text contains no HgCdTe/MCT signal outside its references.
Any target-material mention with an extractable-object/result cue is sent to
the full workflow, where entity type and source state are handled in detail.
No model or network call is made here.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


PRESCREEN_VERSION = "paper-prescreen-v1"

REFERENCE_HEADING_RE = re.compile(
    r"^\s{0,3}(?:#{1,6}\s*)?(?:references|bibliography|literature cited|works cited)\s*:?\s*$",
    re.I,
)
TARGET_COMPACT_RE = re.compile(
    r"mercurycadmiumtelluride|hgcdte|hg1xcdxte|hg1xcdte|hg\d{1,3}cd\d{1,3}te"
)
MCT_WORD_RE = re.compile(r"\bmct\b", re.I)
MCT_CONTEXT_RE = re.compile(
    r"infrared|detector|photodiode|semiconductor|telluride|cadmium|\bhg\b|\bhgcdte\b",
    re.I,
)

SIGNAL_PATTERNS: dict[str, re.Pattern[str]] = {
    "material_or_entity": re.compile(
        r"\b(sample|specimen|wafer|film|layer|epilayer|alloy|substrate|superlattice|device|detector|photodiode|array|FPA|tunnel structure)\b",
        re.I,
    ),
    "process": re.compile(
        r"\b(growth|grown|MOCVD|MBE|epitax\w*|anneal\w*|passivat\w*|implant\w*|fabricat\w*)\b",
        re.I,
    ),
    "measured_or_calculated_result": re.compile(
        r"\b(measur\w*|experiment\w*|spectroscop\w*|Hall|conductiv\w*|responsiv\w*|detectiv\w*|R\s*0\s*A|NETD|cut.?off|wavelength|composition|band.?gap|mobility|carrier|thickness|doping|temperature|absorption|transmission|current|voltage|simulat\w*|model\w*|calculat\w*|theoretic\w*|table|figure|curve)\b",
        re.I,
    ),
}

REFERENCE_KEYS = {
    "reference", "references", "bibliography", "citations", "cited_references",
    "related_articles", "recommended_articles",
}
TITLE_KEYS = {"title", "article_title", "paper_title"}


def _without_reference_section(text: str) -> tuple[str, bool]:
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if REFERENCE_HEADING_RE.match(line):
            return "\n".join(lines[:index]), True
    return text, False


def _json_strings(value: Any, *, key: str = "") -> list[str]:
    if key.strip().lower().replace("-", "_") in REFERENCE_KEYS:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [part for item in value for part in _json_strings(item, key=key)]
    if isinstance(value, dict):
        output: list[str] = []
        for child_key, child in value.items():
            output.extend(_json_strings(child, key=str(child_key)))
        return output
    return []


def _json_title(value: Any) -> str | None:
    if isinstance(value, dict):
        for key, child in value.items():
            if str(key).lower().replace("-", "_") in TITLE_KEYS and isinstance(child, str) and child.strip():
                return child.strip()
        for child in value.values():
            found = _json_title(child)
            if found:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _json_title(child)
            if found:
                return found
    return None


def _read_source(source_dir: Path, paper_id: str) -> tuple[str, str | None, list[str], bool]:
    chunks: list[str] = []
    artifacts: list[str] = []
    title: str | None = None
    references_removed = False

    markdown_files = [source_dir / f"{paper_id}.md"]
    markdown_files.extend(sorted(source_dir.glob("*.md")))
    seen: set[Path] = set()
    for path in markdown_files:
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        body, removed = _without_reference_section(raw)
        references_removed = references_removed or removed
        if not title:
            for line in body.splitlines():
                match = re.match(r"^\s{0,3}#\s+(.+?)\s*$", line)
                if match:
                    title = match.group(1).strip()
                    break
        if not title:
            for line in body.splitlines()[:12]:
                candidate = re.sub(r"\s+", " ", line).strip()
                if len(candidate) >= 35 and not candidate.lower().startswith((
                    "this content has been downloaded", "citation:", "view online:",
                    "published by", "please note that", "download details:",
                    "subject classification", "phys.", "phys stat",
                )):
                    title = candidate[:300]
                    break
        if body.strip():
            chunks.append(body)
            artifacts.append(str(path.name))

    for name in ("article.json", "record.json", "content_list_process.json"):
        path = source_dir / name
        if not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not title:
            title = _json_title(payload)
        values = _json_strings(payload)
        if values:
            chunks.extend(values)
            artifacts.append(name)

    if not chunks:
        for path in sorted([*source_dir.glob("*.pdf"), *source_dir.glob("*.PDF")]):
            try:
                try:
                    import pymupdf as fitz  # type: ignore
                except ImportError:
                    import fitz  # type: ignore
                with fitz.open(str(path)) as document:
                    pdf_text = "\n".join(page.get_text("text") or "" for page in document)
            except Exception:
                continue
            body, removed = _without_reference_section(pdf_text)
            references_removed = references_removed or removed
            if body.strip():
                chunks.append(body)
                artifacts.append(path.name)

    return "\n".join(chunks), title, artifacts, references_removed


def _target_matches(text: str) -> tuple[list[str], list[str]]:
    # TeX command names such as \mathrm and \mathbf can be interleaved with
    # every element symbol, so remove commands before compacting formulas.
    tex_clean = re.sub(r"\\[a-zA-Z]+", "", text.lower())
    compact = re.sub(r"[^a-z0-9]+", "", tex_clean)
    formula_hits = sorted(set(match.group(0) for match in TARGET_COMPACT_RE.finditer(compact)))
    word_hits: list[str] = []
    if MCT_WORD_RE.search(text) and MCT_CONTEXT_RE.search(text):
        word_hits.append("MCT with HgCdTe/semiconductor context")
    if formula_hits:
        word_hits.extend(formula_hits)
    return sorted(set(word_hits)), formula_hits


def _signal_hits(text: str) -> dict[str, list[str]]:
    hits: dict[str, list[str]] = {}
    for category, pattern in SIGNAL_PATTERNS.items():
        found = sorted({match.group(0) for match in pattern.finditer(text)})
        if found:
            hits[category] = found[:12]
    return hits


def _contexts(text: str, terms: list[str], limit: int = 5) -> list[str]:
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines() if line.strip()]
    term_patterns = [re.compile(re.escape(term), re.I) for term in terms if term and len(term) > 2]
    output: list[str] = []
    seen: set[str] = set()
    for line in lines:
        if any(pattern.search(line) for pattern in term_patterns):
            excerpt = line[:420]
            if excerpt not in seen:
                seen.add(excerpt)
                output.append(excerpt)
                if len(output) >= limit:
                    break
    return output


def prescreen_paper(source_dir: Path, paper_id: str | None = None) -> dict[str, Any]:
    """Return one of two audited decisions without making any model call."""
    source_dir = source_dir.expanduser().resolve()
    resolved_paper_id = paper_id or source_dir.name
    text, title, artifacts, references_removed = _read_source(source_dir, resolved_paper_id)
    target_hits, formula_hits = _target_matches(text)
    signal_hits = _signal_hits(text)
    has_source = bool(text.strip())
    has_data_signal = bool(signal_hits)
    title_target = bool(title and _target_matches(title)[0])

    # High-recall rule: send target-material papers when the source contains
    # any extractable object, process, measurement, or calculated-result cue.
    # A target-specific title is also enough when the body text is very short
    # or structurally incomplete, so uncertain packages are not silently lost.
    if not source_dir.is_dir() or not has_source:
        decision = "SEND_TO_AI"
        reason = "Source text is unavailable; keep the paper in the queue so the source-quality gate can report the problem."
    elif target_hits and (has_data_signal or title_target or len(text) < 1800):
        decision = "SEND_TO_AI"
        reason = "HgCdTe/MCT is present in the paper source and extractable-data signals were found."
    elif target_hits:
        decision = "DO_NOT_SEND_TO_AI"
        reason = "HgCdTe/MCT is mentioned, but no extractable entity, process, measurement, or result signal was found."
    else:
        decision = "DO_NOT_SEND_TO_AI"
        reason = "No HgCdTe/MCT target-material signal was found outside the reference section."

    matched_terms = target_hits + [value for values in signal_hits.values() for value in values[:3]]
    return {
        "prescreen_version": PRESCREEN_VERSION,
        "paper_id": resolved_paper_id,
        "source_dir": str(source_dir),
        "title": title,
        "decision": decision,
        "send_to_ai": decision == "SEND_TO_AI",
        "reason": reason,
        "target_evidence": target_hits,
        "data_signal_categories": list(signal_hits),
        "data_signal_matches": signal_hits,
        "evidence_snippets": _contexts(text, matched_terms),
        "source_artifacts": artifacts,
        "source_text_chars": len(text),
        "references_section_removed": references_removed,
        "external_model_api_called": False,
    }
