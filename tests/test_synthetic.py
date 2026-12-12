"""Tests for synthetic invoice generation and PDF rendering."""

from datetime import date
from pathlib import Path

import pymupdf
import pytest

from autoinvoice.models import Invoice
from autoinvoice.synthetic import generate_invoices, render_invoice_pdf, render_invoice_pdf_bytes
from autoinvoice.validation.vat_id import is_valid_german_vat_id

REFERENCE_DATE = date(2026, 12, 1)


def test_same_seed_produces_identical_invoices() -> None:
    first = generate_invoices(5, seed=42, reference_date=REFERENCE_DATE)
    second = generate_invoices(5, seed=42, reference_date=REFERENCE_DATE)
    assert first == second


def test_different_seeds_produce_different_invoices() -> None:
    first = generate_invoices(5, seed=1, reference_date=REFERENCE_DATE)
    second = generate_invoices(5, seed=2, reference_date=REFERENCE_DATE)
    assert first != second


def test_generates_requested_count_with_unique_numbers() -> None:
    invoices = generate_invoices(20, seed=7, reference_date=REFERENCE_DATE)
    assert len(invoices) == 20
    assert len({inv.invoice_number for inv in invoices}) == 20


def test_generated_dates_are_plausible() -> None:
    for inv in generate_invoices(20, seed=7, reference_date=REFERENCE_DATE):
        assert inv.invoice_date <= REFERENCE_DATE
        assert inv.due_date > inv.invoice_date
        assert inv.supplier != inv.buyer


def test_generated_vat_ids_pass_the_checksum() -> None:
    for inv in generate_invoices(50, seed=11, reference_date=REFERENCE_DATE):
        assert is_valid_german_vat_id(inv.supplier.vat_id)
        assert is_valid_german_vat_id(inv.buyer.vat_id)


def test_count_must_be_positive() -> None:
    with pytest.raises(ValueError, match="count"):
        generate_invoices(0, seed=1, reference_date=REFERENCE_DATE)


def test_render_creates_single_page_pdf(sample_invoice: Invoice, tmp_path: Path) -> None:
    pdf_path = render_invoice_pdf(sample_invoice, tmp_path / "invoice.pdf")

    assert pdf_path.is_file()
    with pymupdf.open(pdf_path) as doc:
        assert doc.is_pdf
        assert doc.page_count == 1


def test_render_creates_missing_parent_folders(sample_invoice: Invoice, tmp_path: Path) -> None:
    pdf_path = render_invoice_pdf(sample_invoice, tmp_path / "nested" / "dir" / "invoice.pdf")
    assert pdf_path.is_file()


def test_rendering_is_byte_identical(sample_invoice: Invoice) -> None:
    # Same invoice -> same bytes -> same SHA-256, so re-generated files are recognised
    # as already ingested instead of being processed again.
    assert render_invoice_pdf_bytes(sample_invoice) == render_invoice_pdf_bytes(sample_invoice)


def test_a_company_keeps_its_address_and_vat_id_across_invoices() -> None:
    # Real suppliers have one VAT ID; reports group suppliers by it.
    parties: dict[str, set] = {}
    for inv in generate_invoices(40, seed=7):
        for party in (inv.supplier, inv.buyer):
            parties.setdefault(party.name, set()).add(party)

    assert all(len(variants) == 1 for variants in parties.values())
    vat_ids = [next(iter(variants)).vat_id for variants in parties.values()]
    assert len(set(vat_ids)) == len(vat_ids)  # and no two companies share one
