"""Synthetic e-invoices: XRechnung (UBL, CII) XML and ZUGFeRD / Factur-X PDFs.

For tests and the demo only. The XML carries the EN 16931 header fields this
project reads plus one line per item; the ZUGFeRD PDF is the normal synthetic PDF
with the CII XML attached as ``factur-x.xml`` (it is not a PDF/A-3 file).
"""

from decimal import Decimal
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement, register_namespace, tostring

import pymupdf

from autoinvoice.models import Invoice
from autoinvoice.synthetic.pdf_renderer import render_invoice_pdf_bytes

_UBL = "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
_CAC = "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
_CBC = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
_RSM = "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
_RAM = "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
_UDT = "urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100"
XRECHNUNG_CUSTOMIZATION = "urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0"
EN16931_GUIDELINE = "urn:cen.eu:en16931:2017"

for _prefix, _uri in {"cac": _CAC, "cbc": _CBC, "rsm": _RSM, "ram": _RAM, "udt": _UDT}.items():
    register_namespace(_prefix, _uri)


def render_ubl_xml(invoice: Invoice) -> bytes:
    """The invoice as XRechnung in UBL 2.1 syntax."""
    root = Element(f"{{{_UBL}}}Invoice")
    cur = invoice.currency
    _ubl(root, "CustomizationID", XRECHNUNG_CUSTOMIZATION)
    _ubl(root, "ID", invoice.invoice_number)
    _ubl(root, "IssueDate", invoice.invoice_date.isoformat())
    _ubl(root, "DueDate", invoice.due_date.isoformat())
    _ubl(root, "InvoiceTypeCode", "380")
    _ubl(root, "DocumentCurrencyCode", cur)
    for tag, party in (
        ("AccountingSupplierParty", invoice.supplier),
        ("AccountingCustomerParty", invoice.buyer),
    ):
        node = _ubl(_ubl(root, tag, aggregate=True), "Party", aggregate=True)
        address = _ubl(node, "PostalAddress", aggregate=True)
        _ubl(address, "StreetName", party.street)
        _ubl(address, "CityName", party.city)
        _ubl(address, "PostalZone", party.postal_code)
        _ubl(_ubl(address, "Country", aggregate=True), "IdentificationCode", "DE")
        scheme = _ubl(node, "PartyTaxScheme", aggregate=True)
        _ubl(scheme, "CompanyID", party.vat_id)
        _ubl(_ubl(scheme, "TaxScheme", aggregate=True), "ID", "VAT")
        _ubl(_ubl(node, "PartyLegalEntity", aggregate=True), "RegistrationName", party.name)
    tax_total = _ubl(root, "TaxTotal", aggregate=True)
    _ubl(tax_total, "TaxAmount", _money(invoice.vat_amount), currency=cur)
    subtotal = _ubl(tax_total, "TaxSubtotal", aggregate=True)
    _ubl(subtotal, "TaxableAmount", _money(invoice.net_total), currency=cur)
    _ubl(subtotal, "TaxAmount", _money(invoice.vat_amount), currency=cur)
    category = _ubl(subtotal, "TaxCategory", aggregate=True)
    _ubl(category, "ID", "S")
    _ubl(category, "Percent", _percent(invoice.vat_rate))
    _ubl(_ubl(category, "TaxScheme", aggregate=True), "ID", "VAT")
    totals = _ubl(root, "LegalMonetaryTotal", aggregate=True)
    _ubl(totals, "LineExtensionAmount", _money(invoice.net_total), currency=cur)
    _ubl(totals, "TaxExclusiveAmount", _money(invoice.net_total), currency=cur)
    _ubl(totals, "TaxInclusiveAmount", _money(invoice.gross_total), currency=cur)
    _ubl(totals, "PayableAmount", _money(invoice.gross_total), currency=cur)
    for number, item in enumerate(invoice.items, start=1):
        line = _ubl(root, "InvoiceLine", aggregate=True)
        _ubl(line, "ID", str(number))
        quantity = _ubl(line, "InvoicedQuantity", str(item.quantity))
        quantity.set("unitCode", "C62")
        _ubl(line, "LineExtensionAmount", _money(item.total), currency=cur)
        _ubl(_ubl(line, "Item", aggregate=True), "Name", item.description)
        _ubl(
            _ubl(line, "Price", aggregate=True),
            "PriceAmount",
            _money(item.unit_price),
            currency=cur,
        )
    return _serialise(root)


