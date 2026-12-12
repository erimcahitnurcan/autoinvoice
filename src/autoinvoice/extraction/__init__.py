"""Text extraction from invoice documents (PDF text layer and Tesseract OCR)."""

from autoinvoice.extraction.document import ExtractedText, ExtractionMethod, extract_text
from autoinvoice.extraction.errors import (
    ExtractionError,
    OcrError,
    OcrUnavailableError,
    PdfExtractionError,
    UnsupportedFileTypeError,
)
from autoinvoice.extraction.limits import ResourceLimitError
from autoinvoice.extraction.pdf_text import PdfText, extract_pdf_text

__all__ = [
    "ExtractedText",
    "ExtractionError",
    "ExtractionMethod",
    "OcrError",
    "OcrUnavailableError",
    "PdfExtractionError",
    "PdfText",
    "ResourceLimitError",
    "UnsupportedFileTypeError",
    "extract_pdf_text",
    "extract_text",
]
