"""Tests for PDF text extraction with PyMuPDF."""

from pathlib import Path

import pymupdf
import pytest

from autoinvoice.extraction import PdfExtractionError, extract_pdf_text
from autoinvoice.models import Invoice
from autoinvoice.synthetic import render_invoice_pdf


@pytest.fixture
def invoice_pdf(sample_invoice: Invoice, tmp_path: Path) -> Path:
    return render_invoice_pdf(sample_invoice, tmp_path / "invoice.pdf")


@pytest.fixture
def blank_pdf(tmp_path: Path) -> Path:
    """A PDF without a text layer, like a scanned paper invoice."""
    path = tmp_path / "scanned.pdf"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(path)
    return path


def test_extracts_key_invoice_fields(invoice_pdf: Path) -> None:
    result = extract_pdf_text(invoice_pdf)

    assert "RE-2026-00042" in result.text
    assert "03.11.2026" in result.text
    assert "DE123456789" in result.text
    assert "1.215,05 EUR" in result.text


def test_preserves_german_umlauts(invoice_pdf: Path) -> None:
    text = extract_pdf_text(invoice_pdf).text

    assert "Nordlicht Bürotechnik GmbH" in text
    assert "München" in text
    assert "Fälligkeitsdatum" in text


def test_reports_pages_and_source(invoice_pdf: Path) -> None:
    result = extract_pdf_text(invoice_pdf)

    assert result.page_count == 1
    assert len(result.pages) == 1
    assert result.source == invoice_pdf
    assert result.has_text_layer


def test_accepts_string_path(invoice_pdf: Path) -> None:
    assert extract_pdf_text(str(invoice_pdf)).has_text_layer


def test_pdf_without_text_layer_is_flagged_for_ocr(blank_pdf: Path) -> None:
    result = extract_pdf_text(blank_pdf)

    assert result.page_count == 1
    assert not result.has_text_layer
    assert result.text.strip() == ""


def test_missing_file_raises_file_not_found(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        extract_pdf_text(tmp_path / "does-not-exist.pdf")


def test_directory_raises_file_not_found(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        extract_pdf_text(tmp_path)


def test_corrupt_file_raises_extraction_error(tmp_path: Path) -> None:
    corrupt = tmp_path / "corrupt.pdf"
    corrupt.write_bytes(b"this is not a pdf")

    with pytest.raises(PdfExtractionError, match="corrupt.pdf"):
        extract_pdf_text(corrupt)


def test_empty_file_raises_extraction_error(tmp_path: Path) -> None:
    empty = tmp_path / "empty.pdf"
    empty.write_bytes(b"")

    with pytest.raises(PdfExtractionError):
        extract_pdf_text(empty)


def test_non_pdf_document_raises_extraction_error(tmp_path: Path) -> None:
    # PyMuPDF can open plain text files as documents; we only accept real PDFs.
    text_file = tmp_path / "notes.txt"
    text_file.write_text("Rechnung RE-2026-00001", encoding="utf-8")

    with pytest.raises(PdfExtractionError, match="not a PDF"):
        extract_pdf_text(text_file)


def test_encrypted_pdf_raises_extraction_error(invoice_pdf: Path, tmp_path: Path) -> None:
    encrypted = tmp_path / "encrypted.pdf"
    with pymupdf.open(invoice_pdf) as doc:
        doc.save(
            encrypted,
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            owner_pw="owner-secret",
            user_pw="user-secret",
        )

    with pytest.raises(PdfExtractionError, match="password"):
        extract_pdf_text(encrypted)
