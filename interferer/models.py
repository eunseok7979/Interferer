"""Data models shared across modules."""

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class TextSpan:
    """A span of text extracted from a PDF with positional metadata."""

    text: str
    page_num: int
    bbox: tuple[float, float, float, float]  # (x0, y0, x1, y1)
    font_size: float
    font_name: str
    flags: int

    @property
    def is_superscript(self) -> bool:
        return bool(self.flags & 1)

    @property
    def is_bold(self) -> bool:
        return bool(self.flags & (1 << 4))

    @property
    def y_center(self) -> float:
        return (self.bbox[1] + self.bbox[3]) / 2


@dataclass
class EndnoteEntry:
    """A parsed endnote in the endnotes section."""

    number: int
    text: str
    page_num: int
    bbox: tuple[float, float, float, float]
    chapter: Optional[str] = None


@dataclass
class EndnoteReference:
    """A reference to an endnote found in the body text."""

    number: int
    page_num: int
    bbox: tuple[float, float, float, float]
    confidence: float = 1.0
    chapter: Optional[str] = None
    detection_method: str = ""


@dataclass
class EndnoteMatch:
    """A matched pair of endnote reference and endnote entry."""

    reference: EndnoteReference
    entry: EndnoteEntry


@dataclass
class EndnotesSection:
    """Detected endnotes section of a PDF."""

    start_page: int
    end_page: int
    entries: list[EndnoteEntry] = field(default_factory=list)
    is_chapter_based: bool = False
    chapter_names: list[str] = field(default_factory=list)
