"""Tests for the synthetic XRechnung / ZUGFeRD generators."""

from dataclasses import replace
from pathlib import Path

import pytest

from autoinvoice.einvoice import EInvoiceSyntax, find_embedded_invoice, read_e_invoice
from autoinvoice.extraction import extract_text
from autoinvoice.extraction.document import ExtractionMethod
from autoinvoice.models import Invoice
from autoinvoice.synthetic.einvoice import render_cii_xml, render_ubl_xml, render_zugferd_pdf


def _assert_matches(fields, invoice: Invoice) -> None:
    assert fields.invoice_number == invoice.invoice_number
    assert fields.invoice_date == invoice.invoice_date
    assert fields.due_date == invoice.due_date
    assert fields.supplier_name == invoice.supplier.name
    assert fields.supplier_vat_id == invoice.supplier.vat_id
    assert fields.net_total == invoice.net_total
    assert fields.vat_amount == invoice.vat_amount
    assert fields.gross_total == invoice.gross_total
    assert fields.vat_rate == invoice.vat_rate
    assert fields.currency == "EUR"


@pytest.mark.parametrize(
    ("render", "syntax"),
    [(render_ubl_xml, EInvoiceSyntax.UBL), (render_cii_xml, EInvoiceSyntax.CII)],
)
def test_round_trip(render, syntax: EInvoiceSyntax, sample_invoice: Invoice) -> None:
    xml = render(sample_invoice)

    assert xml.startswith(b"<?xml")
    result = read_e_invoice(xml)
    assert result.syntax is syntax
    _assert_matches(result.fields, sample_invoice)


def test_zugferd_pdf_has_text_and_xml(sample_invoice: Invoice, tmp_path: Path) -> None:
    pdf = render_zugferd_pdf(sample_invoice, tmp_path / "z.pdf")

    extracted = extract_text(pdf)
    assert extracted.method is ExtractionMethod.PDF_TEXT
    assert sample_invoice.invoice_number in extracted.text
    xml = find_embedded_invoice(pdf)
    assert xml is not None
    _assert_matches(read_e_invoice(xml).fields, sample_invoice)


@pytest.mark.parametrize("render", [render_ubl_xml, render_cii_xml])
def test_names_are_escaped(render, sample_invoice: Invoice) -> None:
    supplier = replace(sample_invoice.supplier, name="A & B <GmbH>")

    fields = read_e_invoice(render(replace(sample_invoice, supplier=supplier))).fields

    assert fields.supplier_name == "A & B <GmbH>"


def test_zugferd_pdf_is_reproducible(sample_invoice: Invoice, tmp_path: Path) -> None:
    import time

    first = render_zugferd_pdf(sample_invoice, tmp_path / "a.pdf").read_bytes()
    time.sleep(1.1)  # MuPDF's own timestamps have one-second resolution
    second = render_zugferd_pdf(sample_invoice, tmp_path / "b.pdf").read_bytes()

    assert first == second
