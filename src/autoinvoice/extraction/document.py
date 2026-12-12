"""Single entry point that extracts text from any supported invoice file.

Routing:
* PDF with a text layer -> read the text directly (fast, exact)
* PDF without a text layer (scanned) -> render the pages and run OCR
* PNG / JPEG / TIFF / BMP image -> run OCR

E-invoice XML (``.xml``) has no text to extract; the pipeline reads it with
``autoinvoice.einvoice`` instead, so it is accepted (``SUPPORTED_SUFFIXES``) but
``extract_text`` refuses it.
"""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from autoinvoice.extraction import limits
from autoinvoice.extraction.errors import UnsupportedFileTypeError
from autoinvoice.extraction.ocr import DEFAULT_DPI, DEFAULT_LANG, ocr_image_file, ocr_pdf
from autoinvoice.extraction.pdf_text import extract_pdf_text

IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"})
E_INVOICE_SUFFIXES = frozenset({".xml"})
SUPPORTED_SUFFIXES = IMAGE_SUFFIXES | E_INVOICE_SUFFIXES | {".pdf"}


class ExtractionMethod(StrEnum):
    PDF_TEXT = "pdf_text"
    OCR = "ocr"
    XRECHNUNG_UBL = "xrechnung_ubl"
    XRECHNUNG_CII = "xrechnung_cii"
    ZUGFERD = "zugferd"


@dataclass(frozen=True, slots=True)
class ExtractedText:
    """Text of a document, one string per page, plus how it was obtained."""

    source: Path
    pages: tuple[str, ...]
    method: ExtractionMethod

    @property
    def text(self) -> str:
        return "\n".join(self.pages)

    @property
    def page_count(self) -> int:
        return len(self.pages)


def extract_text(
    path: str | Path, *, lang: str = DEFAULT_LANG, dpi: int = DEFAULT_DPI
) -> ExtractedText:
    """Extract the text of a PDF or image invoice, using OCR only when necessary.

    Raises:
        FileNotFoundError: ``path`` does not exist or is not a file.
        UnsupportedFileTypeError: the suffix is not a PDF or supported image type.
        ExtractionError: the file is corrupt or OCR failed (see ``errors.py``).
        ResourceLimitError: the file exceeds a limit in ``limits.py``.
    """
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"file not found: {path}")
    limits.check_file_size(path)

    suffix = path.suffix.lower()
    if suffix == ".pdf":
        pdf = extract_pdf_text(path)
        if pdf.has_text_layer:
            return ExtractedText(path, pdf.pages, ExtractionMethod.PDF_TEXT)
        return ExtractedText(path, ocr_pdf(path, lang=lang, dpi=dpi), ExtractionMethod.OCR)

    if suffix in IMAGE_SUFFIXES:
        return ExtractedText(path, ocr_image_file(path, lang=lang), ExtractionMethod.OCR)

    supported = sorted(SUPPORTED_SUFFIXES - E_INVOICE_SUFFIXES)
    raise UnsupportedFileTypeError(
        f"unsupported file type {suffix!r} for text extraction ({path.name}); "
        f"supported: {', '.join(supported)}"
    )
