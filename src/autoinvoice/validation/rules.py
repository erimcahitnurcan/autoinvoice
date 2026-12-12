"""Business rules that decide whether extracted invoice fields can be trusted.

Each rule reports ``ValidationIssue`` objects instead of raising, so one run collects
every problem of an invoice. ``ERROR`` means the invoice must not be processed
automatically; ``WARNING`` means a human should take a look.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING

from autoinvoice.formatting import format_amount_de
from autoinvoice.models import round_money
from autoinvoice.validation.vat_id import is_valid_german_vat_id, normalize_vat_id

if TYPE_CHECKING:  # avoids a circular import: parsing uses validation.vat_id
    from autoinvoice.parsing.fields import InvoiceFields

# Differences up to one cent come from rounding per line item instead of per invoice.
DEFAULT_TOLERANCE = Decimal("0.01")
# Standard (19 %), reduced (7 %) and zero rate (e.g. photovoltaics, reverse charge).
GERMAN_VAT_RATES = frozenset({Decimal("0.19"), Decimal("0.07"), Decimal("0")})

REQUIRED_FIELDS = (
    "invoice_number",
    "invoice_date",
    "supplier_vat_id",
    "net_total",
    "vat_amount",
    "gross_total",
)
RECOMMENDED_FIELDS = ("due_date", "supplier_name", "vat_rate", "currency")

_INVOICE_NUMBER_RE = re.compile(r"^[A-Z0-9][A-Z0-9/\-]{2,30}$")
_EU_VAT_ID_RE = re.compile(r"^[A-Z]{2}[0-9A-Z]{2,13}$")


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


class IssueCode(StrEnum):
    MISSING_FIELD = "missing_field"
    INVALID_INVOICE_NUMBER = "invalid_invoice_number"
    INVALID_VAT_ID = "invalid_vat_id"
    UNVERIFIED_VAT_ID = "unverified_vat_id"
    FUTURE_INVOICE_DATE = "future_invoice_date"
    DUE_BEFORE_INVOICE = "due_before_invoice"
    TOTAL_MISMATCH = "total_mismatch"
    VAT_AMOUNT_MISMATCH = "vat_amount_mismatch"
    UNUSUAL_VAT_RATE = "unusual_vat_rate"
    NON_POSITIVE_TOTAL = "non_positive_total"
    # Online check (VIES), only when it is turned on:
    VAT_ID_NOT_REGISTERED = "vat_id_not_registered"  # error: VIES says it does not exist
    VAT_ID_NOT_CHECKED = "vat_id_not_checked"  # warning: VIES could not be reached
    # Warning: a PDF carries invoice XML (ZUGFeRD) that could not be used; the
    # fields come from the PDF text instead.
    E_INVOICE_NOT_USED = "e_invoice_not_used"


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    code: IssueCode
    severity: Severity
    field: str
    message: str


@dataclass(frozen=True, slots=True)
class ValidationResult:
    issues: tuple[ValidationIssue, ...]

    @property
    def errors(self) -> tuple[ValidationIssue, ...]:
        return tuple(i for i in self.issues if i.severity is Severity.ERROR)

    @property
    def warnings(self) -> tuple[ValidationIssue, ...]:
        return tuple(i for i in self.issues if i.severity is Severity.WARNING)

    @property
    def is_valid(self) -> bool:
        """True when there are no errors (warnings are allowed)."""
        return not self.errors


def validate_invoice(
    fields: InvoiceFields,
    *,
    today: date | None = None,
    tolerance: Decimal = DEFAULT_TOLERANCE,
) -> ValidationResult:
    """Run every rule against ``fields`` and collect the issues."""
    today = today or date.today()
    issues = [
        *_check_presence(fields),
        *_check_invoice_number(fields),
        *_check_vat_id(fields),
        *_check_dates(fields, today),
        *_check_amounts(fields, tolerance),
    ]
    return ValidationResult(tuple(issues))


def _error(code: IssueCode, field: str, message: str) -> ValidationIssue:
    return ValidationIssue(code, Severity.ERROR, field, message)


def _warning(code: IssueCode, field: str, message: str) -> ValidationIssue:
    return ValidationIssue(code, Severity.WARNING, field, message)


def _eur(value: Decimal) -> str:
    return f"{format_amount_de(value)} EUR"


def _percent(rate: Decimal) -> str:
    """``Decimal("0.07")`` -> ``"7"``, ``Decimal("0.055")`` -> ``"5,5"`` (German style)."""
    return f"{(rate * 100).normalize():f}".replace(".", ",")


def _check_presence(fields: InvoiceFields) -> list[ValidationIssue]:
    issues = []
    for name in REQUIRED_FIELDS:
        if getattr(fields, name) is None:
            issues.append(_error(IssueCode.MISSING_FIELD, name, f"{name} not found"))
    for name in RECOMMENDED_FIELDS:
        if getattr(fields, name) is None:
            issues.append(_warning(IssueCode.MISSING_FIELD, name, f"{name} not found"))
    return issues


def _check_invoice_number(fields: InvoiceFields) -> list[ValidationIssue]:
    number = fields.invoice_number
    if number is None or _INVOICE_NUMBER_RE.match(number):
        return []
    return [
        _warning(
            IssueCode.INVALID_INVOICE_NUMBER,
            "invoice_number",
            f"unusual invoice number format: {number!r}",
        )
    ]


def _check_vat_id(fields: InvoiceFields) -> list[ValidationIssue]:
    if fields.supplier_vat_id is None:
        return []
    vat_id = normalize_vat_id(fields.supplier_vat_id)

    if vat_id.startswith("DE"):
        if is_valid_german_vat_id(vat_id):
            return []
        return [
            _error(
                IssueCode.INVALID_VAT_ID,
                "supplier_vat_id",
                f"{vat_id} is not a valid German VAT ID (format or check digit)",
            )
        ]
    if _EU_VAT_ID_RE.match(vat_id):
        return [
            _warning(
                IssueCode.UNVERIFIED_VAT_ID,
                "supplier_vat_id",
                f"{vat_id} is a foreign VAT ID; only German IDs are checked offline",
            )
        ]
    return [_error(IssueCode.INVALID_VAT_ID, "supplier_vat_id", f"{vat_id} is not a VAT ID")]


def _check_dates(fields: InvoiceFields, today: date) -> list[ValidationIssue]:
    issues = []
    if fields.invoice_date and fields.invoice_date > today:
        issues.append(
            _error(
                IssueCode.FUTURE_INVOICE_DATE,
                "invoice_date",
                f"invoice date {fields.invoice_date:%d.%m.%Y} is in the future",
            )
        )
    if fields.invoice_date and fields.due_date and fields.due_date < fields.invoice_date:
        issues.append(
            _error(
                IssueCode.DUE_BEFORE_INVOICE,
                "due_date",
                f"due date {fields.due_date:%d.%m.%Y} is before the invoice date "
                f"{fields.invoice_date:%d.%m.%Y}",
            )
        )
    return issues


def _check_amounts(fields: InvoiceFields, tolerance: Decimal) -> list[ValidationIssue]:
    issues = []
    net, vat, gross, rate = fields.net_total, fields.vat_amount, fields.gross_total, fields.vat_rate

    if net is not None and vat is not None and gross is not None:
        expected_gross = net + vat
        if abs(expected_gross - gross) > tolerance:
            issues.append(
                _error(
                    IssueCode.TOTAL_MISMATCH,
                    "gross_total",
                    f"gross total {_eur(gross)} != net {_eur(net)} + VAT {_eur(vat)} "
                    f"= {_eur(expected_gross)}",
                )
            )

    if net is not None and vat is not None and rate is not None:
        expected_vat = round_money(net * rate)
        if abs(expected_vat - vat) > tolerance:
            issues.append(
                _error(
                    IssueCode.VAT_AMOUNT_MISMATCH,
                    "vat_amount",
                    f"VAT {_eur(vat)} != {_percent(rate)} % of {_eur(net)} = {_eur(expected_vat)}",
                )
            )

    if rate is not None and rate not in GERMAN_VAT_RATES:
        issues.append(
            _warning(
                IssueCode.UNUSUAL_VAT_RATE,
                "vat_rate",
                f"VAT rate {_percent(rate)} % is not a standard German rate (19 %, 7 %, 0 %)",
            )
        )

    if gross is not None and gross <= 0:
        issues.append(
            _warning(
                IssueCode.NON_POSITIVE_TOTAL,
                "gross_total",
                f"gross total {_eur(gross)} is not positive (credit note?)",
            )
        )
    return issues
