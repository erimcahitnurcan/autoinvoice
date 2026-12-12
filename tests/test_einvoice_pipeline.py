"""E-invoices in the processing pipeline: routing, fallback and failures."""

from datetime import UTC, date, datetime
from pathlib import Path

import pymupdf
import pytest

from autoinvoice.models import Invoice
from autoinvoice.pipeline import ProcessingStatus, process_document
from autoinvoice.synthetic.einvoice import render_cii_xml, render_ubl_xml, render_zugferd_pdf
from autoinvoice.synthetic.pdf_renderer import render_invoice_pdf_bytes
from autoinvoice.validation import IssueCode, Severity
from autoinvoice.validation.vies import ViesResult, ViesStatus, split_vat_id
from tests.einvoice_fixtures import CII_INVOICE, variant

TODAY = date(2026, 12, 20)


def _codes(processed) -> dict[IssueCode, Severity]:
    return {issue.code: issue.severity for issue in processed.validation.issues}


def _pdf_with(invoice: Invoice, path: Path, attachment: bytes) -> Path:
    with pymupdf.open("pdf", render_invoice_pdf_bytes(invoice)) as doc:
        doc.embfile_add("factur-x.xml", attachment, filename="factur-x.xml")
        doc.save(path, deflate=True)
    return path


def test_xrechnung_ubl_is_valid(sample_invoice: Invoice, tmp_path: Path) -> None:
    path = tmp_path / "a.xml"
    path.write_bytes(render_ubl_xml(sample_invoice))

    processed = process_document(path, today=TODAY)

    assert processed.status is ProcessingStatus.VALID
    assert processed.method == "xrechnung_ubl"
    assert processed.fields.gross_total == sample_invoice.gross_total
    assert sample_invoice.invoice_number in processed.text


def test_xrechnung_cii_is_valid(sample_invoice: Invoice, tmp_path: Path) -> None:
    path = tmp_path / "a.xml"
    path.write_bytes(render_cii_xml(sample_invoice))

    processed = process_document(path, today=TODAY)

    assert processed.status is ProcessingStatus.VALID
    assert processed.method == "xrechnung_cii"


def test_zugferd_uses_the_xml(sample_invoice: Invoice, tmp_path: Path) -> None:
    from dataclasses import replace
    from decimal import Decimal

    # The printed PDF says one thing, the embedded XML another: the XML wins.
    printed = render_zugferd_pdf(sample_invoice, tmp_path / "printed.pdf")
    changed = replace(sample_invoice, vat_rate=Decimal("0.07"))
    pdf = _pdf_with(sample_invoice, tmp_path / "z.pdf", render_cii_xml(changed))
    assert printed.exists()

    processed = process_document(pdf, today=TODAY)

    assert processed.method == "zugferd"
    assert processed.fields.gross_total == changed.gross_total
    assert processed.status is ProcessingStatus.VALID
    assert sample_invoice.invoice_number in processed.text  # the PDF text layer


def test_broken_embedded_xml_falls_back(sample_invoice: Invoice, tmp_path: Path) -> None:
    pdf = _pdf_with(sample_invoice, tmp_path / "z.pdf", b"<oops")

    processed = process_document(pdf, today=TODAY)

    assert processed.method == "pdf_text"
    assert processed.fields.gross_total == sample_invoice.gross_total
    assert processed.status is ProcessingStatus.NEEDS_REVIEW
    assert _codes(processed)[IssueCode.E_INVOICE_NOT_USED] is Severity.WARNING


def test_minimum_profile_falls_back(sample_invoice: Invoice, tmp_path: Path) -> None:
    minimum = variant(CII_INVOICE, "urn:cen.eu:en16931:2017", "urn:factur-x.eu:1p0:minimum")
    pdf = _pdf_with(sample_invoice, tmp_path / "z.pdf", minimum)

    processed = process_document(pdf, today=TODAY)

    assert processed.method == "pdf_text"
    [warning] = processed.validation.warnings
    assert warning.code is IssueCode.E_INVOICE_NOT_USED
    assert "MINIMUM" in warning.message


def test_embedded_credit_note_fails(sample_invoice: Invoice, tmp_path: Path) -> None:
    credit = variant(CII_INVOICE, "<ram:TypeCode>380<", "<ram:TypeCode>381<")
    pdf = _pdf_with(sample_invoice, tmp_path / "z.pdf", credit)

    processed = process_document(pdf, today=TODAY)

    assert processed.status is ProcessingStatus.FAILED
    assert "credit notes are not supported" in processed.error


@pytest.mark.parametrize(
    "xml", [b"<!DOCTYPE a [<!ENTITY b 'c'>]><a>&b;</a>", b"not xml", b"<html/>"]
)
def test_bad_xml_file_fails(tmp_path: Path, xml: bytes) -> None:
    path = tmp_path / "bad.xml"
    path.write_bytes(xml)

    processed = process_document(path, today=TODAY)

    assert processed.status is ProcessingStatus.FAILED
    assert processed.error


def test_oversized_xml_file_fails(tmp_path: Path) -> None:
    path = tmp_path / "big.xml"
    with path.open("wb") as handle:
        handle.truncate(26 * 1024 * 1024)

    processed = process_document(path, today=TODAY)

    assert processed.status is ProcessingStatus.FAILED


def test_xml_credit_note_fails(tmp_path: Path) -> None:
    path = tmp_path / "credit.xml"
    path.write_bytes(variant(CII_INVOICE, "<ram:TypeCode>380<", "<ram:TypeCode>381<"))

    processed = process_document(path, today=TODAY)

    assert processed.status is ProcessingStatus.FAILED
    assert "credit notes are not supported" in processed.error


def test_tampered_xml_total_is_invalid(tmp_path: Path) -> None:
    path = tmp_path / "t.xml"
    path.write_bytes(
        variant(CII_INVOICE, "<ram:GrandTotalAmount>119.00", "<ram:GrandTotalAmount>219.00")
    )

    processed = process_document(path, today=TODAY)

    assert processed.status is ProcessingStatus.INVALID
    assert IssueCode.TOTAL_MISMATCH in _codes(processed)


def test_vies_runs_for_e_invoices(tmp_path: Path) -> None:
    calls: list[str] = []

    class Checker:
        def check(self, vat_id: str) -> ViesResult:
            calls.append(vat_id)
            country, number = split_vat_id(vat_id)
            return ViesResult(country + number, ViesStatus.REGISTERED, datetime.now(UTC))

    path = tmp_path / "a.xml"
    path.write_bytes(CII_INVOICE.encode("utf-8"))

    processed = process_document(path, today=TODAY, vat_checker=Checker())

    assert calls == ["DE136695976"]
    assert processed.vies.status is ViesStatus.REGISTERED


def test_unknown_encoding_xml_file_fails(tmp_path: Path) -> None:
    path = tmp_path / "bogus.xml"
    path.write_bytes(b'<?xml version="1.0" encoding="bogus"?><Invoice/>')

    processed = process_document(path, today=TODAY)

    assert processed.status is ProcessingStatus.FAILED
