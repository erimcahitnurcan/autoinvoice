"""Formatting helpers for German invoice conventions.

German invoices write amounts as ``1.234,56`` (dot for thousands, comma for decimals)
and dates as ``DD.MM.YYYY``.
"""

from datetime import date
from decimal import Decimal

from autoinvoice.models import round_money


def format_amount_de(value: Decimal) -> str:
    """Format a monetary value German-style, e.g. ``Decimal("1215.05")`` -> ``"1.215,05"``."""
    english = f"{round_money(value):,.2f}"  # "1,215.05"
    return english.translate(str.maketrans({",": ".", ".": ","}))


def format_date_de(value: date) -> str:
    """Format a date German-style, e.g. ``date(2026, 11, 3)`` -> ``"03.11.2026"``."""
    return value.strftime("%d.%m.%Y")
