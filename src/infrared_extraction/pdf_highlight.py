"""Build local physical-page evidence links without modifying the article PDF."""

from __future__ import annotations

import json
import os
import tempfile
import unicodedata
from bisect import bisect_left, bisect_right
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote

import pymupdf

from infrared_extraction.ingest.pipeline import sha256_file


def _primary_pdf(run_dir):
    inventory_path = run_dir / "document_inventory.json"
    if not inventory_path.is_file():
        return None
    inventory = json.loads(inventory_path.read_text(encoding="utf-8-sig"))
    root_name = inventory.get("paper_dir")
    if not root_name:
        return None
    root = Path(root_name).resolve()
    candidates = [row for row in inventory.get("files", []) if row.get("role") == "primary_pdf"]
    if len(candidates) != 1:
        return None
    item = candidates[0]
    pdf = (root / item["relative_path"]).resolve()
    if not pdf.is_relative_to(root) or not pdf.is_file():
        return None
    if item.get("sha256") and sha256_file(pdf) != item["sha256"]:
        return None
    return pdf


def _normalize(value):
    normalized = unicodedata.normalize("NFKC", value).casefold().replace("\u00ad", "")
    return "".join(normalized.split())


class _PageWords:
    def __init__(self, page):
        self.words = []
        self.ends = []
        self.value_ends = set()
        parts = []
        length = 0
        for word in page.get_text("words"):
            token = _normalize(word[4])
            if token:
                parts.append(token)
                length += len(token)
                self.words.append(word)
                self.ends.append(length)
                # PDF words may attach the sentence punctuation to the last
                # unit or number. Keep partial numbers and units ineligible.
                self.value_ends.add(length)
                tail = len(token) - len(token.rstrip(".,;:!?。；：！？"))
                if tail:
                    self.value_ends.add(length - tail)
        self.text = "".join(parts)
        self.word_boundaries = {0, *self.ends}

    def rectangles(self, offset, length):
        first = bisect_right(self.ends, offset)
        last = bisect_left(self.ends, offset + length)
        lines = {}
        for word in self.words[first:last + 1]:
            key = (word[5], word[6])
            rect = pymupdf.Rect(word[:4])
            if key in lines:
                lines[key].include_rect(rect)
            else:
                lines[key] = rect
        return list(lines.values())

    def value_rectangles(self, value, block_rects):
        needle = _normalize(value)
        if len(needle) < 2:
            return []
        found = []
        start = self.text.find(needle)
        while start >= 0:
            end = start + len(needle)
            if start in self.word_boundaries and end in self.value_ends:
                rects = self.rectangles(start, len(needle))
                if all(any(box.contains(rect) for box in block_rects) for rect in rects):
                    if found:
                        return []
                    found = rects
            start = self.text.find(needle, start + 1)
        return found


def _find_once(needle, indexes):
    if len(needle) < 18:
        return None
    match = None
    for page_number, index in indexes:
        offset = index.text.find(needle)
        if offset == -1:
            continue
        if match or index.text.find(needle, offset + 1) != -1:
            return None
        match = (page_number, index.rectangles(offset, len(needle)))
    return match


def _locate(block, indexes, pdf_name):
    # Only a native page anchor disambiguates identical text on different pages.
    native_page = block.get("pdf_page_number")
    native = (block.get("page_number_status") == "calibrated_pdf_page"
              and block.get("source_artifact") == pdf_name
              and isinstance(native_page, int) and 1 <= native_page <= len(indexes))
    scope = [indexes[native_page - 1]] if native else indexes
    text = block.get("text") or ""
    whole = _find_once(_normalize(text), scope)
    if whole:
        return (*whole, "text")
    # Select a literal multi-word excerpt when equations or column order break
    # a full match. Excerpts landing on different pages are ambiguous.
    words = text.split()
    for count in (12, 8):
        if len(words) <= count:
            continue
        excerpts = {}
        for start in [*range(0, len(words) - count + 1, 3), len(words) - count]:
            excerpt = _normalize(" ".join(words[start:start + count]))
            if len(excerpt) < 32:
                continue
            match = _find_once(excerpt, scope)
            if match:
                excerpts.setdefault(match[0], match[1])
        if len(excerpts) == 1:
            page, rects = next(iter(excerpts.items()))
            return page, rects, "fragment"
        if len(excerpts) > 1:
            break
    if native:
        return native_page, [], "page"
    return None


