"""Tests for collecting report data from the database."""

from datetime import UTC, datetime
from decimal import Decimal

from autoinvoice.pipeline import ProcessingStatus
from autoinvoice.reporting import build_report
from autoinvoice.storage import InvoiceDatabase
from autoinvoice.validation import IssueCode


def test_entries_follow_database_order(populated_db: InvoiceDatabase) -> None:
    report = build_report(populated_db)

    assert [e.document.file_name for e in report.entries] == [
        "a.pdf",
        "b.pdf",
        "c.pdf",
        "d.pdf",
        "=1+2.pdf",
        "z.pdf",
    ]


def test_entries_carry_their_issues(populated_db: InvoiceDatabase) -> None:
    entries = {e.document.file_name: e for e in build_report(populated_db).entries}

    assert entries["a.pdf"].issues == ()
    assert [i.code for i in entries["d.pdf"].issues] == [IssueCode.TOTAL_MISMATCH]


def test_summary_counts(populated_db: InvoiceDatabase) -> None:
    summary = build_report(populated_db).summary

    assert summary.total_documents == 6
    assert summary.status_counts == {
        ProcessingStatus.VALID: 4,
        ProcessingStatus.NEEDS_REVIEW: 0,
        ProcessingStatus.INVALID: 1,
        ProcessingStatus.FAILED: 1,
    }
    assert summary.duplicates == 1


def test_payable_totals_exclude_duplicates_invalid_and_failed(
    populated_db: InvoiceDatabase,
) -> None:
    summary = build_report(populated_db).summary

    # a.pdf + b.pdf + =1+2.pdf; c.pdf is a duplicate, d.pdf invalid, z.pdf failed
    assert summary.payable_count == 3
    assert summary.payable_net == Decimal("400.00")
    assert summary.payable_vat == Decimal("52.00")
    assert summary.payable_gross == Decimal("452.00")


def test_supplier_totals_sorted_by_amount(populated_db: InvoiceDatabase) -> None:
    suppliers = build_report(populated_db).summary.suppliers

    assert [(s.name, s.invoice_count, s.gross_total) for s in suppliers] == [
        ("Muster Handel GmbH", 2, Decimal("238.00")),
        ("Nordlicht Bürotechnik GmbH", 1, Decimal("214.00")),
    ]


def test_generated_at_can_be_fixed(populated_db: InvoiceDatabase) -> None:
    moment = datetime(2026, 12, 12, 9, 30, tzinfo=UTC)
    assert build_report(populated_db, generated_at=moment).generated_at == moment


def test_empty_database(tmp_path) -> None:
    with InvoiceDatabase(tmp_path / "empty.db") as db:
        report = build_report(db)

    assert report.entries == ()
    assert report.summary.total_documents == 0
    assert report.summary.payable_gross == Decimal("0")
    assert report.summary.suppliers == ()
