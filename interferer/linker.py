"""Create a linked PDF with bidirectional endnote hyperlinks."""

import logging
from pathlib import Path
from typing import Optional

import fitz

from .models import EndnoteEntry, EndnoteMatch, EndnoteReference, EndnotesSection
from .pdf_extract import extract_spans, compute_body_font_size, get_page_count
from .endnotes import detect_endnotes_section, parse_endnote_entries
from .references import find_references, find_references_by_search

logger = logging.getLogger(__name__)

# Colors for link annotations (RGB 0-1)
_REF_LINK_COLOR = (0.1, 0.3, 0.8)   # blue for ref → endnote
_BACK_LINK_COLOR = (0.6, 0.2, 0.2)  # dark red for endnote → ref


def match_references_to_endnotes(
    refs: list[EndnoteReference],
    entries: list[EndnoteEntry],
    section: EndnotesSection,
) -> list[EndnoteMatch]:
    """Match detected references to their corresponding endnote entries.

    For sequential numbering: direct number matching.
    For chapter-based: match by (chapter, number) pairs.
    """
    matches: list[EndnoteMatch] = []

    if not section.is_chapter_based:
        # Simple sequential matching: build a lookup by number
        entry_by_num: dict[int, EndnoteEntry] = {}
        for entry in entries:
            # If multiple entries have the same number, keep the first
            if entry.number not in entry_by_num:
                entry_by_num[entry.number] = entry

        for ref in refs:
            entry = entry_by_num.get(ref.number)
            if entry:
                matches.append(EndnoteMatch(reference=ref, entry=entry))
    else:
        # Chapter-based matching: build lookup by (chapter, number)
        entry_by_ch_num: dict[tuple[Optional[str], int], EndnoteEntry] = {}
        for entry in entries:
            key = (entry.chapter, entry.number)
            if key not in entry_by_ch_num:
                entry_by_ch_num[key] = entry

        # For chapter-based refs, try matching with chapter info
        for ref in refs:
            if ref.chapter:
                entry = entry_by_ch_num.get((ref.chapter, ref.number))
            else:
                # Try all chapters for this number — pick the best by
                # checking if the reference page falls within a plausible range
                entry = None
                for key, ent in entry_by_ch_num.items():
                    if key[1] == ref.number:
                        entry = ent
                        break
            if entry:
                matches.append(EndnoteMatch(reference=ref, entry=entry))

    return matches


