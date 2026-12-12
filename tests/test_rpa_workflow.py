"""Tests for the RPA workflow: process the inbox and move each file by its result."""

import json
import shutil
import sqlite3
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from autoinvoice.ingest import ingest_file
from autoinvoice.pipeline import ProcessingStatus
from autoinvoice.reporting import build_report
from autoinvoice.rpa import AuditLog, Destination, WorkflowFolders, move_unique, run_once
from autoinvoice.storage import InvoiceDatabase
from autoinvoice.synthetic import render_invoice_pdf
from tests.pdf_factory import text_invoice_pdf

TODAY = date(2026, 12, 10)


@pytest.fixture
def folders(tmp_path: Path) -> WorkflowFolders:
    folders = WorkflowFolders.under(tmp_path / "out", inbox=tmp_path / "inbox")
    folders.ensure()
    return folders


@pytest.fixture
def db(tmp_path: Path):
    with InvoiceDatabase(tmp_path / "rpa.db") as database:
        yield database


def _run(folders: WorkflowFolders, db: InvoiceDatabase, **kwargs):
    return run_once(folders, db, today=TODAY, settle_seconds=0, **kwargs)


def _by_name(results):
    return {result.source.name: result for result in results}


def test_each_result_goes_to_its_folder(folders: WorkflowFolders, db: InvoiceDatabase) -> None:
    inbox = folders.inbox
    text_invoice_pdf(inbox / "a_valid.pdf")
    text_invoice_pdf(inbox / "b_copy.pdf", extra_line="Kopie")  # same invoice as a
    text_invoice_pdf(inbox / "c_conflict.pdf", gross="129,00")  # same number, other amount
    text_invoice_pdf(inbox / "d_invalid.pdf", number="RE-2026-00700", gross="1,00")
    (inbox / "f_broken.pdf").write_bytes(b"garbage")
    (inbox / "g_notes.txt").write_text("not an invoice", encoding="utf-8")

    results = _by_name(_run(folders, db))

    expected = {
        "a_valid.pdf": Destination.PROCESSED,
        "b_copy.pdf": Destination.DUPLICATES,
        "c_conflict.pdf": Destination.REVIEW,
        "d_invalid.pdf": Destination.REVIEW,
        "f_broken.pdf": Destination.FAILED,
        "g_notes.txt": Destination.FAILED,
    }
    for name, destination in expected.items():
        assert results[name].destination is destination, name
        assert (folders.folder_for(destination) / name).is_file(), name
    assert not any(folders.inbox.iterdir())  # inbox is empty afterwards


def test_needs_review_goes_to_review(folders: WorkflowFolders, db: InvoiceDatabase) -> None:
    text_invoice_pdf(folders.inbox / "odd_rate.pdf", vat_rate="16", vat="16,00", gross="116,00")

    [result] = _run(folders, db)

    assert result.status is ProcessingStatus.NEEDS_REVIEW
    assert result.destination is Destination.REVIEW


def test_database_points_to_the_moved_file(folders: WorkflowFolders, db: InvoiceDatabase) -> None:
    text_invoice_pdf(folders.inbox / "a.pdf")

    [result] = _run(folders, db)

    stored = db.get(result.document_id)
    assert Path(stored.file_path) == folders.processed / "a.pdf" == result.target


def test_identical_file_delivered_again_goes_to_duplicates(
    folders: WorkflowFolders, db: InvoiceDatabase
) -> None:
    pdf = text_invoice_pdf(folders.inbox / "a.pdf")
    backup = shutil.copy(pdf, folders.inbox.parent / "a_backup.pdf")
    _run(folders, db)

    shutil.copy(backup, folders.inbox / "a.pdf")  # the same file arrives a second time
    [result] = _run(folders, db)

    assert result.destination is Destination.DUPLICATES
    assert result.target == folders.duplicates / "a.pdf"
    assert (folders.processed / "a.pdf").is_file()  # the original stays where it is
    assert Path(db.get(result.document_id).file_path) == folders.processed / "a.pdf"


def test_recovers_a_file_that_was_stored_but_not_moved(
    folders: WorkflowFolders, db: InvoiceDatabase
) -> None:
    # Simulates a crash after the database commit and before the move.
    pdf = text_invoice_pdf(folders.inbox / "a.pdf")
    ingest_file(pdf, db, today=TODAY)

    [result] = _run(folders, db)

    assert result.destination is Destination.PROCESSED  # not "duplicates"
    assert "recovered" in result.note
    assert len(db.list_documents()) == 1


def test_name_clash_never_overwrites(folders: WorkflowFolders, db: InvoiceDatabase) -> None:
    existing = folders.processed / "a.pdf"
    existing.write_bytes(b"older file")
    text_invoice_pdf(folders.inbox / "a.pdf")

    [result] = _run(folders, db)

    assert result.target == folders.processed / "a (1).pdf"
    assert existing.read_bytes() == b"older file"


