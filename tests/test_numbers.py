"""Tests for parsing German amounts and dates."""

from datetime import date
from decimal import Decimal

import pytest

from autoinvoice.formatting import format_amount_de
from autoinvoice.parsing.numbers import parse_amount_de, parse_date_de


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0,00", Decimal("0.00")),
        ("4,89", Decimal("4.89")),
        ("1.215,05", Decimal("1215.05")),
        ("1.234.567,89", Decimal("1234567.89")),
        ("1215,05", Decimal("1215.05")),  # thousands separator is optional
        ("  699,80 ", Decimal("699.80")),
        ("-42,10", Decimal("-42.10")),
    ],
)
def test_parse_amount_de(text: str, expected: Decimal) -> None:
    assert parse_amount_de(text) == expected


@pytest.mark.parametrize("text", ["", "abc", "1,2", "12.34", "1.23,45", "1..234,56"])
def test_parse_amount_de_rejects_invalid(text: str) -> None:
    with pytest.raises(ValueError):
        parse_amount_de(text)


@pytest.mark.parametrize("value", ["0", "0.01", "999.99", "1215.05", "1234567.89"])
def test_amount_round_trip(value: str) -> None:
    assert parse_amount_de(format_amount_de(Decimal(value))) == Decimal(value)


def test_parse_date_de() -> None:
    assert parse_date_de("03.11.2026") == date(2026, 11, 3)


@pytest.mark.parametrize("text", ["31.02.2026", "2026-11-03", "3.11.2026", "03.11.26", ""])
def test_parse_date_de_rejects_invalid(text: str) -> None:
    with pytest.raises(ValueError):
        parse_date_de(text)
