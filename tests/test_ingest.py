"""Tests for ingesting files into the database with duplicate detection."""

import hashlib
import shutil
from datetime import date
from pathlib import Path

import pymupdf
import pytest

from autoinvoice.ingest import IngestAction, ingest_file, ingest_folder, sha256_file
from autoinvoice.models import Invoice
from autoinvoice.pipeline import ProcessingStatus
from autoinvoice.storage import DuplicateReason, InvoiceDatabase
from autoinvoice.synthetic import render_invoice_pdf, render_scanned_invoice

TODAY = date(2026, 12, 10)


def _text_pdf(
    path: Path,
    *,
    number: str = "RE-2026-00500",
    vat_id: str = "DE136695976",
    gross: str = "119,00",
    extra_line: str = "",
) -> Path:
    """A minimal valid invoice PDF; ``extra_line`` changes the bytes but not the fields."""
    lines = [
        "Muster Handel GmbH · Weg 1 · 10115 Berlin",
        f"Rechnungsnummer: {number}",
        "Rechnungsdatum: 01.12.2026",
        "Fälligkeitsdatum: 15.12.2026",
        "Nettobetrag: 100,00 EUR",
        "zzgl. USt. 19 %: 19,00 EUR",
        f"Gesamtbetrag: {gross} EUR",
        f"USt-IdNr.: {vat_id}",
        extra_line,
    ]
    with pymupdf.open() as doc:
        page = doc.new_page()
        for index, line in enumerate(lines):
            page.insert_text((50, 80 + 16 * index), line, fontname="helv", fontsize=10)
        doc.save(path)
    return path


@pytest.fixture
def db(tmp_path: Path):
    with InvoiceDatabase(tmp_path / "test.db") as database:
        yield database


def test_sha256_file_matches_hashlib(tmp_path: Path) -> None:
    file = tmp_path / "data.bin"
    file.write_bytes(b"x" * 300_000)  # larger than one read chunk
    assert sha256_file(file) == hashlib.sha256(b"x" * 300_000).hexdigest()


def test_new_invoice_is_stored(db: InvoiceDatabase, tmp_path: Path) -> None:
    outcome = ingest_file(_text_pdf(tmp_path / "a.pdf"), db, today=TODAY)

    assert outcome.action is IngestAction.STORED
    assert outcome.status is ProcessingStatus.VALID
    assert db.get(outcome.document_id).fields.invoice_number == "RE-2026-00500"


def test_same_file_twice_is_skipped(db: InvoiceDatabase, tmp_path: Path) -> None:
    pdf = _text_pdf(tmp_path / "a.pdf")
    first = ingest_file(pdf, db, today=TODAY)

    second = ingest_file(pdf, db, today=TODAY)

    assert second.action is IngestAction.SKIPPED
    assert second.document_id == first.document_id
    assert len(db.list_documents()) == 1


def test_renamed_copy_is_skipped(db: InvoiceDatabase, tmp_path: Path) -> None:
    original = _text_pdf(tmp_path / "a.pdf")
    copy = shutil.copy(original, tmp_path / "copy_of_a.pdf")
    ingest_file(original, db, today=TODAY)

    assert ingest_file(copy, db, today=TODAY).action is IngestAction.SKIPPED


def test_same_invoice_in_different_file_is_duplicate(db: InvoiceDatabase, tmp_path: Path) -> None:
    first = ingest_file(_text_pdf(tmp_path / "a.pdf"), db, today=TODAY)

    second = ingest_file(_text_pdf(tmp_path / "b.pdf", extra_line="Vielen Dank!"), db, today=TODAY)

    assert second.action is IngestAction.DUPLICATE
    assert second.duplicate_of == first.document_id
    assert second.duplicate_reason is DuplicateReason.SAME_INVOICE
    assert db.get(second.document_id).is_duplicate


def test_same_number_with_different_amount_is_conflict(db: InvoiceDatabase, tmp_path: Path) -> None:
    first = ingest_file(_text_pdf(tmp_path / "a.pdf"), db, today=TODAY)

    second = ingest_file(_text_pdf(tmp_path / "b.pdf", gross="129,00"), db, today=TODAY)

    assert second.action is IngestAction.DUPLICATE
    assert second.duplicate_of == first.document_id
    assert second.duplicate_reason is DuplicateReason.CONFLICTING_AMOUNT


def test_same_number_from_other_supplier_is_not_duplicate(
    db: InvoiceDatabase, tmp_path: Path
) -> None:
    ingest_file(_text_pdf(tmp_path / "a.pdf"), db, today=TODAY)

    other = ingest_file(_text_pdf(tmp_path / "b.pdf", vat_id="DE123456788"), db, today=TODAY)

    assert other.action is IngestAction.STORED


def test_invoice_number_comparison_ignores_case(db: InvoiceDatabase, tmp_path: Path) -> None:
    ingest_file(_text_pdf(tmp_path / "a.pdf", number="re-2026-00500"), db, today=TODAY)

    second = ingest_file(_text_pdf(tmp_path / "b.pdf", number="RE-2026-00500"), db, today=TODAY)

    assert second.action is IngestAction.DUPLICATE


def test_failed_file_is_stored_but_never_an_original(db: InvoiceDatabase, tmp_path: Path) -> None:
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"garbage")

    outcome = ingest_file(broken, db, today=TODAY)

    assert outcome.action is IngestAction.STORED
    assert outcome.status is ProcessingStatus.FAILED
    assert ingest_file(broken, db, today=TODAY).action is IngestAction.SKIPPED


def test_without_vat_id_no_business_duplicate_check(db: InvoiceDatabase, tmp_path: Path) -> None:
    ingest_file(_text_pdf(tmp_path / "a.pdf", vat_id="unbekannt"), db, today=TODAY)

    second = ingest_file(
        _text_pdf(tmp_path / "b.pdf", vat_id="unbekannt", extra_line="x"), db, today=TODAY
    )

    assert second.action is IngestAction.STORED
    assert second.status is ProcessingStatus.INVALID  # the VAT ID is missing


def test_ingest_folder(db: InvoiceDatabase, sample_invoice: Invoice, tmp_path: Path) -> None:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    render_invoice_pdf(sample_invoice, inbox / "1.pdf")
    _text_pdf(inbox / "2.pdf")
    _text_pdf(inbox / "3.pdf", extra_line="Kopie")
    (inbox / "readme.txt").write_text("ignored", encoding="utf-8")

    outcomes = ingest_folder(inbox, db, today=TODAY)
    again = ingest_folder(inbox, db, today=TODAY)

    assert [o.action for o in outcomes] == [
        IngestAction.STORED,
        IngestAction.STORED,
        IngestAction.DUPLICATE,
    ]
    assert {o.action for o in again} == {IngestAction.SKIPPED}
    assert len(db.list_documents()) == 3


@pytest.mark.ocr
def test_scan_of_stored_pdf_is_detected_as_duplicate(
    db: InvoiceDatabase, sample_invoice: Invoice, tmp_path: Path
) -> None:
    pdf = ingest_file(render_invoice_pdf(sample_invoice, tmp_path / "inv.pdf"), db, today=TODAY)

    scan = ingest_file(
        render_scanned_invoice(sample_invoice, tmp_path / "inv_scan.png"), db, today=TODAY
    )

    assert scan.action is IngestAction.DUPLICATE
    assert scan.duplicate_of == pdf.document_id
    assert scan.duplicate_reason is DuplicateReason.SAME_INVOICE
