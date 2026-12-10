"""Tests for parsing invoice fields from extracted text."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from autoinvoice.extraction import extract_pdf_text
from autoinvoice.extraction.ocr import ocr_image_file
from autoinvoice.models import Invoice
from autoinvoice.parsing import InvoiceFields, parse_invoice_fields
from autoinvoice.synthetic import generate_invoices, render_invoice_pdf, render_scanned_invoice

# Real OCR output of a noisy synthetic scan (Phase 3), including its typical errors:
# lost umlauts, stray punctuation and a dash between label and amount.
NOISY_OCR_TEXT = """\
. Alpenblick Industriebedarf KG - Am Probehof 80 - 80331 Miinchen . :
Rheinwerk Komponenten GmbH ; Oe
Rechnung : 7
Rechnungsnummer: RE-2026-00001 ,
Rechnungsdatum: 28.09.2026 ae
Falligkeitsdatum: 12.10.2026 ; .
: Pos. Beschreibung , Menge Einzelpreis Gesamt
, 1. Kopierpapier A4, 500 Blatt 9 4,89 EUR 44,01 EUR
a ; Nettobetrag: ; 2.561,95 EUR ;
: zzgl. USt. 19 %: 486,77 EUR
; ; . Gesamtbetrag: - 3.048,72 EUR
+ USt-IdNr.: DE869879730 :
"""


def _assert_matches(fields: InvoiceFields, invoice: Invoice) -> None:
    assert fields.invoice_number == invoice.invoice_number
    assert fields.invoice_date == invoice.invoice_date
    assert fields.due_date == invoice.due_date
    assert fields.supplier_vat_id == invoice.supplier.vat_id
    assert fields.net_total == invoice.net_total
    assert fields.vat_rate == invoice.vat_rate
    assert fields.vat_amount == invoice.vat_amount
    assert fields.gross_total == invoice.gross_total


def test_parses_digital_pdf_text(sample_invoice: Invoice, tmp_path: Path) -> None:
    text = extract_pdf_text(render_invoice_pdf(sample_invoice, tmp_path / "i.pdf")).text

    fields = parse_invoice_fields(text)

    _assert_matches(fields, sample_invoice)
    assert fields.supplier_name == "Nordlicht Bürotechnik GmbH"
    assert fields.currency == "EUR"
    assert fields.missing_fields() == ()


def test_parses_noisy_ocr_text() -> None:
    fields = parse_invoice_fields(NOISY_OCR_TEXT)

    assert fields.invoice_number == "RE-2026-00001"
    assert fields.invoice_date == date(2026, 9, 28)
    assert fields.due_date == date(2026, 10, 12)  # despite "Falligkeitsdatum"
    assert fields.supplier_vat_id == "DE869879730"
    assert fields.net_total == Decimal("2561.95")
    assert fields.vat_rate == Decimal("0.19")
    assert fields.vat_amount == Decimal("486.77")
    assert fields.gross_total == Decimal("3048.72")  # the "-" is noise, not a minus sign
    assert fields.supplier_name == "Alpenblick Industriebedarf KG"


def test_parses_common_label_synonyms() -> None:
    text = """
    Muster Handels GmbH · Weg 1 · 10115 Berlin
    Rechnungs-Nr.: 2026/0815
    Datum der Rechnung
    Rechnungsdatum 15.12.2026
    Zahlbar bis 14.01.2027
    Summe netto 100,00 €
    MwSt. 7 % 7,00 €
    Rechnungsbetrag 107,00 €
    UStIdNr DE 136 695 976
    """

    fields = parse_invoice_fields(text)

    assert fields.invoice_number == "2026/0815"
    assert fields.invoice_date == date(2026, 12, 15)
    assert fields.due_date == date(2027, 1, 14)
    assert fields.net_total == Decimal("100.00")
    assert fields.vat_rate == Decimal("0.07")
    assert fields.vat_amount == Decimal("7.00")
    assert fields.gross_total == Decimal("107.00")
    assert fields.currency == "EUR"
    assert fields.supplier_vat_id == "DE136695976"


def test_missing_fields_are_none_and_listed() -> None:
    fields = parse_invoice_fields("Rechnungsnummer: RE-1\nGesamtbetrag: 10,00 EUR")

    assert fields.invoice_number == "RE-1"
    assert fields.gross_total == Decimal("10.00")
    assert fields.invoice_date is None
    assert fields.net_total is None
    assert "invoice_date" in fields.missing_fields()
    assert "invoice_number" not in fields.missing_fields()


def test_invalid_date_is_treated_as_missing() -> None:
    fields = parse_invoice_fields("Rechnungsdatum: 31.02.2026")
    assert fields.invoice_date is None


def test_empty_text_gives_empty_fields() -> None:
    fields = parse_invoice_fields("")
    assert fields == InvoiceFields()


def test_round_trip_for_many_generated_invoices(tmp_path: Path) -> None:
    for invoice in generate_invoices(30, seed=99, reference_date=date(2026, 12, 1)):
        pdf = render_invoice_pdf(invoice, tmp_path / f"{invoice.invoice_number}.pdf")
        fields = parse_invoice_fields(extract_pdf_text(pdf).text)
        _assert_matches(fields, invoice)
        assert fields.supplier_name == invoice.supplier.name


@pytest.mark.ocr
def test_round_trip_through_ocr(tmp_path: Path) -> None:
    for invoice in generate_invoices(3, seed=5, reference_date=date(2026, 12, 1)):
        scan = render_scanned_invoice(invoice, tmp_path / f"{invoice.invoice_number}.png")
        fields = parse_invoice_fields(ocr_image_file(scan)[0])
        _assert_matches(fields, invoice)
