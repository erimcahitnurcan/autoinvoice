"""Tests for the end-to-end processing pipeline."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pymupdf
import pytest

from autoinvoice.extraction import ExtractionMethod
from autoinvoice.models import Invoice
from autoinvoice.pipeline import ProcessingStatus, process_document, process_folder
from autoinvoice.synthetic import render_invoice_pdf, render_scanned_invoice
from autoinvoice.validation import IssueCode

TODAY = date(2026, 12, 10)


def _text_pdf(path: Path, lines: list[str]) -> Path:
    """Write a minimal one-page PDF containing ``lines``."""
    with pymupdf.open() as doc:
        page = doc.new_page()
        for number, line in enumerate(lines):
            page.insert_text((50, 80 + 16 * number), line, fontname="helv", fontsize=10)
        doc.save(path)
    return path


def test_valid_digital_invoice(sample_invoice: Invoice, tmp_path: Path) -> None:
    pdf = render_invoice_pdf(sample_invoice, tmp_path / "ok.pdf")

    result = process_document(pdf, today=TODAY)

    assert result.status is ProcessingStatus.VALID
    assert result.method is ExtractionMethod.PDF_TEXT
    assert result.fields.gross_total == Decimal("1215.05")
    assert result.error is None


def test_inconsistent_totals_are_invalid(tmp_path: Path) -> None:
    pdf = _text_pdf(
        tmp_path / "tampered.pdf",
        [
            "Muster Handel GmbH · Weg 1 · 10115 Berlin",
            "Rechnungsnummer: RE-2026-00999",
            "Rechnungsdatum: 01.12.2026",
            "Fälligkeitsdatum: 15.12.2026",
            "Nettobetrag: 100,00 EUR",
            "zzgl. USt. 19 %: 19,00 EUR",
            "Gesamtbetrag: 129,00 EUR",
            "USt-IdNr.: DE136695976",
        ],
    )

    result = process_document(pdf, today=TODAY)

    assert result.status is ProcessingStatus.INVALID
    assert [issue.code for issue in result.validation.errors] == [IssueCode.TOTAL_MISMATCH]


def test_warnings_only_needs_review(tmp_path: Path) -> None:
    pdf = _text_pdf(
        tmp_path / "no-due-date.pdf",
        [
            "Muster Handel GmbH · Weg 1 · 10115 Berlin",
            "Rechnungsnummer: RE-2026-00998",
            "Rechnungsdatum: 01.12.2026",
            "Nettobetrag: 100,00 EUR",
            "zzgl. USt. 19 %: 19,00 EUR",
            "Gesamtbetrag: 119,00 EUR",
            "USt-IdNr.: DE136695976",
        ],
    )

    result = process_document(pdf, today=TODAY)

    assert result.status is ProcessingStatus.NEEDS_REVIEW
    assert [issue.field for issue in result.validation.warnings] == ["due_date"]


def test_unreadable_file_fails_without_raising(tmp_path: Path) -> None:
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"garbage")

    result = process_document(broken, today=TODAY)

    assert result.status is ProcessingStatus.FAILED
    assert result.error is not None
    assert "broken.pdf" in result.error
    assert result.method is None


def test_process_folder_handles_mixed_files(sample_invoice: Invoice, tmp_path: Path) -> None:
    render_invoice_pdf(sample_invoice, tmp_path / "b_ok.pdf")
    (tmp_path / "a_broken.pdf").write_bytes(b"garbage")
    (tmp_path / "notes.txt").write_text("ignored", encoding="utf-8")
    (tmp_path / "subfolder").mkdir()

    results = process_folder(tmp_path, today=TODAY)

    assert [r.source.name for r in results] == ["a_broken.pdf", "b_ok.pdf"]  # sorted, no .txt
    assert [r.status for r in results] == [ProcessingStatus.FAILED, ProcessingStatus.VALID]


def test_process_folder_requires_a_directory(tmp_path: Path) -> None:
    with pytest.raises(NotADirectoryError):
        process_folder(tmp_path / "missing", today=TODAY)


@pytest.mark.ocr
def test_valid_scanned_invoice(sample_invoice: Invoice, tmp_path: Path) -> None:
    scan = render_scanned_invoice(sample_invoice, tmp_path / "scan.png")

    result = process_document(scan, today=TODAY)

    assert result.method is ExtractionMethod.OCR
    assert result.status in {ProcessingStatus.VALID, ProcessingStatus.NEEDS_REVIEW}
    assert result.validation.is_valid
