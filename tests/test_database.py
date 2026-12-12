"""Tests for the SQLite invoice repository."""

import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from autoinvoice.models import Invoice
from autoinvoice.pipeline import ProcessedInvoice, ProcessingStatus, process_document
from autoinvoice.storage import DuplicateReason, InvoiceDatabase, invoice_number_key
from autoinvoice.storage.database import SCHEMA_VERSION
from autoinvoice.synthetic import render_invoice_pdf
from autoinvoice.validation import IssueCode, validate_invoice
from autoinvoice.validation.vies import ViesResult, ViesStatus

TODAY = date(2026, 12, 10)
SHA_A = "a" * 64
SHA_B = "b" * 64


@pytest.fixture
def db(tmp_path: Path):
    with InvoiceDatabase(tmp_path / "test.db") as database:
        yield database


@pytest.fixture
def processed(sample_invoice: Invoice, tmp_path: Path) -> ProcessedInvoice:
    return process_document(render_invoice_pdf(sample_invoice, tmp_path / "inv.pdf"), today=TODAY)


@pytest.fixture
def failed(tmp_path: Path) -> ProcessedInvoice:
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"garbage")
    return process_document(broken, today=TODAY)


def test_creates_schema_with_version(tmp_path: Path) -> None:
    path = tmp_path / "new.db"
    with InvoiceDatabase(path):
        pass

    # Note: "with sqlite3.connect()" only commits; closing() actually closes the connection.
    with closing(sqlite3.connect(path)) as conn:
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    assert {"documents", "issues"} <= tables
    assert version == SCHEMA_VERSION


def test_refuses_newer_schema_and_releases_the_file(tmp_path: Path) -> None:
    path = tmp_path / "future.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA user_version = 99")

    with pytest.raises(RuntimeError, match="schema version 99"):
        InvoiceDatabase(path)

    path.unlink()  # fails on Windows if the connection had been left open


def test_creates_missing_parent_folder(tmp_path: Path) -> None:
    with InvoiceDatabase(tmp_path / "a" / "b" / "invoices.db") as database:
        assert database.list_documents() == []


def test_save_and_get_round_trip(db: InvoiceDatabase, processed: ProcessedInvoice) -> None:
    doc_id = db.save(processed, file_sha256=SHA_A)

    stored = db.get(doc_id)

    assert stored.id == doc_id
    assert stored.file_name == "inv.pdf"
    assert stored.file_sha256 == SHA_A
    assert stored.method == "pdf_text"
    assert stored.status is ProcessingStatus.VALID
    assert stored.fields == processed.fields  # dates and Decimals come back exactly
    assert stored.fields.gross_total == Decimal("1215.05")
    assert stored.duplicate_of is None
    assert not stored.is_duplicate


def test_money_is_stored_as_integer_cents(db: InvoiceDatabase, processed: ProcessedInvoice) -> None:
    doc_id = db.save(processed, file_sha256=SHA_A)

    row = db.connection.execute(
        "SELECT gross_total_cents, typeof(gross_total_cents) FROM documents WHERE id = ?", (doc_id,)
    ).fetchone()
    assert tuple(row) == (121505, "integer")


def test_issues_are_stored(db: InvoiceDatabase, processed: ProcessedInvoice) -> None:
    tampered_fields = replace(processed.fields, gross_total=Decimal("1.00"))
    tampered = replace(
        processed,
        fields=tampered_fields,
        validation=validate_invoice(tampered_fields, today=TODAY),
    )

    doc_id = db.save(tampered, file_sha256=SHA_A)

    stored = db.get(doc_id)
    assert stored.status is ProcessingStatus.INVALID
    assert [issue.code for issue in db.issues_for(doc_id)] == [IssueCode.TOTAL_MISMATCH]


def test_failed_document_keeps_error(db: InvoiceDatabase, failed: ProcessedInvoice) -> None:
    stored = db.get(db.save(failed, file_sha256=SHA_A))

    assert stored.status is ProcessingStatus.FAILED
    assert stored.error is not None and "broken.pdf" in stored.error
    assert stored.method is None


def test_find_by_sha256(db: InvoiceDatabase, processed: ProcessedInvoice) -> None:
    doc_id = db.save(processed, file_sha256=SHA_A)

    assert db.find_by_sha256(SHA_A).id == doc_id
    assert db.find_by_sha256(SHA_B) is None


def test_update_file_location(
    db: InvoiceDatabase, processed: ProcessedInvoice, tmp_path: Path
) -> None:
    doc_id = db.save(processed, file_sha256=SHA_A)
    moved = tmp_path / "processed" / "inv (1).pdf"

    db.update_file_location(doc_id, moved)

    stored = db.get(doc_id)
    assert stored.file_path == str(moved)
    assert stored.file_name == "inv (1).pdf"
    with pytest.raises(KeyError):
        db.update_file_location(999, moved)


def test_find_original_ignores_duplicates(db: InvoiceDatabase, processed: ProcessedInvoice) -> None:
    original = db.save(processed, file_sha256=SHA_A)
    db.save(
        processed,
        file_sha256=SHA_B,
        duplicate_of=original,
        duplicate_reason=DuplicateReason.SAME_INVOICE,
    )

    found = db.find_original("DE123456788", "RE-2026-00042")

    assert found is not None and found.id == original
    assert db.find_original("DE123456788", "RE-2026-99999") is None


def test_find_original_normalises_keys(db: InvoiceDatabase, processed: ProcessedInvoice) -> None:
    original = db.save(processed, file_sha256=SHA_A)
    assert db.find_original("de 123 456 788", " re-2026-00042 ").id == original


