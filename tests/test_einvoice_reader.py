"""Tests for reading XRechnung / Factur-X XML into invoice fields."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from autoinvoice.einvoice import (
    CreditNoteError,
    EInvoiceError,
    EInvoiceSyntax,
    read_e_invoice,
)
from autoinvoice.extraction.errors import ExtractionError
from autoinvoice.parsing import InvoiceFields
from tests.einvoice_fixtures import CII_INVOICE, UBL_INVOICE, variant

EXPECTED = InvoiceFields(
    invoice_number="RE-2026-0042",
    invoice_date=date(2026, 12, 1),
    due_date=date(2026, 12, 15),
    supplier_name="Muster Bürobedarf GmbH",
    supplier_vat_id="DE136695976",
    net_total=Decimal("100.00"),
    vat_rate=Decimal("0.19"),
    vat_amount=Decimal("19.00"),
    gross_total=Decimal("119.00"),
    currency="EUR",
)


@pytest.mark.parametrize(
    ("xml", "syntax"), [(UBL_INVOICE, EInvoiceSyntax.UBL), (CII_INVOICE, EInvoiceSyntax.CII)]
)
def test_reads_every_field(xml: str, syntax: EInvoiceSyntax) -> None:
    result = read_e_invoice(xml.encode("utf-8"))

    assert result.syntax is syntax
    assert result.fields == EXPECTED


def test_errors_are_extraction_errors() -> None:
    assert issubclass(EInvoiceError, ExtractionError)
    assert issubclass(CreditNoteError, EInvoiceError)


@pytest.mark.parametrize(
    ("xml", "old", "new", "field"),
    [
        (UBL_INVOICE, "2026-12-01", "2026-13-01", "invoice_date"),
        (CII_INVOICE, ">20261201<", ">20261301<", "invoice_date"),
        (
            UBL_INVOICE,
            'InclusiveAmount currencyID="EUR">119.00<',
            'InclusiveAmount currencyID="EUR">abc<',
            "gross_total",
        ),
        (CII_INVOICE, "<ram:GrandTotalAmount>119.00", "<ram:GrandTotalAmount>abc", "gross_total"),
        (UBL_INVOICE, "<cbc:Percent>19<", "<cbc:Percent>x<", "vat_rate"),
    ],
)
def test_unreadable_values_become_none(xml: str, old: str, new: str, field: str) -> None:
    fields = read_e_invoice(variant(xml, old, new)).fields

    assert getattr(fields, field) is None
    assert fields.invoice_number == "RE-2026-0042"


@pytest.mark.parametrize(
    ("xml", "element"),
    [
        (UBL_INVOICE, "<cbc:DueDate>2026-12-15</cbc:DueDate>"),
        (
            CII_INVOICE,
            '<ram:DueDateDateTime><udt:DateTimeString format="102">20261215'
            "</udt:DateTimeString></ram:DueDateDateTime>",
        ),
    ],
)
def test_missing_elements_become_none(xml: str, element: str) -> None:
    assert read_e_invoice(variant(xml, element, "")).fields.due_date is None


def test_several_vat_rates_give_no_rate() -> None:
    ubl_second = """<cac:TaxSubtotal>
      <cbc:TaxAmount currencyID="EUR">0.70</cbc:TaxAmount>
      <cac:TaxCategory><cbc:ID>AA</cbc:ID><cbc:Percent>7</cbc:Percent>
      <cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme></cac:TaxCategory>
    </cac:TaxSubtotal>
  </cac:TaxTotal>"""
    cii_second = """</ram:ApplicableTradeTax>
      <ram:ApplicableTradeTax><ram:CalculatedAmount>0.70</ram:CalculatedAmount>
      <ram:TypeCode>VAT</ram:TypeCode><ram:CategoryCode>AA</ram:CategoryCode>
      <ram:RateApplicablePercent>7</ram:RateApplicablePercent></ram:ApplicableTradeTax>"""

    ubl = read_e_invoice(variant(UBL_INVOICE, "</cac:TaxTotal>", ubl_second))
    cii = read_e_invoice(variant(CII_INVOICE, "</ram:ApplicableTradeTax>", cii_second))

    assert ubl.fields.vat_rate is None
    assert cii.fields.vat_rate is None


def test_same_rate_twice_is_still_one_rate() -> None:
    cii_second = """</ram:ApplicableTradeTax>
      <ram:ApplicableTradeTax><ram:CalculatedAmount>1.90</ram:CalculatedAmount>
      <ram:TypeCode>VAT</ram:TypeCode><ram:CategoryCode>S</ram:CategoryCode>
      <ram:RateApplicablePercent>19.00</ram:RateApplicablePercent></ram:ApplicableTradeTax>"""

    cii = read_e_invoice(variant(CII_INVOICE, "</ram:ApplicableTradeTax>", cii_second))

    assert cii.fields.vat_rate == Decimal("0.19")


def test_ubl_uses_document_currency_tax_total() -> None:
    foreign = (
        '<cac:TaxTotal><cbc:TaxAmount currencyID="USD">22.00</cbc:TaxAmount></cac:TaxTotal>\n'
        "  <cac:TaxTotal>"
    )

    fields = read_e_invoice(variant(UBL_INVOICE, "<cac:TaxTotal>", foreign)).fields

    assert fields.vat_amount == Decimal("19.00")
    assert fields.vat_rate == Decimal("0.19")


def test_vat_id_needs_vat_scheme() -> None:
    ubl = variant(
        UBL_INVOICE,
        "<cac:TaxScheme><cbc:ID>VAT</cbc:ID></cac:TaxScheme>\n      </cac:PartyTaxScheme>",
        "<cac:TaxScheme><cbc:ID>FC</cbc:ID></cac:TaxScheme>\n      </cac:PartyTaxScheme>",
    )
    cii = variant(CII_INVOICE, 'schemeID="VA"', 'schemeID="FC"')

    assert read_e_invoice(ubl).fields.supplier_vat_id is None
    assert read_e_invoice(cii).fields.supplier_vat_id is None


def test_vat_id_is_normalised() -> None:
    cii = variant(CII_INVOICE, ">DE136695976<", ">de 136 695 976<")

    assert read_e_invoice(cii).fields.supplier_vat_id == "DE136695976"


@pytest.mark.parametrize("code", ["381", "396", "261"])
def test_credit_note_type_codes_rejected(code: str) -> None:
    ubl = variant(UBL_INVOICE, "<cbc:InvoiceTypeCode>380<", f"<cbc:InvoiceTypeCode>{code}<")
    cii = variant(CII_INVOICE, "<ram:TypeCode>380<", f"<ram:TypeCode>{code}<")

    for xml in (ubl, cii):
        with pytest.raises(CreditNoteError, match="credit notes are not supported"):
            read_e_invoice(xml)


def test_ubl_credit_note_root_rejected() -> None:
    xml = (
        b'<CreditNote xmlns="urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2">'
        b"</CreditNote>"
    )

    with pytest.raises(CreditNoteError):
        read_e_invoice(xml)


@pytest.mark.parametrize(
    ("guideline", "profile"),
    [("urn:factur-x.eu:1p0:minimum", "MINIMUM"), ("urn:factur-x.eu:1p0:basicwl", "BASIC WL")],
)
def test_minimum_profiles_rejected(guideline: str, profile: str) -> None:
    xml = variant(CII_INVOICE, "urn:cen.eu:en16931:2017", guideline)

    with pytest.raises(EInvoiceError, match=profile) as caught:
        read_e_invoice(xml)
    assert not isinstance(caught.value, CreditNoteError)


def test_dtd_is_rejected() -> None:
    xml = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>'

    with pytest.raises(EInvoiceError):
        read_e_invoice(xml)


def test_billion_laughs_is_rejected() -> None:
    entities = "".join(f'<!ENTITY l{i} "&l{i - 1};&l{i - 1};">' for i in range(1, 30))
    xml = f'<!DOCTYPE x [<!ENTITY l0 "lol">{entities}]><x>&l29;</x>'.encode()

    with pytest.raises(EInvoiceError):
        read_e_invoice(xml)


def test_external_entity_is_rejected(tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP-SECRET", encoding="utf-8")
    xml = variant(
        UBL_INVOICE,
        "<Invoice ",
        f'<!DOCTYPE Invoice [<!ENTITY s SYSTEM "{secret.as_uri()}">]>\n<Invoice ',
    ).replace(b">RE-2026-0042<", b">&s;<")

    with pytest.raises(EInvoiceError) as caught:
        read_e_invoice(xml)
    assert "TOP-SECRET" not in str(caught.value)


@pytest.mark.parametrize(
    "xml",
    [
        b"<Invoice",
        b"",
        b"<html/>",
        b'<CrossIndustryDocument xmlns="urn:ferd:CrossIndustryDocument:invoice:1p0"/>',
    ],
)
def test_not_an_invoice(xml: bytes) -> None:
    with pytest.raises(EInvoiceError):
        read_e_invoice(xml)


def test_unknown_encoding_is_rejected() -> None:
    # Review finding: expat raises LookupError for an unknown encoding name.
    with pytest.raises(EInvoiceError):
        read_e_invoice(b'<?xml version="1.0" encoding="bogus"?><Invoice/>')