class _FigureMatcher:
    """Register original figure crops against rendered pages when OpenCV is installed."""

    def __init__(self, document):
        self.document = document
        self.pages = []
        self.cache = {}

    def locate(self, path):
        if path not in self.cache:
            self.cache[path] = self._match(path)
        return self.cache[path]

    def _match(self, path):
        try:
            import cv2
            import numpy as np
        except ImportError:
            return None
        if not path.is_file():
            return None
        image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_GRAYSCALE)
        if image is None or min(image.shape) < 24:
            return None
        sift = cv2.SIFT_create(nfeatures=3500)
        keys, descriptors = sift.detectAndCompute(image, None)
        if descriptors is None or len(keys) < 10:
            return None
        if not self.pages:
            for page in self.document:
                pix = page.get_pixmap(matrix=pymupdf.Matrix(1.6, 1.6), colorspace=pymupdf.csGRAY, annots=False)
                gray = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)
                points, features = sift.detectAndCompute(gray, None)
                matcher = cv2.FlannBasedMatcher(dict(algorithm=1, trees=4), dict(checks=40))
                if features is not None and len(features) >= 2:
                    matcher.add([features])
                    matcher.train()
                self.pages.append((page.number, points, matcher))
        matches = []
        h, w = image.shape
        for page_index, page_keys, matcher in self.pages:
            if len(page_keys) < 2:
                continue
            pairs = matcher.knnMatch(descriptors, k=2)
            good = [a for a, b in pairs if a.distance < 0.68 * b.distance]
            if len(good) < 10:
                continue
            src = np.float32([keys[m.queryIdx].pt for m in good])
            dst = np.float32([page_keys[m.trainIdx].pt for m in good])
            transform, mask = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=2.5)
            if transform is None or mask is None:
                continue
            keep = mask.ravel().astype(bool)
            score = int(keep.sum())
            if score < max(10, 0.65 * len(good)):
                continue
            spread = np.ptp(src[keep], axis=0)
            if spread[0] < 0.35 * w or spread[1] < 0.35 * h:
                continue
            corners = np.float32([[[0, 0], [w, 0], [w, h], [0, h]]])
            points = cv2.transform(corners, transform)[0] / 1.6
            x0, y0 = points.min(axis=0)
            x1, y1 = points.max(axis=0)
            displayed = pymupdf.Rect(float(x0), float(y0), float(x1), float(y1))
            page = self.document[page_index]
            clipped = displayed & page.rect
            if clipped.is_empty or clipped.get_area() < 0.97 * displayed.get_area():
                continue
            matches.append((score, page_index + 1, clipped * page.derotation_matrix))
        matches.sort(key=lambda item: -item[0])
        if not matches or (len(matches) > 1 and matches[0][0] < 1.5 * matches[1][0]):
            return None
        return matches[0][1], [matches[0][2]], "image"


def prepare_pdf_evidence(run_dir: Path, output_html: Path, blocks: list[dict],
                         evidence_values: dict[str, list[str]] | None = None) -> dict:
    """Return one-based PDF page anchors keyed by evidence ID and plain-page previews."""
    run_dir, output_html = Path(run_dir), Path(output_html)
    result = {"pdf_url": None, "anchors": {}}
    source = _primary_pdf(run_dir)
    if not source or not blocks:
        return result
    target = output_html.with_name(output_html.stem + "-原文高亮.pdf")
    if target.resolve() == source:
        raise ValueError("The highlighted copy must have its own path")
    assets = output_html.with_name(output_html.stem + "-原文页")
    with pymupdf.open(source) as doc:
        if doc.needs_pass:
            return result
        indexes = [(page.number + 1, _PageWords(page)) for page in doc]
        figures = _FigureMatcher(doc)
        inventory = json.loads((run_dir / "document_inventory.json").read_text(encoding="utf-8-sig"))
        root = Path(inventory["paper_dir"]).resolve()
        by_page = defaultdict(list)
        for block in blocks:
            evidence_id = block.get("evidence_id")
            if not evidence_id or block.get("source_document") not in (None, "", source.name):
                continue
            located = None
            if block.get("image_path"):
                image_path = (root / block["image_path"]).resolve()
                if image_path.is_relative_to(root):
                    located = figures.locate(image_path)
            if not located:
                located = _locate(block, indexes, source.name)
            if located:
                page, rects, precision = located
                by_page[page].append((evidence_id, rects, precision))
        if not by_page:
            return result
        assets.mkdir(parents=True, exist_ok=True)
        url = quote(target.name)
        for number, records in sorted(by_page.items()):
            page = doc[number - 1]
            preview = assets / f"page-{number}.jpg"
            page.get_pixmap(matrix=pymupdf.Matrix(1.6, 1.6), annots=False).save(preview)
            preview_url = f"{quote(assets.name)}/{preview.name}"
            for evidence_id, rects, precision in records:
                displayed = [rect * page.rotation_matrix for rect in rects]
                anchor = {
                    "page": number, "precision": precision, "preview_url": preview_url,
                    "width": page.rect.width, "height": page.rect.height,
                    "rects": [list(rect) for rect in displayed], "url": f"{url}#page={number}",
                }
                if precision in {"text", "fragment"}:
                    values = (evidence_values or {}).get(evidence_id, [])
                    for value in dict.fromkeys(values):
                        exact = indexes[number - 1][1].value_rectangles(str(value), rects)
                        if exact:
                            anchor.setdefault("value_rects", {})[str(value)] = [
                                list(box * page.rotation_matrix) for box in exact
                            ]
                if rects:
                    if precision == "image":
                        annotation = page.add_rect_annot(rects[0])
                        annotation.set_colors(stroke=(0.92, 0.54, 0.06))
                        annotation.set_border(width=2)
                    else:
                        annotation = page.add_highlight_annot(quads=[rect.quad for rect in rects])
                    annotation.set_info(title="Evidence", content=evidence_id)
                    annotation.update()
                    anchor["url"] += f"&zoom=125,{max(0, int(displayed[0].x0) - 18)},{max(0, int(displayed[0].y0) - 36)}"
                result["anchors"][evidence_id] = anchor
        # Install a complete PDF even if the same HTML is exported again.
        fd, temporary = tempfile.mkstemp(suffix=".pdf", dir=target.parent)
        os.close(fd)
        try:
            doc.save(temporary, garbage=3, deflate=True)
            os.replace(temporary, target)
        finally:
            Path(temporary).unlink(missing_ok=True)
        result["pdf_url"] = url
    return result