def test_duplicate_is_stored_with_reason(db: InvoiceDatabase, processed: ProcessedInvoice) -> None:
    original = db.save(processed, file_sha256=SHA_A)
    copy = db.save(
        processed,
        file_sha256=SHA_B,
        duplicate_of=original,
        duplicate_reason=DuplicateReason.SAME_INVOICE,
    )

    stored = db.get(copy)
    assert stored.is_duplicate
    assert stored.duplicate_of == original
    assert stored.duplicate_reason is DuplicateReason.SAME_INVOICE


def test_duplicate_must_reference_existing_document(
    db: InvoiceDatabase, processed: ProcessedInvoice
) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        db.save(
            processed,
            file_sha256=SHA_A,
            duplicate_of=999,
            duplicate_reason=DuplicateReason.SAME_INVOICE,
        )


def test_hostile_text_is_stored_verbatim(db: InvoiceDatabase, processed: ProcessedInvoice) -> None:
    hostile = "X'); DROP TABLE documents;--"
    doc_id = db.save(
        replace(processed, fields=replace(processed.fields, supplier_name=hostile)),
        file_sha256=SHA_A,
    )

    assert db.get(doc_id).fields.supplier_name == hostile
    assert len(db.list_documents()) == 1


def test_data_survives_reopening(tmp_path: Path, processed: ProcessedInvoice) -> None:
    path = tmp_path / "persist.db"
    with InvoiceDatabase(path) as first:
        doc_id = first.save(processed, file_sha256=SHA_A)

    with InvoiceDatabase(path) as second:
        assert second.get(doc_id).fields == processed.fields


def test_list_documents_in_insertion_order(
    db: InvoiceDatabase, processed: ProcessedInvoice, failed: ProcessedInvoice
) -> None:
    first = db.save(processed, file_sha256=SHA_A)
    second = db.save(failed, file_sha256=SHA_B)

    assert [doc.id for doc in db.list_documents()] == [first, second]


def test_get_unknown_id_raises(db: InvoiceDatabase) -> None:
    with pytest.raises(KeyError):
        db.get(42)


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        ("RE-2026-00500", "RE-2026-0500", True),
        ("RE-2026-00500", "re 2026/500", True),
        ("RE-2026-00500", "RE2026-00500", True),
        ("RE-2026-00500", "RE-2026-00050", False),
        ("RE-2026-00500", "RE-2026-00501", False),
        ("A-1", "A-10", False),
        ("0", "00", True),
    ],
)
def test_invoice_number_key(a: str, b: str, same: bool) -> None:
    assert (invoice_number_key(a) == invoice_number_key(b)) is same


def test_migration_recomputes_invoice_number_keys(tmp_path: Path) -> None:
    path = tmp_path / "v1.db"
    with InvoiceDatabase(path) as db:
        pass
    with closing(sqlite3.connect(path)) as conn, conn:  # simulate a version 1 database
        conn.execute(
            "INSERT INTO documents (file_name, file_path, file_sha256, processed_at, status, "
            "invoice_number, invoice_number_key, supplier_vat_id) "
            "VALUES ('a.pdf', 'a.pdf', 'x', '2026-12-01', 'valid', "
            "'RE-2026-00500', 'RE-2026-00500', 'DE136695976')"
        )
        conn.execute("PRAGMA user_version = 1")

    with InvoiceDatabase(path) as db:
        assert db.find_original("DE136695976", "RE2026-500") is not None
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


# --- VIES (schema version 3) -----------------------------------------------------------


def test_vies_check_round_trip_and_upsert(db: InvoiceDatabase) -> None:
    first = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
    later = datetime(2026, 12, 13, 9, 0, tzinfo=UTC)

    assert db.get_vies_check("DE136695976") is None
    db.save_vies_check("DE136695976", True, first)
    assert db.get_vies_check("DE136695976") == (True, first)
    db.save_vies_check("DE136695976", False, later)
    assert db.get_vies_check("DE136695976") == (False, later)


def test_document_keeps_vies_result(db: InvoiceDatabase, processed: ProcessedInvoice) -> None:
    checked = datetime(2026, 12, 12, 9, 30, tzinfo=UTC)
    with_vies = replace(
        processed, vies=ViesResult("DE136695976", ViesStatus.NOT_REGISTERED, checked)
    )

    stored = db.get(db.save(with_vies, file_sha256="v"))
    plain = db.get(db.save(processed, file_sha256="p"))

    assert (stored.vies_status, stored.vies_checked_at) == (ViesStatus.NOT_REGISTERED, checked)
    assert (plain.vies_status, plain.vies_checked_at) == (None, None)


def test_migration_v2_to_v3(tmp_path: Path) -> None:
    path = tmp_path / "v2.db"
    with InvoiceDatabase(path):
        pass
    with closing(sqlite3.connect(path)) as conn, conn:  # rebuild a version 2 database
        conn.execute("DROP TABLE vies_checks")
        conn.execute("ALTER TABLE documents DROP COLUMN vies_status")
        conn.execute("ALTER TABLE documents DROP COLUMN vies_checked_at")
        conn.execute(
            "INSERT INTO documents (file_name, file_path, file_sha256, processed_at, status) "
            "VALUES ('a.pdf', 'a.pdf', 'x', '2026-12-01T00:00:00+00:00', 'valid')"
        )
        conn.execute("PRAGMA user_version = 2")

    with InvoiceDatabase(path) as db:
        [doc] = db.list_documents()
        assert doc.vies_status is None
        db.save_vies_check("DE136695976", True, datetime(2026, 12, 12, tzinfo=UTC))
    with InvoiceDatabase(path):  # opening again must not fail (migration is idempotent)
        pass
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION == 3
