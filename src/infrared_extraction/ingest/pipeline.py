"""Create a non-destructive evidence layer from one paper package."""

from __future__ import annotations

import hashlib
import html
import json
import mimetypes
import re
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterable

from .models import EvidenceBlock, InventoryItem

try:  # Optional at import time so replay/unit-only installations still work.
    import pymupdf as fitz  # type: ignore
except ImportError:  # pragma: no cover - exercised when the optional wheel is absent
    try:
        import fitz  # type: ignore
    except ImportError:
        fitz = None


PIPELINE_VERSION = "evidence-ingest-v3"
WHITESPACE_RE = re.compile(r"\s+")
SI_RE = re.compile(r"(^|[_.\- ])(si|supp|supplement|supporting)([_.\- ]|$)", re.I)
TABLE_LABEL_RE = re.compile(r"\bTable\s+([IVXLCDM]+|\d+[A-Za-z]?)\b", re.I)
FIGURE_LABEL_RE = re.compile(r"\bFig(?:ure)?\.?\s*([IVXLCDM]+|\d+[A-Za-z]?)\b", re.I)
FIGURE_CAPTION_HEAD_RE = re.compile(
    r"^\s*Fig(?:ure)?\.?\s*([IVXLCDM]+|\d+[A-Za-z]?)\s*[.:]", re.I
)
FIGURE_CAPTION_OCCURRENCE_RE = re.compile(
    r"(?<![A-Za-z0-9])Fig(?:ure)?\.?\s*([IVXLCDM]+|\d+[A-Za-z]?)\s*[.:]", re.I
)
FIGURE_HEAD_ONLY_RE = re.compile(
    r"^\s*Fig(?:ure)?\.?\s*([IVXLCDM]+|\d+[A-Za-z]?)\s*(?:[.:])?\s*$", re.I
)
MARKDOWN_IMAGE_RE = re.compile(r"!\[([^]]*)\]\(([^)]+)\)")
HTML_IMAGE_RE = re.compile(r"<img\b[^>]*\bsrc=[\"']([^\"']+)[\"'][^>]*>", re.I)
MARKDOWN_TABLE_SEPARATOR_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$")


@dataclass(frozen=True)
class IngestResult:
    paper_id: str
    output_dir: Path
    inventory_count: int
    evidence_count: int
    warnings: tuple[str, ...]


