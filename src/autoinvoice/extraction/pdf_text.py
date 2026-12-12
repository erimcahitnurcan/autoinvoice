"""Extract the embedded text layer of a PDF with PyMuPDF.

Digitally created PDFs contain a text layer that can be read directly, which is
fast and exact. Scanned PDFs contain only images; for those ``has_text_layer`` is
``False`` and the document must go through OCR instead (Phase 3).
"""

from dataclasses import dataclass
from pathlib import Path

import pymupdf

from autoinvoice.extraction import limits
from autoinvoice.extraction.errors import PdfExtractionError

# Fewer non-whitespace characters than this means "no usable text layer".
# Scanned PDFs sometimes carry a few stray characters (page numbers, watermarks).
MIN_TEXT_CHARS = 20


@dataclass(frozen=True, slots=True)
class PdfText:
    """The text of a PDF, one string per page."""

    source: Path
    pages: tuple[str, ...]

    @property
    def text(self) -> str:
        return "\n".join(self.pages)

    @property
    def page_count(self) -> int:
        return len(self.pages)

    @property
    def has_text_layer(self) -> bool:
        visible_chars = sum(len("".join(page.split())) for page in self.pages)
        return visible_chars >= MIN_TEXT_CHARS


def extract_pdf_text(path: str | Path) -> PdfText:
    """Return the text of every page of the PDF at ``path``.

    Raises:
        FileNotFoundError: ``path`` does not exist or is not a file.
        PdfExtractionError: the file is empty, corrupt, not a PDF or password-protected.
    """
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"PDF not found: {path}")

    try:
        doc = pymupdf.open(path)
    except (pymupdf.FileDataError, pymupdf.EmptyFileError) as exc:
        raise PdfExtractionError(f"cannot open {path.name}: {exc}") from exc

    with doc:
        if not doc.is_pdf:
            raise PdfExtractionError(f"{path.name} is not a PDF")
        if doc.needs_pass:
            raise PdfExtractionError(f"{path.name} is protected by a password")

        limits.check_page_count(doc.page_count, path.name)
        # sort=True orders text blocks top-to-bottom, left-to-right (reading order).
        pages = tuple(page.get_text("text", sort=True) for page in doc)

    return PdfText(source=path, pages=pages)
