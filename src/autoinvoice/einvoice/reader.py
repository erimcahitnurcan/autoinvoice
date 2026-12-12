"""Read structured e-invoices (EN 16931: XRechnung, ZUGFeRD / Factur-X) into fields.

Both EN 16931 syntaxes are supported: OASIS UBL 2.1 and UN/CEFACT CII. The XML
comes from outside, so it is parsed with ``defusedxml``: documents with a DTD
(and therefore any entity tricks) are rejected before anything is resolved.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from xml.etree.ElementTree import Element, ParseError

import defusedxml
from defusedxml.ElementTree import fromstring

from autoinvoice.extraction.errors import ExtractionError
from autoinvoice.parsing import InvoiceFields
from autoinvoice.validation.vat_id import normalize_vat_id

UBL_INVOICE_NS = "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
UBL_CREDIT_NOTE_NS = "urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2"
CII_NS = "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"

_NS = {
    "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
    "rsm": CII_NS,
    "ram": "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100",
    "udt": "urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100",
}

# UNTDID 1001 document type codes that mean "credit note" (money coming back).
CREDIT_NOTE_TYPE_CODES = frozenset(
    {"81", "83", "261", "262", "296", "308", "381", "396", "420", "458", "532"}
)
# Factur-X profiles that are not EN 16931 invoices (and no e-invoice in Germany).
_GUIDELINE = "ram:GuidelineSpecifiedDocumentContextParameter"
_INSUFFICIENT_PROFILES = {"basicwl": "BASIC WL", "minimum": "MINIMUM"}


class EInvoiceSyntax(StrEnum):
    UBL = "ubl"
    CII = "cii"


class EInvoiceError(ExtractionError):
    """The XML is not a readable EN 16931 invoice."""


class CreditNoteError(EInvoiceError):
    """The document is a credit note, which this project does not process."""

    def __init__(self, message: str = "credit notes are not supported") -> None:
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class EInvoice:
    syntax: EInvoiceSyntax
    fields: InvoiceFields


def read_e_invoice(xml: bytes) -> EInvoice:
    """Read the invoice fields from XRechnung / Factur-X XML.

    Raises:
        CreditNoteError: the document is a credit note.
        EInvoiceError: not well-formed, has a DTD, or is not an EN 16931 invoice.
    """
    root = _parse(xml)
    if root.tag == f"{{{UBL_INVOICE_NS}}}Invoice":
        _reject_credit_note(_text(root, "cbc:InvoiceTypeCode"))
        return EInvoice(EInvoiceSyntax.UBL, _ubl_fields(root))
    if root.tag == f"{{{UBL_CREDIT_NOTE_NS}}}CreditNote":
        raise CreditNoteError()
    if root.tag == f"{{{CII_NS}}}CrossIndustryInvoice":
        _reject_credit_note(_text(root, "rsm:ExchangedDocument/ram:TypeCode"))
        _reject_insufficient_profile(root)
        return EInvoice(EInvoiceSyntax.CII, _cii_fields(root))
    raise EInvoiceError(f"not an XRechnung / Factur-X invoice (root element {root.tag})")


def _parse(xml: bytes) -> Element:
    try:
        return fromstring(xml, forbid_dtd=True)
    # LookupError: the XML declares an encoding Python does not know.
    except (defusedxml.DefusedXmlException, ParseError, ValueError, LookupError) as exc:
        raise EInvoiceError(f"unreadable XML: {type(exc).__name__}: {exc}") from exc


def _reject_credit_note(type_code: str | None) -> None:
    if type_code in CREDIT_NOTE_TYPE_CODES:
        raise CreditNoteError()


def _reject_insufficient_profile(root: Element) -> None:
    guideline = (
        _text(
            root,
            f"rsm:ExchangedDocumentContext/{_GUIDELINE}/ram:ID",
        )
        or ""
    ).lower()
    for marker, name in _INSUFFICIENT_PROFILES.items():
        if marker in guideline:
            raise EInvoiceError(f"Factur-X profile {name} is not a full EN 16931 invoice")


def _ubl_fields(root: Element) -> InvoiceFields:
    currency = _text(root, "cbc:DocumentCurrencyCode")
    party = "cac:AccountingSupplierParty/cac:Party"
    tax_total = _in_currency(root.findall("cac:TaxTotal", _NS), "cbc:TaxAmount", currency)
    vat_ids = [
        scheme.findtext("cbc:CompanyID", namespaces=_NS)
        for scheme in root.findall(f"{party}/cac:PartyTaxScheme", _NS)
        if (scheme.findtext("cac:TaxScheme/cbc:ID", namespaces=_NS) or "").strip() == "VAT"
    ]
    rates = (
        [e.text for e in tax_total.findall("cac:TaxSubtotal/cac:TaxCategory/cbc:Percent", _NS)]
        if tax_total is not None
        else []
    )
    totals = "cac:LegalMonetaryTotal"
    return InvoiceFields(
        invoice_number=_text(root, "cbc:ID"),
        invoice_date=_convert(_text(root, "cbc:IssueDate"), date.fromisoformat),
        due_date=_convert(_text(root, "cbc:DueDate"), date.fromisoformat),
        supplier_name=_text(root, f"{party}/cac:PartyLegalEntity/cbc:RegistrationName"),
        supplier_vat_id=_vat_id(vat_ids),
        net_total=_amount(_text(root, f"{totals}/cbc:TaxExclusiveAmount")),
        vat_rate=_single_rate(rates),
        vat_amount=(_amount(_text(tax_total, "cbc:TaxAmount")) if tax_total is not None else None),
        gross_total=_amount(_text(root, f"{totals}/cbc:TaxInclusiveAmount")),
        currency=currency,
    )


def _cii_fields(root: Element) -> InvoiceFields:
    trade = "rsm:SupplyChainTradeTransaction"
    seller = f"{trade}/ram:ApplicableHeaderTradeAgreement/ram:SellerTradeParty"
    settlement = f"{trade}/ram:ApplicableHeaderTradeSettlement"
    sums = f"{settlement}/ram:SpecifiedTradeSettlementHeaderMonetarySummation"
    currency = _text(root, f"{settlement}/ram:InvoiceCurrencyCode")
    vat_ids = [
        e.text
        for e in root.findall(f"{seller}/ram:SpecifiedTaxRegistration/ram:ID", _NS)
        if e.get("schemeID") == "VA"
    ]
    rate_path = f"{settlement}/ram:ApplicableTradeTax/ram:RateApplicablePercent"
    rates = [e.text for e in root.findall(rate_path, _NS)]
    vat_total = _in_currency(root.findall(f"{sums}/ram:TaxTotalAmount", _NS), None, currency)
    due = f"{settlement}/ram:SpecifiedTradePaymentTerms/ram:DueDateDateTime/udt:DateTimeString"
    return InvoiceFields(
        invoice_number=_text(root, "rsm:ExchangedDocument/ram:ID"),
        invoice_date=_convert(
            _text(root, "rsm:ExchangedDocument/ram:IssueDateTime/udt:DateTimeString"), _date_102
        ),
        due_date=_convert(_text(root, due), _date_102),
        supplier_name=_text(root, f"{seller}/ram:Name"),
        supplier_vat_id=_vat_id(vat_ids),
        net_total=_amount(_text(root, f"{sums}/ram:TaxBasisTotalAmount")),
        vat_rate=_single_rate(rates),
        vat_amount=_amount(vat_total.text) if vat_total is not None else None,
        gross_total=_amount(_text(root, f"{sums}/ram:GrandTotalAmount")),
        currency=currency,
    )


def _text(element: Element, path: str) -> str | None:
    value = element.findtext(path, namespaces=_NS)
    return value.strip() or None if value is not None else None


def _in_currency(
    elements: Iterable[Element], amount_path: str | None, currency: str | None
) -> Element | None:
    """The element whose amount is in the document currency (or the only candidate)."""
    candidates = list(elements)
    for element in candidates:
        amount = element.find(amount_path, _NS) if amount_path else element
        if amount is not None and amount.get("currencyID") == currency:
            return element
    if len(candidates) == 1:
        amount = candidates[0].find(amount_path, _NS) if amount_path else candidates[0]
        if amount is not None and amount.get("currencyID") is None:
            return candidates[0]
    return None


def _convert[T](value: str | None, parse: Callable[[str], T]) -> T | None:
    if value is None:
        return None
    try:
        return parse(value)
    except (ValueError, ArithmeticError):
        return None


def _date_102(value: str) -> date:
    return datetime.strptime(value, "%Y%m%d").date()


def _amount(value: str | None) -> Decimal | None:
    amount = _convert(value, Decimal)
    return amount if amount is not None and amount.is_finite() else None


def _single_rate(values: list[str | None]) -> Decimal | None:
    rates = {_amount(v.strip() if v else None) for v in values}
    if len(rates) != 1 or None in rates:
        return None
    (rate,) = rates
    return rate / 100


def _vat_id(values: list[str | None]) -> str | None:
    for value in values:
        if value and value.strip():
            return normalize_vat_id(value)
    return None
