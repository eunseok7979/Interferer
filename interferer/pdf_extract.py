"""PDF text extraction with positional metadata."""

from collections import Counter

import fitz

from .models import TextSpan


def extract_spans(pdf_path: str) -> list[TextSpan]:
    """Extract all text spans from a PDF with positional metadata.

    Each span carries its text, page number, bounding box, font size,
    font name, and PyMuPDF flags (superscript = bit 0, italic = bit 1,
    bold = bit 4).
    """
    doc = fitz.open(pdf_path)
    spans = []
    for page_num in range(len(doc)):
        page = doc[page_num]
        blocks = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE)["blocks"]
        for block in blocks:
            if "lines" not in block:
                continue
            for line in block["lines"]:
                for span in line["spans"]:
                    text = span["text"].strip()
                    if not text:
                        continue
                    spans.append(TextSpan(
                        text=text,
                        page_num=page_num,
                        bbox=tuple(span["bbox"]),
                        font_size=round(span["size"], 2),
                        font_name=span["font"],
                        flags=span["flags"],
                    ))
    doc.close()
    return spans


def compute_body_font_size(spans: list[TextSpan]) -> float:
    """Determine the most common (body) font size in the document.

    Uses the mode of font sizes, weighted by text length, so that the
    dominant body font wins over headings, captions, and superscripts.
    """
    size_weights: Counter[float] = Counter()
    for span in spans:
        # Round to nearest 0.5 to cluster similar sizes
        rounded = round(span.font_size * 2) / 2
        size_weights[rounded] += len(span.text)
    if not size_weights:
        return 12.0  # sensible default
    return size_weights.most_common(1)[0][0]


def get_page_text(pdf_path: str, page_num: int) -> str:
    """Get the full text content of a single page."""
    doc = fitz.open(pdf_path)
    text = doc[page_num].get_text()
    doc.close()
    return text


def get_page_count(pdf_path: str) -> int:
    """Return the number of pages in the PDF."""
    doc = fitz.open(pdf_path)
    count = len(doc)
    doc.close()
    return count