class _TableParser(HTMLParser):
    """Extract rows and cells from table HTML without trusting its markup."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if tag.lower() == "tr":
            self._row = []
        elif tag.lower() in {"td", "th"} and self._row is not None:
            self._cell = []

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in {"td", "th"} and self._cell is not None:
            assert self._row is not None
            self._row.append(normalize_text("".join(self._cell)))
            self._cell = None
        elif lowered == "tr" and self._row is not None:
            if any(self._row):
                self.rows.append(self._row)
            self._row = None


def normalize_text(value: str) -> str:
    return WHITESPACE_RE.sub(" ", value).strip()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def classify_file(relative: Path) -> str:
    lowered = relative.name.lower()
    suffix = relative.suffix.lower()
    if SI_RE.search(lowered):
        return "supporting_information"
    if lowered == "article.json":
        return "structured_article"
    if lowered in {"record.json", "content_list_process.json"}:
        return "metadata"
    if suffix == ".pdf":
        return "primary_pdf"
    if suffix in {".md", ".markdown"}:
        return "markdown_text"
    if suffix in {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}:
        return "image_asset"
    return "other"


def inventory_paper(paper_dir: Path) -> list[InventoryItem]:
    items: list[InventoryItem] = []
    for path in sorted(item for item in paper_dir.rglob("*") if item.is_file()):
        relative = path.relative_to(paper_dir)
        media_type, _ = mimetypes.guess_type(path.name)
        items.append(
            InventoryItem(
                relative_path=relative.as_posix(),
                role=classify_file(relative),
                media_type=media_type,
                size_bytes=path.stat().st_size,
                sha256=sha256_file(path),
            )
        )
    return items


def stable_evidence_id(
    paper_id: str,
    source_artifact: str,
    source_type: str,
    locator: str,
    text: str,
    image_path: str | None,
) -> str:
    identity = "\x1f".join(
        [paper_id, source_artifact, source_type, locator, text, image_path or ""]
    )
    return "EV-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]


def _paragraph_text(item: dict[str, Any]) -> str:
    value = item.get("paragraph", "")
    if isinstance(value, list):
        return "\n".join(str(part) for part in value if part is not None).strip()
    return str(value or "").strip()


def _canonical_figure_label(value: str | None) -> str | None:
    if not value:
        return None
    match = FIGURE_CAPTION_HEAD_RE.match(value) or FIGURE_HEAD_ONLY_RE.match(value)
    if not match:
        return None
    return f"Fig. {match.group(1)}"


def _split_caption_piece(value: str) -> list[str]:
    """Split concatenated caption headings while leaving in-caption references intact.

    Structured extractors normally return each caption as a separate paragraph
    item. Some packages join them into one string. A later figure label is
    treated as a new caption only when it begins a new line or follows a
    sentence boundary; inline references such as "see Fig. 2" remain in place.
    """
    matches = list(FIGURE_CAPTION_OCCURRENCE_RE.finditer(value))
    starts: list[int] = []
    for match in matches:
        prefix = value[:match.start()]
        if not starts:
            if not prefix.strip():
                starts.append(match.start())
            continue
        between = value[starts[-1]:match.start()]
        if "\n" in between or re.search(r"[.!?]\s*$", prefix):
            starts.append(match.start())

    if len(starts) <= 1:
        return [value.strip()] if value.strip() else []
    segments = [value[start:end].strip() for start, end in zip(starts, [*starts[1:], len(value)])]
    return [segment for segment in segments if segment]


def _figure_captions(item: dict[str, Any]) -> list[tuple[str, str | None]]:
    value = item.get("paragraph", "")
    raw_parts = value if isinstance(value, list) else [value]
    captions: list[tuple[str, str | None]] = []
    for raw_part in raw_parts:
        if raw_part is None:
            continue
        for line in _split_caption_piece(str(raw_part)):
            captions.append((line, _canonical_figure_label(line)))
    return captions


def _apply_figure_link_overrides(
    blocks: list[EvidenceBlock],
    overrides: dict[str, Any] | None,
    inventory: list[InventoryItem],
    paper_id: str,
) -> tuple[list[EvidenceBlock], list[dict[str, Any]]]:
    """Apply explicit, hash-guarded human links to ambiguous multi-caption crops."""
    if not overrides:
        return blocks, []
    records = overrides.get("links", [])
    if not isinstance(records, list):
        raise ValueError("figure_link_overrides.links must be a list")
    inventory_hashes = {item.relative_path: item.sha256 for item in inventory}
    output = list(blocks)
    applied: list[dict[str, Any]] = []

    for record in records:
        if not isinstance(record, dict) or record.get("paper_id") != paper_id:
            continue
        paragraph_index = record.get("paragraph_idx")
        image_path = str(record.get("image_path") or "").replace("\\", "/")
        figure_label = _canonical_figure_label(str(record.get("caption_label") or ""))
        if not isinstance(paragraph_index, int) or not image_path or not figure_label:
            raise ValueError(f"Invalid figure link override: {record!r}")
        actual_hash = inventory_hashes.get(image_path)
        expected_hash = record.get("image_sha256")
        if not actual_hash or actual_hash != expected_hash:
            raise ValueError(
                f"Figure link override image hash mismatch for {paper_id} {image_path}: "
                f"expected {expected_hash}, found {actual_hash}"
            )

        image_matches = [
            index for index, block in enumerate(output)
            if block.source_type == "figure"
            and block.image_path == image_path
            and block.paragraph_index == paragraph_index
            and block.metadata.get("caption_association_status") == "ambiguous_multiple_captions"
        ]
        caption_matches = [
            index for index, block in enumerate(output)
            if block.source_type == "figure"
            and block.image_path is None
            and block.paragraph_index == paragraph_index
            and block.metadata.get("caption_label") == figure_label
        ]
        if len(image_matches) != 1 or len(caption_matches) != 1:
            raise ValueError(
                f"Figure link override expected exactly one ambiguous image and one caption "
                f"for {paper_id} paragraph {paragraph_index} {figure_label}; "
                f"found images={len(image_matches)}, captions={len(caption_matches)}"
            )
        image_index, caption_index = image_matches[0], caption_matches[0]
        image_block, caption_block = output[image_index], output[caption_index]
        expected_text = record.get("expected_caption_text")
        if expected_text is not None and caption_block.text.strip() != str(expected_text).strip():
            raise ValueError(
                f"Figure link override caption text changed for {paper_id} "
                f"paragraph {paragraph_index} {figure_label}"
            )

        metadata = dict(image_block.metadata)
        metadata.update({
            "caption_association_status": "manually_verified",
            "caption_association_method": "hash_guarded_visual_adjudication",
            "caption_label": figure_label,
            "caption_link_decision_id": record.get("decision_id"),
            "caption_link_rationale": record.get("rationale"),
            "caption_source_artifact": caption_block.source_artifact,
            "caption_source_paragraph_idx": caption_block.paragraph_index,
            "caption_source_segment_index": caption_block.metadata.get("caption_segment_index"),
            "caption_candidates": [figure_label],
            "previous_head_label": metadata.get("explicit_head"),
        })
        metadata.pop("caption_candidate_evidence_ids", None)
        new_id = stable_evidence_id(
            paper_id,
            image_block.source_artifact,
            "figure",
            figure_label,
            caption_block.text,
            image_path,
        )
        output[image_index] = replace(
            image_block,
            evidence_id=new_id,
            source_locator=figure_label,
            text=caption_block.text,
            normalized_text=normalize_text(caption_block.text),
            text_char_start=0,
            text_char_end=len(caption_block.text),
            metadata=metadata,
        )
        output.pop(caption_index)
        applied.append({
            "decision_id": record.get("decision_id"),
            "paper_id": paper_id,
            "paragraph_idx": paragraph_index,
            "image_path": image_path,
            "image_sha256": actual_hash,
            "caption_label": figure_label,
            "evidence_id": new_id,
            "method": "hash_guarded_visual_adjudication",
        })

    evidence_ids = [block.evidence_id for block in output]
    if len(evidence_ids) != len(set(evidence_ids)):
        raise ValueError("Evidence ID collision after figure link overrides")
    return output, applied


def _table_rows(raw_html: str) -> list[list[str]]:
    parser = _TableParser()
    parser.feed(raw_html)
    parser.close()
    return parser.rows


def _rows_as_text(rows: Iterable[Iterable[str]]) -> str:
    return "\n".join(" | ".join(cell for cell in row) for row in rows)


def _compact_for_search(value: str) -> str:
    """Normalize text only for PDF matching; the evidence text is unchanged."""
    value = value.replace("−", "-").replace("–", "-").replace("—", "-")
    value = value.replace("μ", "µ").replace("\\mu", "µ")
    return re.sub(r"[^\w%µΩ·.+\-/]+", "", value, flags=re.UNICODE).lower()


def _pdf_page_texts(pdf_path: Path) -> list[str]:
    """Read PDF text page-by-page when PyMuPDF is available."""
    if fitz is None:
        return []
    try:
        document = fitz.open(str(pdf_path))
    except Exception:
        return []
    try:
        return [page.get_text("text") or "" for page in document]
    finally:
        document.close()


def _best_pdf_page(text: str, page_texts: list[str], parser_page_index: int | None) -> tuple[int | None, list[float] | None, str]:
    """Find a physical PDF page using exact/partial text overlap.

    ``article.json`` page numbers are parser indices, not physical PDF pages.
    A match is therefore required before assigning ``pdf_page_number``.
    """
    needle = _compact_for_search(text)
    if len(needle) < 12 or not page_texts:
        return None, None, "unverified_parser_page_index"
    order = list(range(len(page_texts)))
    if parser_page_index is not None:
        nearby = [index for index in range(max(0, parser_page_index - 2), min(len(page_texts), parser_page_index + 3))]
        order = nearby + [index for index in order if index not in nearby]
    # Matching a substantial prefix is more robust to column order and OCR
    # whitespace than requiring the whole paragraph to be present.
    prefix = needle[: min(160, len(needle))]
    best_index: int | None = None
    best_score = 0.0
    for index in order:
        candidate = _compact_for_search(page_texts[index])
        if prefix and prefix in candidate:
            return index, None, "calibrated_text_match"
        tokens = [token for token in re.findall(r"[a-z]{3,}|\d+(?:\.\d+)?", needle) if len(token) >= 3]
        if not tokens:
            continue
        score = sum(token in candidate for token in tokens) / len(tokens)
        if score > best_score:
            best_index, best_score = index, score
    if best_index is None or best_score < 0.55:
        return None, None, "unverified_parser_page_index"
    return best_index, None, "calibrated_token_overlap"


def _pdf_block_bbox(document: Any, page_index: int, text: str) -> list[float] | None:
    """Return a block-level PDF rectangle when text overlap is reliable."""
    if fitz is None or not text:
        return None
    try:
        page = document[page_index]
        target = set(re.findall(r"[A-Za-z0-9%µΩ]{3,}", text.lower()))
        if not target:
            return None
        best: tuple[float, list[float]] | None = None
        for item in page.get_text("blocks"):
            if len(item) < 5:
                continue
            block_text = str(item[4])
            tokens = set(re.findall(r"[A-Za-z0-9%µΩ]{3,}", block_text.lower()))
            overlap = len(target & tokens) / max(1, len(target))
            if overlap < 0.35:
                continue
            bbox = [float(item[0]), float(item[1]), float(item[2]), float(item[3])]
            if best is None or overlap > best[0]:
                best = (overlap, bbox)
        return best[1] if best else None
    except Exception:
        return None


def _calibrate_pdf_locations(blocks: list[EvidenceBlock], pdf_path: Path | None) -> tuple[list[EvidenceBlock], list[str], list[str]]:
    """Attach physical page and optional text-box hints without changing source text."""
    if pdf_path is None or not pdf_path.is_file():
        return blocks, [], ["No primary PDF available for page calibration"]
    page_texts = _pdf_page_texts(pdf_path)
    if not page_texts:
        return blocks, [], ["PyMuPDF unavailable or PDF text extraction failed; physical page calibration skipped"]
    calibrated: list[EvidenceBlock] = []
    matched_pages: set[int] = set()
    document = None
    try:
        if fitz is not None:
            document = fitz.open(str(pdf_path))
    except Exception:
        document = None
    for block in blocks:
        page_index, _bbox, status = _best_pdf_page(block.text, page_texts, block.parser_page_index)
        bbox = _pdf_block_bbox(document, page_index, block.text) if document is not None and page_index is not None else None
        if page_index is not None:
            matched_pages.add(page_index)
        metadata = dict(block.metadata)
        metadata["locator_precision"] = "pdf_text_block" if bbox else ("pdf_page" if page_index is not None else "parser_only")
        calibrated.append(EvidenceBlock(
            **{**block.to_dict(),
               "pdf_page_number": page_index + 1 if page_index is not None else None,
               "page_number_status": status,
               "text_char_start": 0,
               "text_char_end": len(block.text),
               "pdf_bbox": bbox},
        ))
        calibrated[-1] = EvidenceBlock(**{**calibrated[-1].to_dict(), "metadata": metadata})
    if document is not None:
        document.close()
    warnings = [] if all(item.page_number_status.startswith("calibrated") for item in calibrated) else [
        f"{sum(item.page_number_status.startswith('calibrated') for item in calibrated)}/{len(calibrated)} evidence blocks calibrated to physical PDF pages"
    ]
    return calibrated, sorted(matched_pages), warnings


def _pdf_fallback_blocks(paper_id: str, pdf_path: Path, represented_pages: set[int]) -> list[EvidenceBlock]:
    """Create page-level fallback evidence only for PDF pages not represented above."""
    page_texts = _pdf_page_texts(pdf_path)
    blocks: list[EvidenceBlock] = []
    for page_index, page_text in enumerate(page_texts):
        text = normalize_text(page_text)
        if page_index in represented_pages or len(text) < 40:
            continue
        locator = f"pdf_page={page_index + 1}"
        blocks.append(EvidenceBlock(
            evidence_id=stable_evidence_id(paper_id, pdf_path.name, "paragraph", locator, text, None),
            paper_id=paper_id,
            source_document=pdf_path.name,
            source_artifact=pdf_path.name,
            source_type="paragraph",
            source_locator=locator,
            parser_page_index=page_index,
            pdf_page_number=page_index + 1,
            page_number_status="calibrated_pdf_page",
            section=None,
            paragraph_index=None,
            text=text,
            normalized_text=normalize_text(text),
            metadata={"generated_from_pdf_fallback": True},
            text_char_start=0,
            text_char_end=len(text),
        ))
    return blocks


def _unreferenced_image_blocks(paper_dir: Path, inventory: list[InventoryItem], blocks: list[EvidenceBlock]) -> list[EvidenceBlock]:
    """Expose image assets that article.json/Markdown did not link explicitly.

    Some downloaded paper packages keep figures only in ``images/`` while the
    structured parser drops the figure nodes. Keeping a figure evidence block
    is lossless and lets the optional vision stage decide whether it contains
    extractable values.
    """
    referenced = {str(block.image_path or "").replace("\\", "/").lower() for block in blocks if block.image_path}
    added: list[EvidenceBlock] = []
    for item in inventory:
        if item.role != "image_asset" or item.relative_path.lower() in referenced:
            continue
        locator = f"image_asset@{item.relative_path}"
        added.append(EvidenceBlock(
            evidence_id=stable_evidence_id(paper_dir.name, item.relative_path, "figure", locator, "", item.relative_path),
            paper_id=paper_dir.name,
            source_document=_primary_pdf(inventory) or item.relative_path,
            source_artifact=item.relative_path,
            source_type="figure",
            source_locator=locator,
            parser_page_index=None,
            pdf_page_number=None,
            page_number_status="missing",
            section=None,
            paragraph_index=None,
            text="",
            normalized_text="",
            image_path=item.relative_path,
            metadata={"unreferenced_image_asset": True},
            text_char_start=0,
            text_char_end=0,
        ))
    return added


def _markdown_row(line: str) -> list[str]:
    value = line.strip().strip("|")
    return [normalize_text(part) for part in value.split("|")]


def _primary_pdf(inventory: list[InventoryItem]) -> str | None:
    candidates = [item.relative_path for item in inventory if item.role == "primary_pdf"]
    return candidates[0] if candidates else None


def blocks_from_article_json(
    paper_dir: Path,
    inventory: list[InventoryItem],
) -> tuple[list[EvidenceBlock], dict[str, Any], list[str]]:
    article_path = paper_dir / "article.json"
    payload = json.loads(article_path.read_text(encoding="utf-8"))
    paragraphs = payload.get("paragraphs", [])
    if not isinstance(paragraphs, list):
        raise ValueError("article.json field 'paragraphs' must be a list")

    paper_id = paper_dir.name
    source_document = _primary_pdf(inventory)
    blocks: list[EvidenceBlock] = []
    warnings: list[str] = []
    max_page_index: int | None = None
    current_section: str | None = None
    recent_prose: list[str] = []

    for ordinal, item in enumerate(paragraphs):
        if not isinstance(item, dict):
            warnings.append(f"paragraphs[{ordinal}] is not an object and was skipped")
            continue

        paragraph_index = item.get("paragraph_idx")
        if not isinstance(paragraph_index, int):
            paragraph_index = ordinal
        page_index = item.get("pagenum")
        if not isinstance(page_index, int):
            page_index = None
        elif max_page_index is None or page_index > max_page_index:
            max_page_index = page_index

        raw_type = str(item.get("type") or "body_div")
        explicit_head = normalize_text(str(item.get("head") or "")) or None
        # Table/figure heads are local labels (for example, "Fig. 2"), not
        # document sections. Only prose headings advance the inherited section.
        if raw_type == "body_div" and explicit_head:
            current_section = explicit_head
        section = (explicit_head or current_section) if raw_type == "body_div" else current_section
        image_rel = item.get("path")
        image_path = str(image_rel).replace("\\", "/") if image_rel else None
        polygon = item.get("poly")
        if not isinstance(polygon, list) or not all(
            isinstance(value, (int, float)) for value in polygon
        ):
            polygon = None

        table_rows: list[list[str]] | None = None
        metadata: dict[str, Any] = {}
        emissions: list[dict[str, Any]] | None = None
        if raw_type == "body_table_div":
            source_type = "table"
            table_rows = _table_rows(str(item.get("html") or ""))
            caption = _paragraph_text(item)
            footnotes = item.get("table_footnote")
            if isinstance(footnotes, list):
                metadata["table_footnotes"] = [str(value) for value in footnotes]
            text_parts = [caption, _rows_as_text(table_rows)]
            text = "\n".join(part for part in text_parts if part).strip()
            locator = explicit_head or f"table@paragraph_idx={paragraph_index}"
            if not explicit_head:
                matches = TABLE_LABEL_RE.findall(" ".join(recent_prose[-3:]))
                if matches:
                    metadata["label_candidate"] = f"Table {matches[-1]}"
                    metadata["label_candidate_source"] = "preceding_prose"
        elif raw_type == "body_figure_div":
            source_type = "figure"
            captions = _figure_captions(item)
            explicit_label = _canonical_figure_label(explicit_head)
            footnotes = item.get("img_footnote")
            if isinstance(footnotes, list):
                metadata["image_footnotes"] = [str(value) for value in footnotes]
            if len(captions) > 1:
                caption_emissions: list[dict[str, Any]] = []
                for caption_index, (caption_text, caption_label) in enumerate(captions, start=1):
                    caption_locator = caption_label or (
                        f"figure_caption@paragraph_idx={paragraph_index}#{caption_index}"
                    )
                    caption_emissions.append({
                        "source_type": "figure",
                        "source_locator": caption_locator,
                        "text": caption_text,
                        "image_path": None,
                        "metadata": {
                            "caption_role": "caption_text",
                            "caption_label": caption_label,
                            "caption_segment_index": caption_index,
                            "split_from_multi_caption": True,
                            "explicit_head": explicit_head,
                            "image_footnotes": metadata.get("image_footnotes", []),
                        },
                    })
                emissions = list(caption_emissions)
                if image_path:
                    image_metadata = {
                        "caption_role": "figure_image",
                        "caption_association_status": "ambiguous_multiple_captions",
                        "caption_candidates": [label for _text, label in captions if label],
                        "caption_candidate_evidence_ids": [
                            stable_evidence_id(
                                paper_id, "article.json", "figure", part["source_locator"],
                                part["text"], None,
                            )
                            for part in caption_emissions
                        ],
                        "explicit_head": explicit_head,
                        "image_footnotes": metadata.get("image_footnotes", []),
                    }
                    emissions.append({
                        "source_type": "figure",
                        "source_locator": f"figure_image@paragraph_idx={paragraph_index}",
                        "text": "",
                        "image_path": image_path,
                        "metadata": image_metadata,
                    })
                warnings.append(
                    f"Split {len(captions)} captions at paragraph {paragraph_index}; "
                    "image-caption association left unresolved pending explicit review"
                )
            else:
                text = captions[0][0] if captions else ""
                caption_label = captions[0][1] if captions else None
                if caption_label and explicit_label and caption_label != explicit_label:
                    locator = caption_label
                    metadata["caption_head_label_conflict"] = {
                        "caption_label": caption_label,
                        "explicit_head": explicit_head,
                        "resolution": "single_caption_text_label",
                    }
                else:
                    locator = explicit_head or caption_label or f"figure@paragraph_idx={paragraph_index}"
                metadata["caption_role"] = "caption_and_image" if image_path else "caption_text"
                metadata["caption_label"] = caption_label or explicit_label
                metadata["explicit_head"] = explicit_head
                if not caption_label and not explicit_label:
                    matches = FIGURE_LABEL_RE.findall(" ".join(recent_prose[-3:]))
                    if matches:
                        metadata["label_candidate"] = f"Fig. {matches[-1]}"
                        metadata["label_candidate_source"] = "preceding_prose"
                if not image_path:
                    metadata["caption_association_status"] = "no_image_asset_in_source_record"
                emissions = [{
                    "source_type": "figure",
                    "source_locator": locator,
                    "text": text,
                    "image_path": image_path,
                    "metadata": metadata,
                }]
        else:
            source_type = "paragraph"
            text = _paragraph_text(item)
            locator = f"paragraph_idx={paragraph_index}"

        if emissions is None:
            emissions = [{
                "source_type": source_type,
                "source_locator": locator,
                "text": text,
                "image_path": image_path,
                "metadata": metadata,
            }]
        for emission in emissions:
            emitted_text = str(emission["text"])
            emitted_image_path = emission.get("image_path")
            if not emitted_text and not emitted_image_path:
                continue
            emitted_type = str(emission["source_type"])
            emitted_locator = str(emission["source_locator"])
            evidence_id = stable_evidence_id(
                paper_id, "article.json", emitted_type, emitted_locator,
                emitted_text, emitted_image_path,
            )
            blocks.append(EvidenceBlock(
                evidence_id=evidence_id,
                paper_id=paper_id,
                source_document=source_document,
                source_artifact="article.json",
                source_type=emitted_type,
                source_locator=emitted_locator,
                parser_page_index=page_index,
                pdf_page_number=None,
                page_number_status=(
                    "unverified_parser_page_index" if page_index is not None else "missing"
                ),
                section=section,
                paragraph_index=paragraph_index,
                text=emitted_text,
                normalized_text=normalize_text(emitted_text),
                image_path=emitted_image_path,
                image_polygon=polygon if emitted_image_path else None,
                table_rows=table_rows,
                metadata=emission["metadata"],
                text_char_start=0,
                text_char_end=len(emitted_text),
            ))
        if source_type == "paragraph" and text:
            recent_prose.append(normalize_text(text))

    article_metadata = {
        key: payload.get(key)
        for key in ("title", "authors", "authorship", "keywords", "abstracts")
        if key in payload
    }
    article_metadata["parser_page_count_candidate"] = (
        max_page_index + 1 if max_page_index is not None else None
    )
    article_metadata["parser_page_count_status"] = "unverified_against_pdf"
    return blocks, article_metadata, warnings


def blocks_from_markdown(
    paper_dir: Path,
    inventory: list[InventoryItem],
    relative_paths: list[str] | None = None,
) -> tuple[list[EvidenceBlock], dict[str, Any], list[str]]:
    markdown_files = relative_paths or [
        item.relative_path for item in inventory if item.role == "markdown_text"
    ]
    if not markdown_files:
        return [], {}, ["No article.json or Markdown source was available"]

    blocks: list[EvidenceBlock] = []
    source_document = _primary_pdf(inventory)
    for relative in markdown_files:
        raw = (paper_dir / relative).read_text(encoding="utf-8", errors="replace")
        section: str | None = None
        prose: list[str] = []
        table_lines: list[str] = []
        ordinal = 0

        def emit(source_type: str, text: str, *, table_rows: list[list[str]] | None = None, image_path: str | None = None, locator: str | None = None, metadata: dict[str, Any] | None = None) -> None:
            nonlocal ordinal
            text = text.strip()
            if not text and not image_path:
                return
            locator_value = locator or f"{relative}#block={ordinal}"
            blocks.append(EvidenceBlock(
                evidence_id=stable_evidence_id(paper_dir.name, relative, source_type, locator_value, text, image_path),
                paper_id=paper_dir.name,
                source_document=source_document or relative,
                source_artifact=relative,
                source_type=source_type,
                source_locator=locator_value,
                parser_page_index=None,
                pdf_page_number=None,
                page_number_status="missing",
                section=section,
                paragraph_index=ordinal,
                text=text,
                normalized_text=normalize_text(text),
                image_path=image_path,
                table_rows=table_rows,
                metadata=metadata or {},
                text_char_start=0,
                text_char_end=len(text),
            ))
            ordinal += 1

        def flush_table() -> None:
            nonlocal table_lines
            if not table_lines:
                return
            rows = [_markdown_row(line) for line in table_lines if not MARKDOWN_TABLE_SEPARATOR_RE.match(line)]
            table_lines = []
            if rows:
                emit("table", _rows_as_text(rows), table_rows=rows)

        def flush_prose() -> None:
            nonlocal prose
            text = "\n".join(prose).strip()
            prose = []
            emit("paragraph", text)

        for line in raw.splitlines():
            heading = re.match(r"^#{1,6}\s+(.+?)\s*$", line)
            image_match = MARKDOWN_IMAGE_RE.search(line) or HTML_IMAGE_RE.search(line)
            if line.strip().startswith("|") and "|" in line.strip()[1:]:
                flush_prose()
                table_lines.append(line)
                continue
            if table_lines:
                flush_table()
            if image_match:
                flush_prose()
                image_ref = image_match.group(2) if isinstance(image_match, re.Match) and image_match.lastindex and image_match.lastindex >= 2 else image_match.group(1)
                image_ref = image_ref.strip().strip("<>")
                if not re.match(r"^[a-z]+://", image_ref, re.I):
                    image_path = str((Path(relative).parent / image_ref).as_posix())
                    emit("figure", normalize_text(line), image_path=image_path)
                continue
            if heading:
                flush_prose()
                section = normalize_text(heading.group(1)) or None
                prose.append(line)
            elif line.strip():
                prose.append(line)
            else:
                flush_prose()
        flush_table()
        flush_prose()
    return blocks, {"markdown_sources": markdown_files}, [
        "Markdown parser preserves headings, tables, and image links; physical page anchors require PDF calibration"
    ]


def blocks_from_pdf(
    paper_dir: Path,
    inventory: list[InventoryItem],
) -> tuple[list[EvidenceBlock], dict[str, Any], list[str]]:
    """Fallback page evidence for PDF-only packages or unrepresented pages."""
    relative = _primary_pdf(inventory)
    if not relative:
        return [], {}, ["No primary PDF was available"]
    pdf_path = paper_dir / relative
    page_texts = _pdf_page_texts(pdf_path)
    if not page_texts:
        return [], {}, ["PyMuPDF unavailable or PDF text extraction failed"]
    blocks: list[EvidenceBlock] = []
    for page_index, raw in enumerate(page_texts):
        text = normalize_text(raw)
        if len(text) < 20:
            continue
        locator = f"pdf_page={page_index + 1}"
        blocks.append(EvidenceBlock(
            evidence_id=stable_evidence_id(paper_dir.name, relative, "paragraph", locator, text, None),
            paper_id=paper_dir.name,
            source_document=relative,
            source_artifact=relative,
            source_type="paragraph",
            source_locator=locator,
            parser_page_index=page_index,
            pdf_page_number=page_index + 1,
            page_number_status="calibrated_pdf_page",
            section=None,
            paragraph_index=None,
            text=text,
            normalized_text=normalize_text(text),
            metadata={"generated_from_pdf_fallback": True},
            text_char_start=0,
            text_char_end=len(text),
        ))
    return blocks, {"pdf_page_count": len(page_texts)}, []


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _markdown_table(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    padded = [row + [""] * (width - len(row)) for row in rows]

    def escape_cell(value: str) -> str:
        return value.replace("|", "\\|").replace("\n", " ")

    header = padded[0]
    lines = ["| " + " | ".join(escape_cell(cell) for cell in header) + " |"]
    lines.append("| " + " | ".join("---" for _ in range(width)) + " |")
    for row in padded[1:]:
        lines.append("| " + " | ".join(escape_cell(cell) for cell in row) + " |")
    return "\n".join(lines)


def write_review_markdown(
    path: Path, paper_dir: Path, metadata: dict[str, Any], blocks: list[EvidenceBlock]
) -> None:
    title = normalize_text(str(metadata.get("title") or paper_dir.name))
    lines = [f"# {title}", "", f"Paper package: `{paper_dir}`", ""]
    for block in blocks:
        lines.extend(
            [
                f'<a id="{block.evidence_id}"></a>',
                f"<!-- evidence_id={block.evidence_id} locator={block.source_locator} -->",
            ]
        )
        if block.source_type == "table":
            lines.extend([f"## {block.section or block.source_locator}", ""])
            if block.table_rows:
                lines.extend([_markdown_table(block.table_rows), ""])
            elif block.text:
                lines.extend([block.text, ""])
        elif block.source_type == "figure":
            lines.extend([f"## {block.section or block.source_locator}", ""])
            if block.image_path:
                absolute_image = (paper_dir / block.image_path).resolve()
                lines.extend([f"![{block.section or 'figure'}]({absolute_image.as_posix()})", ""])
            if block.text:
                lines.extend([block.text, ""])
            prefilter = block.metadata.get("vision_prefilter") if isinstance(block.metadata, dict) else None
            if isinstance(prefilter, dict):
                decision = "未发送给视觉模型" if prefilter.get("decision") == "skip" else "已进入视觉模型候选"
                lines.extend([
                    "### Vision prefilter",
                    "",
                    f"- {decision}",
                    f"- 原因：{prefilter.get('reason') or '未记录'}",
                    "",
                ])
            vision = block.metadata.get("vision_analysis") if isinstance(block.metadata, dict) else None
            if isinstance(vision, dict):
                lines.extend(["### Vision analysis", "", "```json", json.dumps(vision, ensure_ascii=False, indent=2), "```", ""])
        else:
            if block.text:
                lines.extend([block.text, ""])
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _safe_table_html(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    rendered_rows = []
    for row_index, row in enumerate(rows):
        tag = "th" if row_index == 0 else "td"
        cells = "".join(f"<{tag}>{html.escape(cell)}</{tag}>" for cell in row)
        rendered_rows.append(f"<tr>{cells}</tr>")
    return "<table>" + "".join(rendered_rows) + "</table>"


def write_review_html(
    path: Path, paper_dir: Path, metadata: dict[str, Any], blocks: list[EvidenceBlock]
) -> None:
    title = normalize_text(str(metadata.get("title") or paper_dir.name))
    body: list[str] = [f"<h1>{html.escape(title)}</h1>"]
    for block in blocks:
        body.append(
            f'<section id="{html.escape(block.evidence_id)}" '
            f'data-locator="{html.escape(block.source_locator)}" '
            f'data-pdf-page="{html.escape(str(block.pdf_page_number or ""))}" '
            f'data-pdf-bbox="{html.escape(json.dumps(block.pdf_bbox or []))}">'
        )
        body.append(f'<div class="evidence-id">{html.escape(block.evidence_id)}</div>')
        if block.source_type in {"table", "figure"}:
            body.append(f"<h2>{html.escape(block.section or block.source_locator)}</h2>")
        if block.source_type == "table" and block.table_rows:
            body.append(_safe_table_html(block.table_rows))
        elif block.source_type == "figure" and block.image_path:
            image_uri = (paper_dir / block.image_path).resolve().as_uri()
            body.append(
                f'<img src="{html.escape(image_uri)}" '
                f'alt="{html.escape(block.section or "figure")}">'
            )
        if block.text and block.source_type != "table":
            body.append(f"<p>{html.escape(block.text)}</p>")
        prefilter = block.metadata.get("vision_prefilter") if isinstance(block.metadata, dict) else None
        if isinstance(prefilter, dict):
            decision = "未发送给视觉模型" if prefilter.get("decision") == "skip" else "已进入视觉模型候选"
            body.append(
                "<details><summary>Vision prefilter: " + html.escape(decision) + "</summary>"
                f"<pre>{html.escape(json.dumps(prefilter, ensure_ascii=False, indent=2))}</pre></details>"
            )
        vision = block.metadata.get("vision_analysis") if isinstance(block.metadata, dict) else None
        if isinstance(vision, dict):
            body.append(
                "<details><summary>Vision analysis (machine-derived)</summary>"
                f"<pre>{html.escape(json.dumps(vision, ensure_ascii=False, indent=2))}</pre></details>"
            )
        body.append("</section>")

    document = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{title}</title>
<style>
body{{font:16px/1.6 system-ui,sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem;color:#202124}}
section{{margin:1.2rem 0;padding-top:.4rem;border-top:1px solid #ddd}}
.evidence-id{{font:12px monospace;color:#666}} table{{border-collapse:collapse;width:100%;overflow-wrap:anywhere}}
th,td{{border:1px solid #ccc;padding:.35rem;text-align:left;vertical-align:top}} th{{background:#eef3f8}}
img{{max-width:100%;height:auto}} p{{white-space:pre-wrap}}
</style></head><body>{body}</body></html>
""".format(title=html.escape(title), body="\n".join(body))
    path.write_text(document, encoding="utf-8")


