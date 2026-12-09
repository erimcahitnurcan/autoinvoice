"""Domain model for invoices.

Money is always handled as ``Decimal`` (never ``float``) so that totals are exact,
and rounding follows the commercial "round half up" rule used on German invoices.
"""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")
DEFAULT_VAT_RATE = Decimal("0.19")


def round_money(value: Decimal) -> Decimal:
    """Round a monetary value to whole cents using commercial rounding."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True, slots=True)
class Party:
    """A company that issues or receives an invoice."""

    name: str
    street: str
    postal_code: str
    city: str
    vat_id: str


@dataclass(frozen=True, slots=True)
class LineItem:
    """A single invoice position."""

    description: str
    quantity: int
    unit_price: Decimal

    def __post_init__(self) -> None:
        if self.quantity <= 0:
            raise ValueError(f"quantity must be positive, got {self.quantity}")

    @property
    def total(self) -> Decimal:
        return round_money(self.unit_price * self.quantity)


@dataclass(frozen=True, slots=True)
class Invoice:
    """An invoice with its parties, positions and derived totals."""

    invoice_number: str
    invoice_date: date
    due_date: date
    supplier: Party
    buyer: Party
    items: tuple[LineItem, ...]
    vat_rate: Decimal = DEFAULT_VAT_RATE
    currency: str = "EUR"

    def __post_init__(self) -> None:
        if not self.items:
            raise ValueError("an invoice needs at least one line item")

    @property
    def net_total(self) -> Decimal:
        return round_money(sum((item.total for item in self.items), Decimal("0")))

    @property
    def vat_amount(self) -> Decimal:
        return round_money(self.net_total * self.vat_rate)

    @property
    def gross_total(self) -> Decimal:
        return self.net_total + self.vat_amount
