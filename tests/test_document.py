"""Tests for the document router that picks direct PDF text or OCR."""

from pathlib import Path

import pytest

from autoinvoice.extraction import (
    ExtractionMethod,
    UnsupportedFileTypeError,
    extract_text,
)
from autoinvoice.models import Invoice
from autoinvoice.synthetic import render_invoice_pdf, render_scanned_invoice


def test_digital_pdf_uses_text_layer(sample_invoice: Invoice, tmp_path: Path) -> None:
    pdf = render_invoice_pdf(sample_invoice, tmp_path / "digital.pdf")

    result = extract_text(pdf)

    assert result.method is ExtractionMethod.PDF_TEXT
    assert result.source == pdf
    assert "RE-2026-00042" in result.text


def test_suffix_check_is_case_insensitive(sample_invoice: Invoice, tmp_path: Path) -> None:
    pdf = render_invoice_pdf(sample_invoice, tmp_path / "DIGITAL.PDF")
    assert extract_text(pdf).method is ExtractionMethod.PDF_TEXT


def test_unsupported_file_type_raises(tmp_path: Path) -> None:
    document = tmp_path / "invoice.docx"
    document.write_bytes(b"fake")

    with pytest.raises(UnsupportedFileTypeError, match=r"\.docx"):
        extract_text(document)


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        extract_text(tmp_path / "missing.pdf")


@pytest.mark.ocr
def test_scanned_pdf_falls_back_to_ocr(sample_invoice: Invoice, tmp_path: Path) -> None:
    scan = render_scanned_invoice(sample_invoice, tmp_path / "scan.pdf", dpi=200)

    result = extract_text(scan)

    assert result.method is ExtractionMethod.OCR
    assert "RE-2026-00042" in "".join(result.text.split())


@pytest.mark.ocr
@pytest.mark.parametrize("suffix", [".png", ".jpg"])
def test_images_use_ocr(sample_invoice: Invoice, tmp_path: Path, suffix: str) -> None:
    scan = render_scanned_invoice(sample_invoice, tmp_path / f"scan{suffix}", dpi=200)

    result = extract_text(scan)

    assert result.method is ExtractionMethod.OCR
    assert result.page_count == 1
    assert "RE-2026-00042" in "".join(result.text.split())
