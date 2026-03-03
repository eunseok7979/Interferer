"""Detect the endnotes section and parse individual endnote entries."""

import re
from typing import Optional

import fitz

from .models import EndnoteEntry, EndnotesSection, TextSpan
from .pdf_extract import get_page_text

# Patterns that indicate the start of an endnotes section
_NOTES_HEADING_PATTERNS = [
    re.compile(r"^\s*(end\s*notes)\s*$", re.IGNORECASE),
    re.compile(r"^\s*(notes)\s*$", re.IGNORECASE),
    re.compile(r"^\s*(notes\s+to\s+pages?)\s*", re.IGNORECASE),
    re.compile(r"^\s*(notes\s+to\s+chapter)", re.IGNORECASE),
]

# Pattern for a numbered endnote entry: starts with a number followed by
# a period, closing paren, or whitespace.
_ENTRY_START = re.compile(r"^(\d{1,4})\s*[.):\s]")

# Chapter sub-heading patterns within the endnotes section
_CHAPTER_HEADING = re.compile(
    r"^\s*(?:chapter|ch\.?|part)\s+(\d+|[IVXLC]+)\b[.:)]*\s*(.*)",
    re.IGNORECASE,
)
_CHAPTER_TITLE_HEADING = re.compile(
    r"^\s*(?:chapter|ch\.?|part)\s+\d+\s*[.:)\s]+\s*(.+)",
    re.IGNORECASE,
)
# "Notes to pages 10-25" style sub-headings
_NOTES_TO_PAGES = re.compile(
    r"^\s*(?:notes\s+to\s+pages?)\s+(\d+)\s*[-–—]\s*(\d+)",
    re.IGNORECASE,
)


def _is_notes_heading(text: str) -> bool:
    """Check if a line of text is a notes section heading."""
    stripped = text.strip()
    if not stripped:
        return False
    for pat in _NOTES_HEADING_PATTERNS:
        if pat.search(stripped):
            return True
    return False


def _looks_like_endnote_page(page_text: str, threshold: int = 3) -> bool:
    """Heuristic: does this page contain multiple sequential endnote entries?

    We look for at least `threshold` lines starting with a number.
    """
    lines = page_text.split("\n")
    count = 0
    last_num = 0
    for line in lines:
        m = _ENTRY_START.match(line.strip())
        if m:
            num = int(m.group(1))
            # Accept if sequential or if it's the first one
            if num == last_num + 1 or last_num == 0:
                count += 1
                last_num = num
            elif num == 1:
                # Restart for chapter-based notes
                count += 1
                last_num = num
    return count >= threshold


def detect_endnotes_section(
    pdf_path: str,
    total_pages: int,
    manual_start_page: Optional[int] = None,
) -> Optional[EndnotesSection]:
    """Find where the endnotes section starts and ends.

    Strategy:
      1. If manual_start_page is given, use it.
      2. Otherwise scan pages from the back looking for a "Notes" heading,
         then verify the subsequent pages contain numbered entries.
      3. As fallback, scan from the back looking for pages dense with
         numbered entries.
    """
    if manual_start_page is not None:
        return EndnotesSection(
            start_page=manual_start_page,
            end_page=total_pages - 1,
        )

    # Strategy: scan from roughly the last 40% of the book backwards
    search_start = max(0, int(total_pages * 0.5))

    # Pass 1: look for a notes heading
    for page_num in range(search_start, total_pages):
        page_text = get_page_text(pdf_path, page_num)
        lines = page_text.split("\n")
        for line in lines[:15]:  # headings are usually near the top
            if _is_notes_heading(line):
                # Verify the next page(s) have endnote entries
                verify_page = page_num
                # The heading page itself may or may not have entries
                if _looks_like_endnote_page(page_text, threshold=2):
                    return EndnotesSection(
                        start_page=page_num,
                        end_page=total_pages - 1,
                    )
                # Check the next page
                if page_num + 1 < total_pages:
                    next_text = get_page_text(pdf_path, page_num + 1)
                    if _looks_like_endnote_page(next_text, threshold=2):
                        return EndnotesSection(
                            start_page=page_num,
                            end_page=total_pages - 1,
                        )

    # Pass 2: fallback — look for dense endnote-like pages from the back
    for page_num in range(total_pages - 1, search_start - 1, -1):
        page_text = get_page_text(pdf_path, page_num)
        if not _looks_like_endnote_page(page_text, threshold=3):
            # We found the last page that doesn't look like endnotes.
            # The endnotes section starts on the next page.
            if page_num + 1 < total_pages:
                return EndnotesSection(
                    start_page=page_num + 1,
                    end_page=total_pages - 1,
                )
            break

    return None


