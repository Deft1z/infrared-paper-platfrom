"""Dependency-free data models for the ingest boundary."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class InventoryItem:
    relative_path: str
    role: str
    media_type: str | None
    size_bytes: int
    sha256: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class EvidenceBlock:
    evidence_id: str
    paper_id: str
    source_document: str | None
    source_artifact: str
    source_type: str
    source_locator: str
    parser_page_index: int | None
    pdf_page_number: int | None
    page_number_status: str
    section: str | None
    paragraph_index: int | None
    text: str
    normalized_text: str
    image_path: str | None = None
    image_polygon: list[float] | None = None
    table_rows: list[list[str]] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    # These are derived locator hints.  They are deliberately optional because
    # article.json and Markdown do not always expose source offsets.
    text_char_start: int | None = None
    text_char_end: int | None = None
    pdf_bbox: list[float] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