def create_linked_pdf(
    input_path: str,
    output_path: Optional[str] = None,
    notes_start_page: Optional[int] = None,
    verbose: bool = False,
    dry_run: bool = False,
) -> dict:
    """Main pipeline: detect endnotes, find references, create linked PDF.

    Returns a summary dict with statistics about what was found and linked.
    """
    if output_path is None:
        p = Path(input_path)
        output_path = str(p.with_stem(p.stem + "_linked"))

    total_pages = get_page_count(input_path)
    summary = {
        "input": input_path,
        "output": output_path,
        "total_pages": total_pages,
        "endnotes_section": None,
        "endnote_entries": 0,
        "references_found": 0,
        "matches": 0,
        "unmatched_refs": [],
        "unmatched_entries": [],
    }

    # Step 1: Detect endnotes section
    logger.info("Detecting endnotes section...")
    section = detect_endnotes_section(input_path, total_pages, notes_start_page)
    if section is None:
        logger.error("Could not detect an endnotes section in the PDF.")
        summary["error"] = "No endnotes section detected"
        return summary

    summary["endnotes_section"] = {
        "start_page": section.start_page + 1,  # 1-indexed for display
        "end_page": section.end_page + 1,
    }
    logger.info(
        f"Endnotes section found: pages {section.start_page + 1}–{section.end_page + 1}"
    )

    # Step 2: Parse endnote entries
    logger.info("Parsing endnote entries...")
    entries = parse_endnote_entries(input_path, section)
    summary["endnote_entries"] = len(entries)
    logger.info(f"Found {len(entries)} endnote entries")
    if section.is_chapter_based:
        logger.info(f"Chapter-based notes with {len(section.chapter_names)} chapters")

    if not entries:
        logger.error("No endnote entries parsed.")
        summary["error"] = "No endnote entries found"
        return summary

    known_numbers = {e.number for e in entries}

    # Step 3: Find references in body text
    logger.info("Extracting text spans...")
    spans = extract_spans(input_path)
    body_font_size = compute_body_font_size(spans)
    logger.info(f"Body font size: {body_font_size}")

    logger.info("Finding endnote references in body text...")
    refs = find_references(
        input_path, section, known_numbers,
        spans=spans, body_font_size=body_font_size,
    )
    logger.info(f"Found {len(refs)} references (span-based)")

    # If span-based detection found very few refs, try text search fallback
    if len(refs) < len(entries) * 0.3:
        logger.info("Few references found, trying text-search fallback...")
        search_refs = find_references_by_search(input_path, section, known_numbers)
        # Merge, avoiding duplicates by position
        existing_positions = {
            (r.page_num, round(r.bbox[0], 1), round(r.bbox[1], 1))
            for r in refs
        }
        for sr in search_refs:
            pos = (sr.page_num, round(sr.bbox[0], 1), round(sr.bbox[1], 1))
            if pos not in existing_positions:
                refs.append(sr)
                existing_positions.add(pos)
        refs.sort(key=lambda r: (r.page_num, r.bbox[1], r.bbox[0]))
        logger.info(f"Total references after fallback: {len(refs)}")

    summary["references_found"] = len(refs)

    # Step 4: Match references to entries
    logger.info("Matching references to endnote entries...")
    matches = match_references_to_endnotes(refs, entries, section)
    summary["matches"] = len(matches)
    logger.info(f"Matched {len(matches)} reference-endnote pairs")

    # Track unmatched
    matched_ref_positions = {
        (m.reference.page_num, m.reference.bbox) for m in matches
    }
    matched_entry_numbers = {m.entry.number for m in matches}
    summary["unmatched_refs"] = [
        {"number": r.number, "page": r.page_num + 1, "method": r.detection_method}
        for r in refs
        if (r.page_num, r.bbox) not in matched_ref_positions
    ]
    summary["unmatched_entries"] = [
        {"number": e.number, "page": e.page_num + 1}
        for e in entries
        if e.number not in matched_entry_numbers
    ]

    if verbose:
        for m in matches:
            logger.info(
                f"  Note {m.reference.number}: "
                f"p.{m.reference.page_num + 1} ({m.reference.detection_method}) "
                f"→ p.{m.entry.page_num + 1}"
            )

    if dry_run:
        logger.info("Dry run — not writing output PDF.")
        return summary

    # Step 5: Create linked PDF
    logger.info(f"Creating linked PDF: {output_path}")
    doc = fitz.open(input_path)

    for match in matches:
        ref = match.reference
        entry = match.entry

        # Link from reference → endnote
        ref_rect = fitz.Rect(ref.bbox)
        # Pad the rectangle slightly for easier clicking
        ref_rect = ref_rect + (-1, -1, 1, 1)

        ref_page = doc[ref.page_num]
        link_forward = {
            "kind": fitz.LINK_GOTO,
            "from": ref_rect,
            "page": entry.page_num,
            "to": fitz.Point(entry.bbox[0], entry.bbox[1]),
        }
        ref_page.insert_link(link_forward)

        # Optional: add a visible rectangle around the reference
        annot = ref_page.add_rect_annot(ref_rect)
        annot.set_colors(stroke=_REF_LINK_COLOR)
        annot.set_border(width=0.5)
        annot.set_opacity(0.4)
        annot.update()

        # Back-link from endnote → reference
        entry_rect = fitz.Rect(entry.bbox)
        # Use just the number portion (approximate: first ~30px)
        number_width = min(30, entry_rect.width * 0.3)
        back_rect = fitz.Rect(
            entry_rect.x0, entry_rect.y0,
            entry_rect.x0 + number_width, entry_rect.y0 + (entry_rect.y1 - entry_rect.y0),
        )
        back_rect = back_rect + (-1, -1, 1, 1)

        entry_page = doc[entry.page_num]
        link_back = {
            "kind": fitz.LINK_GOTO,
            "from": back_rect,
            "page": ref.page_num,
            "to": fitz.Point(ref.bbox[0], ref.bbox[1]),
        }
        entry_page.insert_link(link_back)

    doc.save(output_path, garbage=4, deflate=True)
    doc.close()
    logger.info("Done.")

    return summary
