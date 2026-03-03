"""Integration tests: build a synthetic PDF with endnotes, then verify the pipeline."""

import os
import tempfile

import fitz
import pytest

from interferer.pdf_extract import extract_spans, compute_body_font_size
from interferer.endnotes import detect_endnotes_section, parse_endnote_entries
from interferer.references import find_references, _decode_superscript
from interferer.linker import create_linked_pdf, match_references_to_endnotes
from interferer.models import EndnotesSection


# ── helpers ──────────────────────────────────────────────────────────────


def _create_test_pdf(path: str, use_superscript: bool = False) -> None:
    """Create a minimal PDF that looks like a book with endnotes.

    Structure:
      Page 0: body text with reference "1" (small font) and "[2]" (bracketed)
      Page 1: more body text with reference "3" (superscript unicode)
      Page 2: "Notes" heading + endnote entries 1, 2, 3
    """
    doc = fitz.open()

    # ── Page 0: body text ────────────────────────────────────────────
    page0 = doc.new_page(width=612, height=792)
    # Normal body text
    page0.insert_text(
        fitz.Point(72, 100),
        "This is the first paragraph of the book. Some important claim",
        fontsize=12,
    )
    # Endnote reference 1 — small font to simulate superscript
    page0.insert_text(
        fitz.Point(460, 96),  # slightly raised
        "1",
        fontsize=7,
    )
    page0.insert_text(
        fitz.Point(72, 130),
        "was made by the author. Another statement needs a citation [2] as well.",
        fontsize=12,
    )
    page0.insert_text(
        fitz.Point(72, 170),
        "The rest of this page continues with ordinary prose.",
        fontsize=12,
    )

    # ── Page 1: more body text ───────────────────────────────────────
    page1 = doc.new_page(width=612, height=792)
    page1.insert_text(
        fitz.Point(72, 100),
        "The second chapter explores deeper themes.",
        fontsize=12,
    )
    # Endnote reference 3 — using unicode superscript
    page1.insert_text(
        fitz.Point(72, 130),
        "A crucial finding\u00b3 changed the field forever.",
        fontsize=12,
    )

    # ── Page 2: endnotes section ─────────────────────────────────────
    page2 = doc.new_page(width=612, height=792)
    page2.insert_text(
        fitz.Point(72, 80),
        "Notes",
        fontsize=16,
        fontname="helv",
    )
    page2.insert_text(
        fitz.Point(72, 120),
        "1. Smith, J. (2020). A foundational study. Journal of Examples, 1(1), 1-10.",
        fontsize=10,
    )
    page2.insert_text(
        fitz.Point(72, 150),
        "2. Doe, A. (2021). Further evidence. Proceedings of Testing, 5-12.",
        fontsize=10,
    )
    page2.insert_text(
        fitz.Point(72, 180),
        "3. Lee, B. (2019). The crucial finding revisited. Nature, 100, 42-48.",
        fontsize=10,
    )

    doc.save(path)
    doc.close()


def _create_chapter_based_pdf(path: str) -> None:
    """Create a PDF with chapter-based endnotes (notes restart at 1 per chapter)."""
    doc = fitz.open()

    # Page 0: Chapter 1 body
    page0 = doc.new_page(width=612, height=792)
    page0.insert_text(fitz.Point(72, 80), "Chapter 1: Introduction", fontsize=16)
    page0.insert_text(fitz.Point(72, 120), "An important claim [1] is made here.", fontsize=12)
    page0.insert_text(fitz.Point(72, 150), "Another point [2] follows.", fontsize=12)

    # Page 1: Chapter 2 body
    page1 = doc.new_page(width=612, height=792)
    page1.insert_text(fitz.Point(72, 80), "Chapter 2: Methods", fontsize=16)
    page1.insert_text(fitz.Point(72, 120), "The method relies on [1] prior work.", fontsize=12)

    # Page 2: Endnotes with chapter sub-headings
    page2 = doc.new_page(width=612, height=792)
    page2.insert_text(fitz.Point(72, 80), "Endnotes", fontsize=16)
    page2.insert_text(fitz.Point(72, 120), "Chapter 1", fontsize=13)
    page2.insert_text(fitz.Point(72, 150), "1. Reference for ch1 claim.", fontsize=10)
    page2.insert_text(fitz.Point(72, 175), "2. Reference for ch1 second point.", fontsize=10)
    page2.insert_text(fitz.Point(72, 210), "Chapter 2", fontsize=13)
    page2.insert_text(fitz.Point(72, 240), "1. Reference for ch2 method.", fontsize=10)

    doc.save(path)
    doc.close()


# ── unit tests ───────────────────────────────────────────────────────────


