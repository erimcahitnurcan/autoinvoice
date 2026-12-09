"""Exceptions raised while extracting text from invoice documents."""


class ExtractionError(Exception):
    """Base class for all text extraction errors."""


class PdfExtractionError(ExtractionError):
    """A file cannot be read as an unencrypted PDF."""


class OcrError(ExtractionError):
    """OCR failed for a specific document or image."""


class OcrUnavailableError(OcrError):
    """Tesseract or a required language model is not installed."""


class UnsupportedFileTypeError(ExtractionError):
    """The file type is neither a PDF nor a supported image format."""