def parse_endnote_entries(
    pdf_path: str,
    section: EndnotesSection,
) -> list[EndnoteEntry]:
    """Parse individual endnote entries from the endnotes section.

    Handles both sequential and chapter-based numbering.
    Returns entries with their number, text, page, and bounding box.
    """
    doc = fitz.open(pdf_path)
    entries: list[EndnoteEntry] = []
    current_chapter: Optional[str] = None
    is_chapter_based = False

    # Collect all lines with page and position info across the section
    all_lines: list[tuple[str, int, Optional[fitz.Rect]]] = []

    for page_num in range(section.start_page, section.end_page + 1):
        page = doc[page_num]
        blocks = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE)["blocks"]
        for block in blocks:
            if "lines" not in block:
                continue
            for line in block["lines"]:
                line_text = ""
                line_bbox = None
                for span in line["spans"]:
                    line_text += span["text"]
                    span_rect = fitz.Rect(span["bbox"])
                    if line_bbox is None:
                        line_bbox = span_rect
                    else:
                        line_bbox |= span_rect  # union
                all_lines.append((line_text.strip(), page_num, line_bbox))

    doc.close()

    # Now parse the collected lines into endnote entries
    current_entry_num: Optional[int] = None
    current_entry_text: str = ""
    current_entry_page: int = section.start_page
    current_entry_bbox: Optional[fitz.Rect] = None
    seen_numbers: set[int] = set()

    def _flush_entry():
        nonlocal current_entry_num, current_entry_text, current_entry_bbox
        if current_entry_num is not None and current_entry_text.strip():
            entries.append(EndnoteEntry(
                number=current_entry_num,
                text=current_entry_text.strip(),
                page_num=current_entry_page,
                bbox=tuple(current_entry_bbox) if current_entry_bbox else (0, 0, 0, 0),
                chapter=current_chapter,
            ))
        current_entry_num = None
        current_entry_text = ""
        current_entry_bbox = None

    for line_text, page_num, line_bbox in all_lines:
        if not line_text:
            continue

        # Check for chapter sub-headings
        ch_match = _CHAPTER_HEADING.match(line_text)
        if ch_match:
            _flush_entry()
            current_chapter = line_text.strip()
            is_chapter_based = True
            seen_numbers.clear()
            continue

        # Check for "Notes to pages X-Y" sub-headings
        ntp_match = _NOTES_TO_PAGES.match(line_text)
        if ntp_match:
            _flush_entry()
            current_chapter = line_text.strip()
            is_chapter_based = True
            seen_numbers.clear()
            continue

        # Skip the main "Notes" / "Endnotes" heading line
        if _is_notes_heading(line_text):
            continue

        # Check if this line starts a new endnote entry
        entry_match = _ENTRY_START.match(line_text)
        if entry_match:
            num = int(entry_match.group(1))
            # Heuristic: a new entry starts when the number is sequential
            # or when it's 1 (restart for a new chapter) or when we haven't
            # seen this number in the current chapter
            is_new_entry = (
                num not in seen_numbers
                or num == 1
                or (current_entry_num is not None and num == current_entry_num + 1)
            )
            if is_new_entry and num < 10000:  # sanity: not a year or page number
                _flush_entry()
                current_entry_num = num
                # Strip the leading number and separator
                rest = line_text[entry_match.end():]
                current_entry_text = rest
                current_entry_page = page_num
                current_entry_bbox = fitz.Rect(line_bbox) if line_bbox else None
                seen_numbers.add(num)
                continue

        # Continuation line of the current entry
        if current_entry_num is not None:
            current_entry_text += " " + line_text
            if line_bbox and current_entry_bbox:
                current_entry_bbox |= fitz.Rect(line_bbox)

    _flush_entry()  # flush the last entry

    section.entries = entries
    section.is_chapter_based = is_chapter_based
    if is_chapter_based:
        section.chapter_names = list(dict.fromkeys(
            e.chapter for e in entries if e.chapter
        ))

    return entries
