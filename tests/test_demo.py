"""Tests for the synthetic demo data set with deliberate faults."""

from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from autoinvoice.extraction import extract_pdf_text
from autoinvoice.ingest import IngestAction, ingest_folder
from autoinvoice.models import Invoice
from autoinvoice.pipeline import ProcessingStatus
from autoinvoice.storage import DuplicateReason, InvoiceDatabase
from autoinvoice.synthetic import render_invoice_pdf
from autoinvoice.synthetic.demo import build_demo_set, tamper_gross_total

TODAY = date(2026, 12, 10)


def test_tamper_replaces_printed_gross(sample_invoice: Invoice, tmp_path: Path) -> None:
    pdf = render_invoice_pdf(sample_invoice, tmp_path / "inv.pdf")

    tamper_gross_total(pdf, sample_invoice, Decimal("1315.05"))

    text = extract_pdf_text(pdf).text
    assert "1.315,05 EUR" in text
    assert "1.215,05 EUR" not in text
    assert "1.021,05 EUR" in text  # the net total is untouched


@pytest.fixture(scope="module")
def ingested(tmp_path_factory: pytest.TempPathFactory):
    root = tmp_path_factory.mktemp("demo")
    files = build_demo_set(root / "inbox", reference_date=TODAY)
    with InvoiceDatabase(root / "demo.db") as db:
        outcomes = ingest_folder(root / "inbox", db, today=TODAY)
        issues = {o.path.name: {i.code for i in db.issues_for(o.document_id)} for o in outcomes}
        methods = {o.path.name: db.get(o.document_id).method for o in outcomes}
        yield files, outcomes, issues, methods


def test_demo_set_has_every_outcome(ingested) -> None:
    files, outcomes, *_ = ingested

    assert len(files) == len(outcomes) == 15
    statuses = Counter(o.status for o in outcomes)
    assert statuses[ProcessingStatus.VALID] >= 8
    assert statuses[ProcessingStatus.NEEDS_REVIEW] >= 1
    assert statuses[ProcessingStatus.INVALID] >= 3
    assert statuses[ProcessingStatus.FAILED] == 1


def test_demo_set_contains_both_duplicate_kinds(ingested) -> None:
    _, outcomes, *_ = ingested

    reasons = {o.duplicate_reason for o in outcomes if o.action is IngestAction.DUPLICATE}
    assert reasons == {DuplicateReason.SAME_INVOICE, DuplicateReason.CONFLICTING_AMOUNT}


@pytest.mark.parametrize(
    ("file_name", "expected_code"),
    [
        ("tampered_total.pdf", "total_mismatch"),
        ("invalid_vat_id.pdf", "invalid_vat_id"),
        ("future_date.pdf", "future_invoice_date"),
        ("unusual_vat_rate.pdf", "unusual_vat_rate"),
    ],
)
def test_faulty_files_raise_the_intended_issue(
    ingested, file_name: str, expected_code: str
) -> None:
    _, _, issues, _ = ingested
    assert expected_code in issues[file_name]


def test_demo_set_is_reproducible(tmp_path: Path) -> None:
    first = build_demo_set(tmp_path / "a", reference_date=TODAY)
    second = build_demo_set(tmp_path / "b", reference_date=TODAY)

    assert [p.name for p in first] == [p.name for p in second]
    assert [p.read_bytes() for p in first] == [p.read_bytes() for p in second]


@pytest.mark.parametrize(
    ("file_name", "method"),
    [
        ("xrechnung_ubl.xml", "xrechnung_ubl"),
        ("xrechnung_cii.xml", "xrechnung_cii"),
        ("zugferd.pdf", "zugferd"),
    ],
)
def test_demo_set_has_clean_e_invoices(ingested, file_name: str, method: str) -> None:
    _, outcomes, _, methods = ingested

    [outcome] = [o for o in outcomes if o.path.name == file_name]
    assert outcome.status is ProcessingStatus.VALID
    assert methods[file_name] == method