def ingest_paper(
    paper_dir: Path,
    output_dir: Path,
    *,
    figure_link_overrides: Path | dict[str, Any] | None = None,
) -> IngestResult:
    paper_dir = paper_dir.resolve()
    output_dir = output_dir.resolve()
    if not paper_dir.is_dir():
        raise FileNotFoundError(f"Paper package does not exist: {paper_dir}")
    if output_dir == paper_dir or paper_dir in output_dir.parents:
        raise ValueError("Output directory must be outside the immutable paper package")

    inventory = inventory_paper(paper_dir)
    if not inventory:
        raise ValueError(f"Paper package is empty: {paper_dir}")

    pdf_relative = _primary_pdf(inventory)
    pdf_path = paper_dir / pdf_relative if pdf_relative else None
    override_document: dict[str, Any] | None
    if isinstance(figure_link_overrides, Path):
        override_document = json.loads(figure_link_overrides.read_text(encoding="utf-8"))
        override_source = str(figure_link_overrides.resolve())
    elif isinstance(figure_link_overrides, dict):
        override_document = figure_link_overrides
        override_source = "inline"
    else:
        override_document = None
        override_source = None
    if (paper_dir / "article.json").is_file():
        blocks, metadata, warnings = blocks_from_article_json(paper_dir, inventory)
        parser = "article_json"
    else:
        blocks, metadata, warnings = blocks_from_markdown(paper_dir, inventory)
        parser = "markdown_fallback"
        if not blocks and pdf_path is not None:
            blocks, pdf_metadata, pdf_warnings = blocks_from_pdf(paper_dir, inventory)
            metadata.update(pdf_metadata)
            warnings.extend(pdf_warnings)
            if blocks:
                parser = "pdf_fallback"

    blocks, applied_figure_links = _apply_figure_link_overrides(
        blocks, override_document, inventory, paper_dir.name
    )
    if applied_figure_links:
        warnings.append(
            f"Applied {len(applied_figure_links)} hash-guarded visual figure-caption link override(s)"
        )
    if (paper_dir / "article.json").is_file():
        supporting_markdown = [
            item.relative_path for item in inventory
            if item.role == "supporting_information" and item.relative_path.lower().endswith((".md", ".markdown"))
        ]
        if supporting_markdown:
            si_blocks, si_metadata, si_warnings = blocks_from_markdown(paper_dir, inventory, supporting_markdown)
            blocks.extend(si_blocks)
            metadata["supporting_information"] = si_metadata
            warnings.extend(si_warnings)

    orphan_images = _unreferenced_image_blocks(paper_dir, inventory, blocks)
    if orphan_images:
        blocks.extend(orphan_images)
        warnings.append(f"Added {len(orphan_images)} unreferenced image asset evidence blocks")

    if pdf_path is not None:
        pdf_texts = _pdf_page_texts(pdf_path)
        extracted_chars = sum(len(text.strip()) for text in pdf_texts)
        if metadata.get("ocr_status") is None:
            metadata["ocr_status"] = "native" if extracted_chars >= 200 else "ocr_dirty"
        if metadata["ocr_status"] == "ocr_dirty":
            warnings.append("PDF has little native text; OCR is required before pixel/text extraction can be considered complete")
    elif metadata.get("ocr_status") is None:
        metadata["ocr_status"] = "not_available"

    # Calibrate parser page indices against the physical PDF whenever possible.
    # This is a derived operation and never changes the paper package.
    represented_pages: set[int] = set()
    if blocks and pdf_path is not None:
        blocks, matched_pages, calibration_warnings = _calibrate_pdf_locations(blocks, pdf_path)
        represented_pages.update(matched_pages)
        warnings.extend(calibration_warnings)

    # A structured parser can omit a page or an SI/appendix.  Add only
    # unrepresented PDF pages as bounded fallback evidence, avoiding a second
    # full copy of the paper when article.json already covers the page.
    if pdf_path is not None and fitz is not None:
        fallback = _pdf_fallback_blocks(paper_dir.name, pdf_path, represented_pages)
        if fallback:
            blocks.extend(fallback)
            warnings.append(f"Added {len(fallback)} unrepresented PDF page fallback evidence blocks")
        metadata["pdf_page_count"] = len(_pdf_page_texts(pdf_path))
        metadata["represented_pdf_pages"] = sorted(page + 1 for page in represented_pages)
        metadata["pdf_calibration"] = "text_match_or_token_overlap"
    else:
        warnings.append("PDF page calibration unavailable")

    ids = [block.evidence_id for block in blocks]
    if len(ids) != len(set(ids)):
        raise ValueError("Evidence ID collision detected")
    if not blocks:
        warnings.append("No evidence blocks were generated")

    output_dir.mkdir(parents=True, exist_ok=True)
    _write_json(
        output_dir / "document_inventory.json",
        {
            "paper_id": paper_dir.name,
            "paper_dir": str(paper_dir),
            "file_count": len(inventory),
            "files": [item.to_dict() for item in inventory],
        },
    )
    with (output_dir / "evidence_blocks.jsonl").open("w", encoding="utf-8") as stream:
        for block in blocks:
            stream.write(json.dumps(block.to_dict(), ensure_ascii=False) + "\n")
    _write_json(
        output_dir / "evidence_map.json",
        {
            block.evidence_id: {
                "source_document": block.source_document,
                "source_artifact": block.source_artifact,
                "source_type": block.source_type,
                "source_locator": block.source_locator,
                "parser_page_index": block.parser_page_index,
                "pdf_page_number": block.pdf_page_number,
                "page_number_status": block.page_number_status,
                "section": block.section,
                "paragraph_index": block.paragraph_index,
                 "image_path": block.image_path,
                 "image_polygon": block.image_polygon,
                 "text_char_start": block.text_char_start,
                 "text_char_end": block.text_char_end,
                 "pdf_bbox": block.pdf_bbox,
                 "metadata": block.metadata,
            }
            for block in blocks
        },
    )
    write_review_markdown(output_dir / "paper_review.md", paper_dir, metadata, blocks)
    write_review_html(output_dir / "paper_review.html", paper_dir, metadata, blocks)

    inventory_identity = "\n".join(
        f"{item.sha256}  {item.relative_path}" for item in inventory
    )
    _write_json(
        output_dir / "run_manifest.json",
        {
            "pipeline_version": PIPELINE_VERSION,
            "paper_id": paper_dir.name,
            "paper_dir": str(paper_dir),
            "output_dir": str(output_dir),
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "parser": parser,
            "contract_lock": "contracts/CONTRACT_LOCK.json",
            "source_package_sha256": hashlib.sha256(
                (inventory_identity + "\n").encode("utf-8")
            ).hexdigest(),
            "inventory_count": len(inventory),
            "evidence_count": len(blocks),
            "evidence_type_counts": {
                source_type: sum(1 for block in blocks if block.source_type == source_type)
                for source_type in sorted({block.source_type for block in blocks})
            },
            "metadata": metadata,
            "ocr_status": metadata.get("ocr_status"),
            "warnings": warnings,
            "figure_link_adjudication": {
                "override_source": override_source,
                "applied": applied_figure_links,
            } if override_document else None,
        },
    )
    return IngestResult(
        paper_id=paper_dir.name,
        output_dir=output_dir,
        inventory_count=len(inventory),
        evidence_count=len(blocks),
        warnings=tuple(warnings),
    )
