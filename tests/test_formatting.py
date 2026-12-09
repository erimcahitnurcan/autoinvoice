"""Tests for German number and date formatting."""

from datetime import date
from decimal import Decimal

import pytest

from autoinvoice.formatting import format_amount_de, format_date_de


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (Decimal("0"), "0,00"),
        (Decimal("5.5"), "5,50"),
        (Decimal("999.99"), "999,99"),
        (Decimal("1215.05"), "1.215,05"),
        (Decimal("1234567.891"), "1.234.567,89"),
        (Decimal("-42.10"), "-42,10"),
    ],
)
def test_format_amount_de(value: Decimal, expected: str) -> None:
    assert format_amount_de(value) == expected


def test_format_date_de() -> None:
    assert format_date_de(date(2026, 11, 3)) == "03.11.2026"
