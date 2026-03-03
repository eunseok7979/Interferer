# Interferer

Match and link endnote references in OCR'd PDF books. Produces a new PDF with
clickable bidirectional hyperlinks between in-text reference numbers and their
corresponding endnotes.

## Install

```bash
pip install PyMuPDF
```

## Usage

```bash
# Auto-detect endnotes section and create linked PDF
python -m interferer book.pdf

# Specify output path
python -m interferer book.pdf -o book_linked.pdf

# Manually specify where endnotes start (page 245, 1-indexed)
python -m interferer book.pdf --notes-start-page 245

# Preview what would be linked without writing a file
python -m interferer book.pdf --dry-run

# Verbose output showing each matched pair
python -m interferer book.pdf -v

# JSON output for scripting
python -m interferer book.pdf --json
```

## How it works

1. **Endnotes section detection** — scans from the back of the PDF looking for
   a "Notes" / "Endnotes" heading followed by sequential numbered entries.
   Supports both sequential and chapter-based numbering.

2. **Endnote entry parsing** — extracts each numbered endnote with its text and
   position. Handles chapter sub-headings (e.g. "Chapter 1", "Notes to pages
   10–25").

3. **Reference detection** — finds endnote reference numbers in the body text
   using multiple strategies:
   - Unicode superscript digits (¹²³)
   - PDF superscript flags set by the OCR engine
   - Small-font spans (font size < 78% of body text)
   - Bracketed numbers `[1]` or `(1)`
   - Text-search fallback for low-detection scenarios

4. **Matching & linking** — matches each reference to its endnote by number,
   then inserts PDF link annotations in both directions (reference → endnote
   and endnote → reference).

## Tests

```bash
pip install pytest
python -m pytest tests/ -v
```