def test_move_unique_counts_up(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    (target / "x.pdf").write_bytes(b"0")
    (target / "x (1).pdf").write_bytes(b"1")
    source = tmp_path / "x.pdf"
    source.write_bytes(b"new")

    moved = move_unique(source, target)

    assert moved == target / "x (2).pdf"
    assert moved.read_bytes() == b"new"
    assert not source.exists()


@pytest.mark.parametrize("name", ["~$draft.pdf", ".hidden.pdf", "upload.pdf.part", "x.tmp"])
def test_temporary_files_are_left_alone(
    folders: WorkflowFolders, db: InvoiceDatabase, name: str
) -> None:
    (folders.inbox / name).write_bytes(b"still downloading")

    assert _run(folders, db) == []
    assert (folders.inbox / name).exists()


def test_subfolders_are_not_touched(folders: WorkflowFolders, db: InvoiceDatabase) -> None:
    nested = folders.inbox / "archive"
    nested.mkdir()
    text_invoice_pdf(nested / "a.pdf")

    assert _run(folders, db) == []
    assert (nested / "a.pdf").exists()


def test_a_locked_file_stays_in_the_inbox(
    folders: WorkflowFolders, db: InvoiceDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    text_invoice_pdf(folders.inbox / "a.pdf")

    def locked(*args, **kwargs):
        raise PermissionError("file is in use")

    monkeypatch.setattr(Path, "rename", locked)
    [result] = _run(folders, db)

    assert result.error is not None and "in use" in result.error
    assert result.target is None
    assert (folders.inbox / "a.pdf").exists()  # retried on the next run

    monkeypatch.undo()
    [retry] = _run(folders, db)
    assert retry.destination is Destination.PROCESSED
    assert "recovered" in retry.note


def test_audit_log_has_one_json_line_per_file(
    folders: WorkflowFolders, db: InvoiceDatabase, tmp_path: Path
) -> None:
    text_invoice_pdf(folders.inbox / "a.pdf")
    (folders.inbox / "b.pdf").write_bytes(b"garbage")
    audit = AuditLog(tmp_path / "logs" / "audit.jsonl")

    _run(folders, db, audit=audit)

    lines = [json.loads(line) for line in audit.path.read_text(encoding="utf-8").splitlines()]
    assert [(e["file"], e["destination"], e["status"]) for e in lines] == [
        ("a.pdf", "processed", "valid"),
        ("b.pdf", "failed", "failed"),
    ]
    assert lines[0]["document_id"] == 1
    assert lines[0]["timestamp"].endswith("+00:00")


def test_a_transient_error_leaves_the_file_for_a_retry(
    folders: WorkflowFolders, db: InvoiceDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    import autoinvoice.rpa.workflow as workflow

    real_ingest = workflow.ingest_file

    def flaky(path, *args, **kwargs):
        if path.name == "a.pdf":
            raise sqlite3.OperationalError("database is locked")
        return real_ingest(path, *args, **kwargs)

    monkeypatch.setattr(workflow, "ingest_file", flaky)
    text_invoice_pdf(folders.inbox / "a.pdf")
    text_invoice_pdf(folders.inbox / "b.pdf", number="RE-2026-00900")

    results = _by_name(_run(folders, db))

    assert "database is locked" in results["a.pdf"].error
    assert (folders.inbox / "a.pdf").exists()  # retried on the next pass
    assert results["b.pdf"].destination is Destination.PROCESSED


def test_an_unexpected_error_moves_the_file_to_failed(
    folders: WorkflowFolders, db: InvoiceDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A poison file must not be retried forever (security audit finding).
    import autoinvoice.rpa.workflow as workflow

    def broken(*args, **kwargs):
        raise RuntimeError("parser crashed")

    monkeypatch.setattr(workflow, "ingest_file", broken)
    text_invoice_pdf(folders.inbox / "a.pdf")

    [result] = _run(folders, db)

    assert result.destination is Destination.FAILED
    assert result.error is None
    assert "RuntimeError: parser crashed" in result.note
    assert (folders.failed / "a.pdf").is_file()


def test_resent_invoice_with_reformatted_number_is_not_paid_twice(
    folders: WorkflowFolders, db: InvoiceDatabase
) -> None:
    # Security audit: these three files used to land in processed/ and triple the total.
    text_invoice_pdf(folders.inbox / "1_original.pdf", number="RE-2026-00500")
    text_invoice_pdf(folders.inbox / "2_resent.pdf", number="RE-2026-0500")
    text_invoice_pdf(folders.inbox / "3_resent.pdf", number="RE202600500")

    results = _by_name(_run(folders, db))

    assert results["1_original.pdf"].destination is Destination.PROCESSED
    assert results["2_resent.pdf"].destination is Destination.DUPLICATES
    assert results["3_resent.pdf"].destination is Destination.REVIEW
    summary = build_report(db).summary
    assert (summary.payable_count, summary.payable_gross) == (1, Decimal("119.00"))


def test_not_registered_supplier_goes_to_review_and_is_not_payable(
    folders: WorkflowFolders, db: InvoiceDatabase
) -> None:
    from autoinvoice.validation.vies import ViesResult, ViesStatus

    class NotRegistered:
        def check(self, vat_id: str) -> ViesResult:
            return ViesResult(vat_id, ViesStatus.NOT_REGISTERED, datetime(2026, 12, 10, tzinfo=UTC))

    text_invoice_pdf(folders.inbox / "a.pdf")

    [result] = _run(folders, db, vat_checker=NotRegistered())

    assert result.destination is Destination.REVIEW
    assert db.get(result.document_id).vies_status is ViesStatus.NOT_REGISTERED
    assert build_report(db).summary.payable_count == 0


def test_xrechnung_is_processed_and_its_pdf_twin_is_a_duplicate(
    folders: WorkflowFolders, db: InvoiceDatabase
) -> None:
    from autoinvoice.synthetic.einvoice import render_ubl_xml
    from autoinvoice.synthetic.generator import generate_invoices

    [invoice] = generate_invoices(1, seed=7, reference_date=TODAY)
    (folders.inbox / "a.xml").write_bytes(render_ubl_xml(invoice))
    [first] = _run(folders, db)
    render_invoice_pdf(invoice, folders.inbox / "b.pdf")
    [second] = _run(folders, db)

    assert first.destination is Destination.PROCESSED
    assert (folders.processed / "a.xml").exists()
    assert second.destination is Destination.DUPLICATES
