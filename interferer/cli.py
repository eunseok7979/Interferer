"""Command-line interface for Interferer."""

import argparse
import json
import logging
import sys
from pathlib import Path

from . import __version__
from .linker import create_linked_pdf


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="interferer",
        description=(
            "Match endnote references in OCR'd PDF books to their endnotes "
            "and produce a new PDF with clickable bidirectional links."
        ),
    )
    parser.add_argument(
        "input",
        help="Path to the input PDF file",
    )
    parser.add_argument(
        "-o", "--output",
        help=(
            "Path for the output linked PDF. "
            "Defaults to <input>_linked.pdf in the same directory."
        ),
    )
    parser.add_argument(
        "--notes-start-page",
        type=int,
        default=None,
        metavar="N",
        help=(
            "Manually specify the page number (1-indexed) where the endnotes "
            "section starts. By default the tool auto-detects it."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Analyze and report without creating the output PDF.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Print the summary as JSON instead of human-readable text.",
    )
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Show detailed information about each detected match.",
    )
    parser.add_argument(
        "-q", "--quiet",
        action="store_true",
        help="Suppress all output except errors.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    args = parser.parse_args(argv)

    # Set up logging
    if args.quiet:
        level = logging.ERROR
    elif args.verbose:
        level = logging.DEBUG
    else:
        level = logging.INFO
    logging.basicConfig(
        level=level,
        format="%(message)s",
        stream=sys.stderr,
    )

    input_path = Path(args.input)
    if not input_path.exists():
        logging.error(f"File not found: {input_path}")
        return 1
    if not input_path.suffix.lower() == ".pdf":
        logging.error(f"Expected a PDF file, got: {input_path.suffix}")
        return 1

    # Convert 1-indexed user page to 0-indexed internal page
    notes_start = None
    if args.notes_start_page is not None:
        notes_start = args.notes_start_page - 1
        if notes_start < 0:
            logging.error("--notes-start-page must be >= 1")
            return 1

    summary = create_linked_pdf(
        input_path=str(input_path),
        output_path=args.output,
        notes_start_page=notes_start,
        verbose=args.verbose,
        dry_run=args.dry_run,
    )

    if args.json_output:
        print(json.dumps(summary, indent=2))
    elif not args.quiet:
        _print_summary(summary)

    return 0 if "error" not in summary else 1


def _print_summary(summary: dict) -> None:
    """Print a human-readable summary to stdout."""
    print()
    print(f"  Input:  {summary['input']}")
    if not summary.get("error"):
        print(f"  Output: {summary['output']}")
    print(f"  Pages:  {summary['total_pages']}")

    sec = summary.get("endnotes_section")
    if sec:
        print(f"  Endnotes section: pages {sec['start_page']}–{sec['end_page']}")
    else:
        print("  Endnotes section: NOT FOUND")

    print(f"  Endnote entries parsed:  {summary['endnote_entries']}")
    print(f"  References detected:     {summary['references_found']}")
    print(f"  Matched links created:   {summary['matches']}")

    unmatched_refs = summary.get("unmatched_refs", [])
    unmatched_entries = summary.get("unmatched_entries", [])
    if unmatched_refs:
        print(f"  Unmatched references:    {len(unmatched_refs)}")
    if unmatched_entries:
        print(f"  Unmatched endnotes:      {len(unmatched_entries)}")

    if summary.get("error"):
        print(f"\n  ERROR: {summary['error']}")
    print()
