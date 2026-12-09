"""Tests for the invoice domain model."""

from decimal import Decimal

import pytest

from autoinvoice.models import Invoice, LineItem, round_money


def test_round_money_uses_commercial_rounding() -> None:
    # Commercial rounding (half up), not banker's rounding (half to even).
    assert round_money(Decimal("0.125")) == Decimal("0.13")
    assert round_money(Decimal("0.135")) == Decimal("0.14")


def test_line_item_total_is_quantity_times_unit_price() -> None:
    item = LineItem(description="Toner", quantity=5, unit_price=Decimal("64.25"))
    assert item.total == Decimal("321.25")


def test_invoice_totals(sample_invoice: Invoice) -> None:
    # 2 x 349.90 + 5 x 64.25 = 699.80 + 321.25
    assert sample_invoice.net_total == Decimal("1021.05")
    # 1021.05 x 0.19 = 193.9995 -> 194.00
    assert sample_invoice.vat_amount == Decimal("194.00")
    assert sample_invoice.gross_total == Decimal("1215.05")


def test_invoice_requires_at_least_one_item(sample_invoice: Invoice) -> None:
    with pytest.raises(ValueError, match="at least one line item"):
        Invoice(
            invoice_number="RE-2026-00001",
            invoice_date=sample_invoice.invoice_date,
            due_date=sample_invoice.due_date,
            supplier=sample_invoice.supplier,
            buyer=sample_invoice.buyer,
            items=(),
        )


def test_line_item_rejects_non_positive_quantity() -> None:
    with pytest.raises(ValueError, match="quantity"):
        LineItem(description="Toner", quantity=0, unit_price=Decimal("1.00"))
