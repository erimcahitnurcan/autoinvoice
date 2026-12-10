"""Extract structured invoice fields from plain text.

Works on both exact PDF text and noisy OCR output. The patterns therefore:

* accept common German label synonyms ("Rechnungs-Nr.", "Zahlbar bis", "MwSt."),
* tolerate lost umlauts ("Falligkeitsdatum") and an OCR-mangled "IdNr" ("ldNr"),
* skip a little junk between a label and its value (": ;", " - ").

Every field is optional: a value that is missing or malformed becomes ``None``.
Deciding whether that is acceptable is the job of the validation rules.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, fields
from datetime import date
from decimal import Decimal

from autoinvoice.parsing.numbers import AMOUNT_PATTERN, DATE_PATTERN, parse_amount_de, parse_date_de
from autoinvoice.validation.vat_id import normalize_vat_id

_FLAGS = re.IGNORECASE
# Non-digit characters between a label and its value, on the same line only: PDF text
# uses wide space runs for right-aligned columns, OCR adds junk such as ": ;" or " - ".
_GAP = r"[^\d\n]{0,40}?"


def _labelled(labels: str, value: str) -> re.Pattern[str]:
    return re.compile(rf"(?:{labels}){_GAP}({value})", _FLAGS)


_INVOICE_NUMBER_RE = re.compile(
    r"(?:Rechnungs-?\s?(?:nummer|nr\.?)|Rechnung\s+Nr\.?|Re\.-?\s?Nr\.?)"
    r"[\s:#.]*([A-Z0-9][A-Z0-9/\-]{1,30})",
    _FLAGS,
)
_INVOICE_DATE_RE = _labelled(r"Rechnungsdatum", DATE_PATTERN)
# "F.?lligkeit": the "ä" may be read as "a" or dropped entirely by OCR.
_DUE_DATE_RE = _labelled(r"F.?lligkeitsdatum|F.?llig\s+am|Zahlbar\s+bis", DATE_PATTERN)
_NET_RE = _labelled(r"Nettobetrag|Summe\s+netto|Netto(?:summe)?|Zwischensumme", AMOUNT_PATTERN)
_GROSS_RE = _labelled(
    r"Gesamtbetrag|Bruttobetrag|Rechnungsbetrag|Gesamtsumme|Endbetrag|Zu\s+zahlen",
    AMOUNT_PATTERN,
)
# "zzgl. USt. 19 %: 486,77" -> rate 19, amount 486,77
_VAT_RE = re.compile(
    r"(?:USt\.?|MwSt\.?|Umsatzsteuer|Mehrwertsteuer)(?!\s*-?\s*[I1l]d)"
    rf"[^\d\n]{{0,6}}(\d{{1,2}}(?:,\d{{1,2}})?)\s*%{_GAP}({AMOUNT_PATTERN})",
    _FLAGS,
)
# "USt-IdNr.: DE 136 695 976"; OCR often reads the "I" as "l" or "1".
_VAT_ID_RE = re.compile(r"USt\.?\s?-?\s?[I1l]d\.?\s?-?\s?Nr\.?[\s:.]*(DE(?:\s?\d){9})", _FLAGS)
_CURRENCY_RE = re.compile(r"\b(EUR|USD|CHF|GBP)\b|(€)")
# Sender line "Name GmbH · Street 1 · 12345 City" (OCR turns "·" into "-").
_SUPPLIER_RE = re.compile(
    r"^[^A-Za-zÄÖÜäöü]*([A-ZÄÖÜ][^\n·•|]*?\b(?:GmbH|AG|KG|UG|OHG|GbR|SE|e\.\s?K\.))"
    r"\s*[·•|\-]\s*\S",
    re.MULTILINE,
)


@dataclass(frozen=True, slots=True)
class InvoiceFields:
    """Fields found in an invoice text; ``None`` means "not found or unreadable"."""

    invoice_number: str | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    supplier_name: str | None = None
    supplier_vat_id: str | None = None
    net_total: Decimal | None = None
    vat_rate: Decimal | None = None
    vat_amount: Decimal | None = None
    gross_total: Decimal | None = None
    currency: str | None = None

    def missing_fields(self) -> tuple[str, ...]:
        return tuple(f.name for f in fields(self) if getattr(self, f.name) is None)


def parse_invoice_fields(text: str) -> InvoiceFields:
    """Parse the fields of a German invoice from extracted text."""
    vat_match = _VAT_RE.search(text)
    return InvoiceFields(
        invoice_number=_first_group(_INVOICE_NUMBER_RE, text, _clean_invoice_number),
        invoice_date=_first_group(_INVOICE_DATE_RE, text, parse_date_de),
        due_date=_first_group(_DUE_DATE_RE, text, parse_date_de),
        supplier_name=_first_group(_SUPPLIER_RE, text, str.strip),
        supplier_vat_id=_first_group(_VAT_ID_RE, text, normalize_vat_id),
        net_total=_first_group(_NET_RE, text, parse_amount_de),
        vat_rate=_safe(lambda: _parse_rate(vat_match.group(1))) if vat_match else None,
        vat_amount=_safe(lambda: parse_amount_de(vat_match.group(2))) if vat_match else None,
        gross_total=_first_group(_GROSS_RE, text, parse_amount_de),
        currency=_parse_currency(text),
    )


def _first_group[T](pattern: re.Pattern[str], text: str, convert: Callable[[str], T]) -> T | None:
    """Convert the first match that converts cleanly; ``None`` if there is none."""
    for match in pattern.finditer(text):
        value = _safe(lambda m=match: convert(m.group(1)))
        if value is not None:
            return value
    return None


def _safe[T](producer: Callable[[], T]) -> T | None:
    try:
        return producer()
    except ValueError:
        return None


def _clean_invoice_number(raw: str) -> str:
    number = raw.strip("-/").upper()
    if not any(char.isdigit() for char in number):
        raise ValueError(f"invoice number without digits: {raw!r}")
    return number


def _parse_rate(raw: str) -> Decimal:
    return Decimal(raw.replace(",", ".")) / 100


def _parse_currency(text: str) -> str | None:
    match = _CURRENCY_RE.search(text)
    if match is None:
        return None
    return match.group(1) or "EUR"  # group 2 is the euro sign
