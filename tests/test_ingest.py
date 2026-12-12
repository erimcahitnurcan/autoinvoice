"""Tests for ingesting files into the database with duplicate detection."""

import hashlib
import shutil
from datetime import date
from pathlib import Path

import pytest

from autoinvoice.ingest import IngestAction, ingest_file, ingest_folder, sha256_file
from autoinvoice.models import Invoice
from autoinvoice.pipeline import ProcessingStatus
from autoinvoice.storage import DuplicateReason, InvoiceDatabase
from autoinvoice.synthetic import render_invoice_pdf, render_scanned_invoice
from tests.pdf_factory import text_invoice_pdf as _text_pdf

TODAY = date(2026, 12, 10)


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


# --- reformatted invoice numbers (security audit: double payment) -----------------------


@pytest.mark.parametrize(
    "variant", ["RE-2026-0500", "RE2026-00500", "re-2026/500", "RE/2026/00500"]
)
def test_reformatted_invoice_number_is_the_same_invoice(
    variant: str, db: InvoiceDatabase, tmp_path: Path
) -> None:
    ingest_file(_text_pdf(tmp_path / "a.pdf", number="RE-2026-00500"), db, today=TODAY)

    second = ingest_file(_text_pdf(tmp_path / "b.pdf", number=variant), db, today=TODAY)

    assert second.action is IngestAction.DUPLICATE
    assert second.duplicate_reason is DuplicateReason.SAME_INVOICE


def test_different_number_same_supplier_date_and_total_is_possible_duplicate(
    db: InvoiceDatabase, tmp_path: Path
) -> None:
    # Separators dropped entirely: the number key differs, the invoice does not.
    first = ingest_file(_text_pdf(tmp_path / "a.pdf", number="RE-2026-00500"), db, today=TODAY)

    second = ingest_file(_text_pdf(tmp_path / "b.pdf", number="RE202600500"), db, today=TODAY)

    assert second.action is IngestAction.DUPLICATE
    assert second.duplicate_of == first.document_id
    assert second.duplicate_reason is DuplicateReason.POSSIBLE_DUPLICATE


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({"number": "RE-2026-00050", "invoice_date": "02.12.2026"}, "500 and 50 differ"),
        ({"number": "RE-2026-00501", "invoice_date": "02.12.2026"}, "other date"),
        (
            {"number": "RE-2026-00501", "net": "200,00", "vat": "38,00", "gross": "238,00"},
            "other total",
        ),
        ({"number": "RE-2026-00501", "vat_id": "DE123456788"}, "other supplier"),
    ],
)
def test_distinct_invoices_are_not_flagged(
    changes: dict[str, str], why: str, db: InvoiceDatabase, tmp_path: Path
) -> None:
    ingest_file(_text_pdf(tmp_path / "a.pdf", number="RE-2026-00500"), db, today=TODAY)

    other = ingest_file(_text_pdf(tmp_path / "b.pdf", **changes), db, today=TODAY)

    assert other.action is IngestAction.STORED, why


def test_file_stored_by_another_process_during_ocr_is_skipped(
    db: InvoiceDatabase, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Race: the RPA bot and the dashboard pick up the same file at the same time.
    import autoinvoice.ingest as ingest

    pdf = _text_pdf(tmp_path / "a.pdf")
    real_process = ingest.process_document

    def slow_process(path, **kwargs):
        monkeypatch.setattr(ingest, "process_document", real_process)  # race only once
        with InvoiceDatabase(db.path) as other:  # the other process wins the race
            ingest_file(path, other, today=TODAY)
        return real_process(path, **kwargs)

    monkeypatch.setattr(ingest, "process_document", slow_process)

    outcome = ingest_file(pdf, db, today=TODAY)

    assert outcome.action is IngestAction.SKIPPED
    assert len(db.list_documents()) == 1


def test_exclusive_rolls_back_on_error(db: InvoiceDatabase, tmp_path: Path) -> None:
    with pytest.raises(RuntimeError), db.exclusive():
        db.connection.execute(
            "INSERT INTO documents (file_name, file_path, file_sha256, processed_at, status) "
            "VALUES ('x', 'x', 'x', 'x', 'valid')"
        )
        raise RuntimeError("boom")

    assert db.list_documents() == []
    assert not db.connection.in_transaction


def test_unreadable_total_is_never_a_possible_duplicate(
    db: InvoiceDatabase, tmp_path: Path
) -> None:
    ingest_file(_text_pdf(tmp_path / "a.pdf", gross="unleserlich"), db, today=TODAY)

    other = ingest_file(
        _text_pdf(tmp_path / "b.pdf", number="RE-2026-00501", gross="unleserlich"), db, today=TODAY
    )

    assert db.get(other.document_id).fields.gross_total is None
    assert other.action is IngestAction.STORED


def test_ingest_folder_reads_xrechnung(
    db: InvoiceDatabase, sample_invoice: Invoice, tmp_path: Path
) -> None:
    from autoinvoice.synthetic.einvoice import render_cii_xml

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "a.xml").write_bytes(render_cii_xml(sample_invoice))

    [outcome] = ingest_folder(inbox, db, today=TODAY)

    assert outcome.action is IngestAction.STORED
    assert db.get(outcome.document_id).method == "xrechnung_cii"
