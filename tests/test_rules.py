"""Tests for the invoice validation rules."""

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from autoinvoice.models import Invoice
from autoinvoice.parsing import InvoiceFields
from autoinvoice.validation import IssueCode, Severity, ValidationResult, validate_invoice

TODAY = date(2026, 12, 10)


@pytest.fixture
def valid_fields(sample_invoice: Invoice) -> InvoiceFields:
    return InvoiceFields(
        invoice_number=sample_invoice.invoice_number,
        invoice_date=sample_invoice.invoice_date,
        due_date=sample_invoice.due_date,
        supplier_name=sample_invoice.supplier.name,
        supplier_vat_id=sample_invoice.supplier.vat_id,
        net_total=sample_invoice.net_total,
        vat_rate=sample_invoice.vat_rate,
        vat_amount=sample_invoice.vat_amount,
        gross_total=sample_invoice.gross_total,
        currency="EUR",
    )


def _codes(result: ValidationResult) -> set[IssueCode]:
    return {issue.code for issue in result.issues}


def test_valid_invoice_has_no_issues(valid_fields: InvoiceFields) -> None:
    result = validate_invoice(valid_fields, today=TODAY)

    assert result.is_valid
    assert result.issues == ()


def test_missing_required_field_is_an_error(valid_fields: InvoiceFields) -> None:
    result = validate_invoice(replace(valid_fields, gross_total=None), today=TODAY)

    assert not result.is_valid
    [issue] = [i for i in result.errors if i.code is IssueCode.MISSING_FIELD]
    assert issue.field == "gross_total"


def test_missing_due_date_is_only_a_warning(valid_fields: InvoiceFields) -> None:
    result = validate_invoice(replace(valid_fields, due_date=None), today=TODAY)

    assert result.is_valid
    assert [w.field for w in result.warnings] == ["due_date"]


def test_empty_fields_report_every_required_field(valid_fields: InvoiceFields) -> None:
    result = validate_invoice(InvoiceFields(), today=TODAY)

    missing = {i.field for i in result.errors if i.code is IssueCode.MISSING_FIELD}
    assert missing == {
        "invoice_number",
        "invoice_date",
        "supplier_vat_id",
        "net_total",
        "vat_amount",
        "gross_total",
    }


def test_total_mismatch(valid_fields: InvoiceFields) -> None:
    tampered = replace(valid_fields, gross_total=valid_fields.gross_total + Decimal("10.00"))
    result = validate_invoice(tampered, today=TODAY)

    assert IssueCode.TOTAL_MISMATCH in _codes(result)
    assert not result.is_valid


def test_one_cent_rounding_difference_is_tolerated(valid_fields: InvoiceFields) -> None:
    tampered = replace(valid_fields, gross_total=valid_fields.gross_total + Decimal("0.01"))
    assert IssueCode.TOTAL_MISMATCH not in _codes(validate_invoice(tampered, today=TODAY))


def test_vat_amount_must_match_rate(valid_fields: InvoiceFields) -> None:
    # Printed 7 % rate but VAT computed with 19 %.
    tampered = replace(valid_fields, vat_rate=Decimal("0.07"))
    result = validate_invoice(tampered, today=TODAY)

    [issue] = [i for i in result.errors if i.code is IssueCode.VAT_AMOUNT_MISMATCH]
    assert "7 % of 1.021,05 EUR = 71,47 EUR" in issue.message


@pytest.mark.parametrize("rate", ["0.19", "0.07", "0"])
def test_standard_german_vat_rates_are_accepted(valid_fields: InvoiceFields, rate: str) -> None:
    net = valid_fields.net_total
    vat = (net * Decimal(rate)).quantize(Decimal("0.01"))
    fields = replace(valid_fields, vat_rate=Decimal(rate), vat_amount=vat, gross_total=net + vat)
    assert validate_invoice(fields, today=TODAY).issues == ()


def test_unusual_vat_rate_is_a_warning(valid_fields: InvoiceFields) -> None:
    net = valid_fields.net_total
    vat = (net * Decimal("0.16")).quantize(Decimal("0.01"))
    fields = replace(valid_fields, vat_rate=Decimal("0.16"), vat_amount=vat, gross_total=net + vat)

    result = validate_invoice(fields, today=TODAY)

    assert result.is_valid
    assert _codes(result) == {IssueCode.UNUSUAL_VAT_RATE}


def test_invalid_vat_id_checksum(valid_fields: InvoiceFields) -> None:
    result = validate_invoice(replace(valid_fields, supplier_vat_id="DE123456789"), today=TODAY)

    assert IssueCode.INVALID_VAT_ID in _codes(result)
    assert not result.is_valid


def test_foreign_vat_id_is_a_warning(valid_fields: InvoiceFields) -> None:
    result = validate_invoice(replace(valid_fields, supplier_vat_id="ATU12345678"), today=TODAY)

    assert result.is_valid
    assert _codes(result) == {IssueCode.UNVERIFIED_VAT_ID}


def test_future_invoice_date(valid_fields: InvoiceFields) -> None:
    fields = replace(valid_fields, invoice_date=date(2027, 1, 5), due_date=date(2027, 2, 4))
    assert IssueCode.FUTURE_INVOICE_DATE in _codes(validate_invoice(fields, today=TODAY))


def test_due_date_before_invoice_date(valid_fields: InvoiceFields) -> None:
    fields = replace(valid_fields, due_date=date(2026, 10, 1))
    assert IssueCode.DUE_BEFORE_INVOICE in _codes(validate_invoice(fields, today=TODAY))


def test_invalid_invoice_number_format(valid_fields: InvoiceFields) -> None:
    result = validate_invoice(replace(valid_fields, invoice_number="R1"), today=TODAY)
    assert IssueCode.INVALID_INVOICE_NUMBER in _codes(result)


def test_non_positive_total_is_a_warning(valid_fields: InvoiceFields) -> None:
    fields = replace(
        valid_fields,
        net_total=Decimal("-100.00"),
        vat_amount=Decimal("-19.00"),
        gross_total=Decimal("-119.00"),
    )

    result = validate_invoice(fields, today=TODAY)

    assert result.is_valid  # could be a credit note
    assert _codes(result) == {IssueCode.NON_POSITIVE_TOTAL}


def test_issues_have_readable_messages(valid_fields: InvoiceFields) -> None:
    result = validate_invoice(replace(valid_fields, gross_total=Decimal("1.00")), today=TODAY)

    [issue] = result.errors
    assert issue.severity is Severity.ERROR
    assert "1.215,05" in issue.message  # German formatting, as printed on the invoice