class TestSuperscriptDecoding:
    def test_single_digit(self):
        assert _decode_superscript("\u00b9") == 1
        assert _decode_superscript("\u00b3") == 3

    def test_multi_digit(self):
        assert _decode_superscript("\u00b9\u2070") == 10
        assert _decode_superscript("\u00b2\u2074") == 24


class TestPdfExtraction:
    def test_extract_spans(self, tmp_path):
        pdf_path = str(tmp_path / "test.pdf")
        _create_test_pdf(pdf_path)

        spans = extract_spans(pdf_path)
        assert len(spans) > 0

        # Check that we got text from all three pages
        pages = {s.page_num for s in spans}
        assert pages == {0, 1, 2}

    def test_body_font_size(self, tmp_path):
        pdf_path = str(tmp_path / "test.pdf")
        _create_test_pdf(pdf_path)

        spans = extract_spans(pdf_path)
        body_size = compute_body_font_size(spans)
        assert 11.0 <= body_size <= 13.0  # should detect 12pt as body


class TestEndnotesDetection:
    def test_detect_section(self, tmp_path):
        pdf_path = str(tmp_path / "test.pdf")
        _create_test_pdf(pdf_path)

        section = detect_endnotes_section(pdf_path, total_pages=3)
        assert section is not None
        assert section.start_page == 2

    def test_parse_entries(self, tmp_path):
        pdf_path = str(tmp_path / "test.pdf")
        _create_test_pdf(pdf_path)

        section = EndnotesSection(start_page=2, end_page=2)
        entries = parse_endnote_entries(pdf_path, section)

        assert len(entries) == 3
        assert entries[0].number == 1
        assert entries[1].number == 2
        assert entries[2].number == 3
        assert "Smith" in entries[0].text
        assert "Doe" in entries[1].text
        assert "Lee" in entries[2].text

    def test_chapter_based_entries(self, tmp_path):
        pdf_path = str(tmp_path / "chbased.pdf")
        _create_chapter_based_pdf(pdf_path)

        section = EndnotesSection(start_page=2, end_page=2)
        entries = parse_endnote_entries(pdf_path, section)

        assert len(entries) == 3
        assert section.is_chapter_based


class TestReferenceDetection:
    def test_find_refs(self, tmp_path):
        pdf_path = str(tmp_path / "test.pdf")
        _create_test_pdf(pdf_path)

        section = EndnotesSection(start_page=2, end_page=2)
        known = {1, 2, 3}
        spans = extract_spans(pdf_path)
        body_size = compute_body_font_size(spans)

        refs = find_references(pdf_path, section, known, spans=spans, body_font_size=body_size)
        ref_numbers = {r.number for r in refs}
        # Should find at least the bracketed [2] and unicode superscript 3
        assert 2 in ref_numbers
        assert 3 in ref_numbers

    def test_find_bracketed_refs(self, tmp_path):
        pdf_path = str(tmp_path / "test.pdf")
        _create_test_pdf(pdf_path)

        section = EndnotesSection(start_page=2, end_page=2)
        known = {1, 2, 3}
        spans = extract_spans(pdf_path)
        body_size = compute_body_font_size(spans)

        refs = find_references(pdf_path, section, known, spans=spans, body_font_size=body_size)
        bracketed = [r for r in refs if r.detection_method == "bracketed"]
        assert any(r.number == 2 for r in bracketed)


class TestEndToEnd:
    def test_full_pipeline(self, tmp_path):
        pdf_path = str(tmp_path / "test.pdf")
        out_path = str(tmp_path / "test_linked.pdf")
        _create_test_pdf(pdf_path)

        summary = create_linked_pdf(pdf_path, out_path)

        assert "error" not in summary
        assert summary["endnote_entries"] == 3
        assert summary["matches"] >= 2  # at least [2] and ³ should match
        assert os.path.exists(out_path)

        # Verify the output PDF has link annotations
        doc = fitz.open(out_path)
        total_links = sum(len(page.get_links()) for page in doc)
        doc.close()
        assert total_links >= 2  # at least forward links

    def test_dry_run(self, tmp_path):
        pdf_path = str(tmp_path / "test.pdf")
        out_path = str(tmp_path / "should_not_exist.pdf")
        _create_test_pdf(pdf_path)

        summary = create_linked_pdf(pdf_path, out_path, dry_run=True)

        assert not os.path.exists(out_path)
        assert summary["endnote_entries"] == 3

    def test_manual_start_page(self, tmp_path):
        pdf_path = str(tmp_path / "test.pdf")
        out_path = str(tmp_path / "test_linked.pdf")
        _create_test_pdf(pdf_path)

        # Manually specify notes start at page 3 (1-indexed → 0-indexed = 2)
        summary = create_linked_pdf(pdf_path, out_path, notes_start_page=2)
        assert "error" not in summary
        assert summary["endnote_entries"] == 3
