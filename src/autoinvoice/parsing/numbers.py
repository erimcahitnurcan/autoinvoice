"""Parse German-formatted amounts (``1.215,05``) and dates (``03.11.2026``)."""

import re
from datetime import date, datetime
from decimal import Decimal

# Optional minus, then either grouped thousands ("1.234.567") or plain digits ("1234567"),
# then a comma and exactly two decimals.
AMOUNT_PATTERN = r"-?(?:\d{1,3}(?:\.\d{3})+|\d+),\d{2}"
DATE_PATTERN = r"\d{2}\.\d{2}\.\d{4}"

_AMOUNT_RE = re.compile(rf"^{AMOUNT_PATTERN}$")
_DATE_RE = re.compile(rf"^{DATE_PATTERN}$")


def parse_amount_de(text: str) -> Decimal:
    """Parse ``"1.215,05"`` -> ``Decimal("1215.05")``; raise ``ValueError`` if malformed."""
    cleaned = text.strip()
    if not _AMOUNT_RE.match(cleaned):
        raise ValueError(f"not a German amount: {text!r}")
    return Decimal(cleaned.replace(".", "").replace(",", "."))


def parse_date_de(text: str) -> date:
    """Parse ``"03.11.2026"`` -> ``date(2026, 11, 3)``; raise ``ValueError`` if invalid."""
    cleaned = text.strip()
    if not _DATE_RE.match(cleaned):
        raise ValueError(f"not a German date (DD.MM.YYYY): {text!r}")
    return datetime.strptime(cleaned, "%d.%m.%Y").date()  # also rejects 31.02.
