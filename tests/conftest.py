"""Shared pytest fixtures.

All invoice data here is synthetic and does not describe real companies.
"""

from datetime import date
from decimal import Decimal

import pytest

from autoinvoice.models import Invoice, LineItem, Party


@pytest.fixture
def supplier() -> Party:
    return Party(
        name="Nordlicht Bürotechnik GmbH",
        street="Musterstraße 12",
        postal_code="20095",
        city="Hamburg",
        vat_id="DE123456789",
    )


@pytest.fixture
def buyer() -> Party:
    return Party(
        name="Beispiel Logistik AG",
        street="Testweg 5",
        postal_code="80331",
        city="München",
        vat_id="DE987654321",
    )


@pytest.fixture
def sample_invoice(supplier: Party, buyer: Party) -> Invoice:
    return Invoice(
        invoice_number="RE-2026-00042",
        invoice_date=date(2026, 11, 3),
        due_date=date(2026, 12, 3),
        supplier=supplier,
        buyer=buyer,
        items=(
            LineItem(description="Laserdrucker LX-200", quantity=2, unit_price=Decimal("349.90")),
            LineItem(description="Tonerkartusche schwarz", quantity=5, unit_price=Decimal("64.25")),
        ),
    )
