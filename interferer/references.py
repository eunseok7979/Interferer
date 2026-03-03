"""Find endnote reference numbers in the body text of a PDF."""

import re
from typing import Optional

import fitz

from .models import EndnoteReference, EndnotesSection, TextSpan
from .pdf_extract import extract_spans, compute_body_font_size

# Unicode superscript digits → normal digit value
_SUPERSCRIPT_MAP = {
    "\u2070": "0", "\u00b9": "1", "\u00b2": "2", "\u00b3": "3",
    "\u2074": "4", "\u2075": "5", "\u2076": "6", "\u2077": "7",
    "\u2078": "8", "\u2079": "9",
}
_SUPERSCRIPT_CHARS = set(_SUPERSCRIPT_MAP.keys())
_SUPERSCRIPT_PATTERN = re.compile(
    "[" + "".join(re.escape(c) for c in _SUPERSCRIPT_MAP) + "]+"
)

# Bracketed number patterns: [1], [12], (1), (12)
_BRACKETED_PATTERN = re.compile(r"\[(\d{1,4})\]|\((\d{1,4})\)")


def _decode_superscript(s: str) -> int:
    """Convert a string of unicode superscript digits to an integer."""
    digits = "".join(_SUPERSCRIPT_MAP.get(c, "") for c in s)
    return int(digits) if digits else -1


def find_references(
    pdf_path: str,
    endnotes_section: EndnotesSection,
    known_endnote_numbers: set[int],
    spans: Optional[list[TextSpan]] = None,
    body_font_size: Optional[float] = None,
) -> list[EndnoteReference]:
    """Find endnote references in the body text (pages before the endnotes section).

    Detection strategies (in order of confidence):
      1. Unicode superscript digits (¹²³ etc.)
      2. Spans flagged as superscript by the PDF/OCR engine
      3. Spans with font size significantly smaller than body text
      4. Bracketed numbers like [1] or (1)

    Each candidate is checked against `known_endnote_numbers` to filter
    false positives.
    """
    if spans is None:
        spans = extract_spans(pdf_path)
    if body_font_size is None:
        body_font_size = compute_body_font_size(spans)

    # Only look at body pages (before the endnotes section)
    body_spans = [s for s in spans if s.page_num < endnotes_section.start_page]

    refs: list[EndnoteReference] = []
    seen_positions: set[tuple[int, float, float]] = set()  # (page, x0, y0) dedup

    def _add_ref(number: int, page_num: int, bbox: tuple, confidence: float, method: str):
        pos_key = (page_num, round(bbox[0], 1), round(bbox[1], 1))
        if pos_key in seen_positions:
            return
        if number not in known_endnote_numbers:
            return
        seen_positions.add(pos_key)
        refs.append(EndnoteReference(
            number=number,
            page_num=page_num,
            bbox=bbox,
            confidence=confidence,
            detection_method=method,
        ))

    for span in body_spans:
        text = span.text

        # --- Strategy 1: Unicode superscript digits ---
        for m in _SUPERSCRIPT_PATTERN.finditer(text):
            num = _decode_superscript(m.group())
            if num > 0:
                # Estimate bbox for the matched portion within the span
                bbox = _sub_bbox(span, m.start(), m.end())
                _add_ref(num, span.page_num, bbox, confidence=0.95, method="unicode_superscript")

        # --- Strategy 2: Superscript flag from PDF/OCR ---
        if span.is_superscript and text.isdigit():
            num = int(text)
            if 0 < num < 10000:
                _add_ref(num, span.page_num, span.bbox, confidence=0.90, method="flag_superscript")

        # --- Strategy 3: Small font size (likely superscript in OCR) ---
        if (
            text.isdigit()
            and span.font_size < body_font_size * 0.78
            and not span.is_superscript  # avoid double-counting
        ):
            num = int(text)
            if 0 < num < 10000:
                _add_ref(num, span.page_num, span.bbox, confidence=0.80, method="small_font")

        # --- Strategy 4: Bracketed numbers [1] or (1) ---
        for m in _BRACKETED_PATTERN.finditer(text):
            num_str = m.group(1) or m.group(2)
            num = int(num_str)
            if 0 < num < 10000:
                bbox = _sub_bbox(span, m.start(), m.end())
                _add_ref(num, span.page_num, bbox, confidence=0.85, method="bracketed")

    # Sort by page, then by vertical position, then horizontal
    refs.sort(key=lambda r: (r.page_num, r.bbox[1], r.bbox[0]))
    return refs


def find_references_by_search(
    pdf_path: str,
    endnotes_section: EndnotesSection,
    known_endnote_numbers: set[int],
) -> list[EndnoteReference]:
    """Fallback: use fitz page.search_for() to locate endnote numbers.

    This is slower but can find references that span-based detection misses,
    particularly when OCR merges the endnote number into surrounding text
    within a single span.
    """
    doc = fitz.open(pdf_path)
    refs: list[EndnoteReference] = []
    seen_positions: set[tuple[int, float, float]] = set()

    for page_num in range(endnotes_section.start_page):
        page = doc[page_num]
        page_text = page.get_text()

        for num in sorted(known_endnote_numbers):
            # Search for bracketed variants
            for pattern in [f"[{num}]", f"({num})"]:
                rects = page.search_for(pattern)
                for rect in rects:
                    pos_key = (page_num, round(rect.x0, 1), round(rect.y0, 1))
                    if pos_key not in seen_positions:
                        seen_positions.add(pos_key)
                        refs.append(EndnoteReference(
                            number=num,
                            page_num=page_num,
                            bbox=tuple(rect),
                            confidence=0.70,
                            detection_method="text_search",
                        ))

    doc.close()
    refs.sort(key=lambda r: (r.page_num, r.bbox[1], r.bbox[0]))
    return refs


def _sub_bbox(
    span: TextSpan,
    char_start: int,
    char_end: int,
) -> tuple[float, float, float, float]:
    """Estimate the bounding box of a substring within a span.

    Uses linear interpolation based on character position, which is
    approximate but sufficient for creating link rectangles.
    """
    text_len = len(span.text)
    if text_len == 0:
        return span.bbox

    x0, y0, x1, y1 = span.bbox
    span_width = x1 - x0
    char_width = span_width / text_len

    sub_x0 = x0 + char_start * char_width
    sub_x1 = x0 + char_end * char_width
    return (sub_x0, y0, sub_x1, y1)