def render_cii_xml(invoice: Invoice) -> bytes:
    """The invoice as XRechnung / Factur-X EN 16931 in UN/CEFACT CII syntax."""
    root = Element(f"{{{_RSM}}}CrossIndustryInvoice")
    context = SubElement(root, f"{{{_RSM}}}ExchangedDocumentContext")
    _ram(_ram(context, "GuidelineSpecifiedDocumentContextParameter"), "ID", EN16931_GUIDELINE)
    document = SubElement(root, f"{{{_RSM}}}ExchangedDocument")
    _ram(document, "ID", invoice.invoice_number)
    _ram(document, "TypeCode", "380")
    _date(_ram(document, "IssueDateTime"), invoice)
    trade = SubElement(root, f"{{{_RSM}}}SupplyChainTradeTransaction")
    for number, item in enumerate(invoice.items, start=1):
        line = _ram(trade, "IncludedSupplyChainTradeLineItem")
        _ram(_ram(line, "AssociatedDocumentLineDocument"), "LineID", str(number))
        _ram(_ram(line, "SpecifiedTradeProduct"), "Name", item.description)
        agreement = _ram(line, "SpecifiedLineTradeAgreement")
        _ram(_ram(agreement, "NetPriceProductTradePrice"), "ChargeAmount", _money(item.unit_price))
        quantity = _ram(
            _ram(line, "SpecifiedLineTradeDelivery"), "BilledQuantity", str(item.quantity)
        )
        quantity.set("unitCode", "C62")
        settlement = _ram(line, "SpecifiedLineTradeSettlement")
        tax = _ram(settlement, "ApplicableTradeTax")
        _ram(tax, "TypeCode", "VAT")
        _ram(tax, "CategoryCode", "S")
        _ram(tax, "RateApplicablePercent", _percent(invoice.vat_rate))
        summation = _ram(settlement, "SpecifiedTradeSettlementLineMonetarySummation")
        _ram(summation, "LineTotalAmount", _money(item.total))
    agreement = _ram(trade, "ApplicableHeaderTradeAgreement")
    for tag, party in (("SellerTradeParty", invoice.supplier), ("BuyerTradeParty", invoice.buyer)):
        node = _ram(agreement, tag)
        _ram(node, "Name", party.name)
        address = _ram(node, "PostalTradeAddress")
        _ram(address, "PostcodeCode", party.postal_code)
        _ram(address, "LineOne", party.street)
        _ram(address, "CityName", party.city)
        _ram(address, "CountryID", "DE")
        _ram(_ram(node, "SpecifiedTaxRegistration"), "ID", party.vat_id).set("schemeID", "VA")
    _ram(trade, "ApplicableHeaderTradeDelivery")
    settlement = _ram(trade, "ApplicableHeaderTradeSettlement")
    _ram(settlement, "InvoiceCurrencyCode", invoice.currency)
    tax = _ram(settlement, "ApplicableTradeTax")
    _ram(tax, "CalculatedAmount", _money(invoice.vat_amount))
    _ram(tax, "TypeCode", "VAT")
    _ram(tax, "BasisAmount", _money(invoice.net_total))
    _ram(tax, "CategoryCode", "S")
    _ram(tax, "RateApplicablePercent", _percent(invoice.vat_rate))
    _date(
        _ram(_ram(settlement, "SpecifiedTradePaymentTerms"), "DueDateDateTime"), invoice, due=True
    )
    sums = _ram(settlement, "SpecifiedTradeSettlementHeaderMonetarySummation")
    _ram(sums, "LineTotalAmount", _money(invoice.net_total))
    _ram(sums, "TaxBasisTotalAmount", _money(invoice.net_total))
    _ram(sums, "TaxTotalAmount", _money(invoice.vat_amount)).set("currencyID", invoice.currency)
    _ram(sums, "GrandTotalAmount", _money(invoice.gross_total))
    _ram(sums, "DuePayableAmount", _money(invoice.gross_total))
    return _serialise(root)


def render_zugferd_pdf(invoice: Invoice, path: str | Path) -> Path:
    """The normal synthetic PDF with the CII XML embedded as ``factur-x.xml``."""
    path = Path(path)
    with pymupdf.open("pdf", render_invoice_pdf_bytes(invoice)) as doc:
        doc.embfile_add(
            "factur-x.xml",
            render_cii_xml(invoice),
            filename="factur-x.xml",
            desc="Factur-X / ZUGFeRD invoice data",
        )
        # MuPDF stamps the attachment with the current time; use the invoice date so
        # the same invoice always gives the same bytes (reproducible demo set).
        stamp = f"(D:{invoice.invoice_date:%Y%m%d}000000Z)"
        for xref in range(1, doc.xref_length()):
            if doc.xref_get_key(xref, "Type") == ("name", "/EmbeddedFile"):
                doc.xref_set_key(xref, "Params/CreationDate", stamp)
                doc.xref_set_key(xref, "Params/ModDate", stamp)
        path.write_bytes(doc.tobytes(garbage=3, deflate=True, no_new_id=True))
    return path


def _ubl(
    parent: Element,
    tag: str,
    text: str | None = None,
    *,
    aggregate: bool = False,
    currency: str | None = None,
) -> Element:
    element = SubElement(parent, f"{{{_CAC if aggregate else _CBC}}}{tag}")
    if text is not None:
        element.text = text
    if currency is not None:
        element.set("currencyID", currency)
    return element


def _ram(parent: Element, tag: str, text: str | None = None) -> Element:
    element = SubElement(parent, f"{{{_RAM}}}{tag}")
    if text is not None:
        element.text = text
    return element


def _date(parent: Element, invoice: Invoice, *, due: bool = False) -> None:
    value = invoice.due_date if due else invoice.invoice_date
    stamp = SubElement(parent, f"{{{_UDT}}}DateTimeString")
    stamp.set("format", "102")
    stamp.text = value.strftime("%Y%m%d")


def _money(amount: Decimal) -> str:
    return f"{amount:.2f}"


def _percent(rate: Decimal) -> str:
    return f"{rate * 100:.2f}"


def _serialise(root: Element) -> bytes:
    return tostring(root, encoding="utf-8", xml_declaration=True)
