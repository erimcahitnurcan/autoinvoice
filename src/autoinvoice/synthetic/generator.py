"""Generate random but reproducible synthetic invoices.

The same ``seed`` always yields the same invoices, which keeps tests and sample
files stable across runs and machines.
"""

import random
from datetime import date, timedelta
from decimal import Decimal

from autoinvoice.models import Invoice, LineItem, Party
from autoinvoice.validation.vat_id import german_vat_check_digit

# Fictional companies. Any resemblance to real businesses is coincidental.
_COMPANY_NAMES = (
    "Nordlicht Bürotechnik GmbH",
    "Alpenblick Industriebedarf KG",
    "Rheinwerk Komponenten GmbH",
    "Sonnenfeld Logistik AG",
    "Elbtal Software Solutions GmbH",
    "Schwarzwald Maschinenbau GmbH",
    "Havelpunkt Medien UG",
    "Mainufer Großhandel GmbH",
)

_STREETS = ("Musterstraße", "Beispielweg", "Testallee", "Lindenring", "Am Probehof", "Hauptgasse")

_CITIES = (
    ("20095", "Hamburg"),
    ("80331", "München"),
    ("50667", "Köln"),
    ("10115", "Berlin"),
    ("60311", "Frankfurt am Main"),
    ("70173", "Stuttgart"),
)

# (description, typical unit price in EUR)
_PRODUCTS = (
    ("Laserdrucker LX-200", Decimal("349.90")),
    ("Tonerkartusche schwarz", Decimal("64.25")),
    ("Bürostuhl ergonomisch", Decimal("289.00")),
    ("Monitor 27 Zoll", Decimal("219.99")),
    ("Wartungsvertrag (monatlich)", Decimal("120.00")),
    ("Kopierpapier A4, 500 Blatt", Decimal("4.89")),
    ("Softwarelizenz Jahresabo", Decimal("599.00")),
    ("Beratungsstunde IT-Support", Decimal("95.00")),
)

_PAYMENT_TERMS_DAYS = (14, 30)
_MAX_INVOICE_AGE_DAYS = 90


def generate_invoices(
    count: int,
    *,
    seed: int | None = None,
    reference_date: date | None = None,
) -> list[Invoice]:
    """Return ``count`` synthetic invoices dated within 90 days before ``reference_date``."""
    if count <= 0:
        raise ValueError(f"count must be positive, got {count}")

    rng = random.Random(seed)
    reference_date = reference_date or date.today()
    # One fixed address and VAT ID per company, like a real supplier master record.
    parties = {name: _generate_party(rng, name) for name in _COMPANY_NAMES}
    return [
        _generate_invoice(rng, sequence, reference_date, parties)
        for sequence in range(1, count + 1)
    ]


def _generate_invoice(
    rng: random.Random, sequence: int, reference_date: date, parties: dict[str, Party]
) -> Invoice:
    supplier_name, buyer_name = rng.sample(_COMPANY_NAMES, k=2)
    invoice_date = reference_date - timedelta(days=rng.randint(0, _MAX_INVOICE_AGE_DAYS))

    return Invoice(
        invoice_number=f"RE-{invoice_date.year}-{sequence:05d}",
        invoice_date=invoice_date,
        due_date=invoice_date + timedelta(days=rng.choice(_PAYMENT_TERMS_DAYS)),
        supplier=parties[supplier_name],
        buyer=parties[buyer_name],
        items=_generate_items(rng),
    )


def _generate_party(rng: random.Random, name: str) -> Party:
    postal_code, city = rng.choice(_CITIES)
    return Party(
        name=name,
        street=f"{rng.choice(_STREETS)} {rng.randint(1, 120)}",
        postal_code=postal_code,
        city=city,
        vat_id=_generate_vat_id(rng),
    )


def _generate_vat_id(rng: random.Random) -> str:
    """Random German VAT ID with a correct check digit (passes validation, still invented)."""
    body = str(rng.randint(1, 9)) + "".join(str(rng.randint(0, 9)) for _ in range(7))
    return f"DE{body}{german_vat_check_digit(body)}"


def _generate_items(rng: random.Random) -> tuple[LineItem, ...]:
    products = rng.sample(_PRODUCTS, k=rng.randint(1, 4))
    return tuple(
        LineItem(description=description, quantity=rng.randint(1, 10), unit_price=price)
        for description, price in products
    )
