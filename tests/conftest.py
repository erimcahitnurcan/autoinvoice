"""Shared pytest fixtures.

All invoice data here is synthetic and does not describe real companies.
"""

from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from autoinvoice.extraction.ocr import OcrUnavailableError, check_ocr_ready
from autoinvoice.ingest import ingest_file
from autoinvoice.models import Invoice, LineItem, Party
from autoinvoice.storage import InvoiceDatabase
from tests.pdf_factory import text_invoice_pdf

REPORT_TODAY = date(2026, 12, 10)


@pytest.fixture
def populated_db(tmp_path: Path) -> Iterator[InvoiceDatabase]:
    """A database with every kind of outcome, ingested in this order:

    1. a.pdf      valid      Muster Handel GmbH   119,00 EUR
    2. b.pdf      valid      Nordlicht Bürotechnik GmbH  214,00 EUR (7 % VAT)
    3. c.pdf      valid      duplicate of #1
    4. d.pdf      invalid    gross does not match net + VAT
    5. =1+2.pdf   valid      Muster Handel GmbH   119,00 EUR, 02.12. (name looks like a formula)
    6. z.pdf      failed     unreadable
    """
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    files = [
        text_invoice_pdf(inbox / "a.pdf"),
        text_invoice_pdf(
            inbox / "b.pdf",
            supplier="Nordlicht Bürotechnik GmbH",
            number="RE-2026-00600",
            net="200,00",
            vat_rate="7",
            vat="14,00",
            gross="214,00",
            vat_id="DE123456788",
        ),
        text_invoice_pdf(inbox / "c.pdf", extra_line="Kopie"),
        text_invoice_pdf(inbox / "d.pdf", number="RE-2026-00700", gross="129,00"),
        # Another date: same supplier, date and total would be a possible duplicate.
        text_invoice_pdf(inbox / "=1+2.pdf", number="RE-2026-00800", invoice_date="02.12.2026"),
    ]
    broken = inbox / "z.pdf"
    broken.write_bytes(b"garbage")
    files.append(broken)

    with InvoiceDatabase(tmp_path / "report.db") as db:
        for file in files:
            ingest_file(file, db, today=REPORT_TODAY)
        yield db


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip tests marked ``ocr`` when Tesseract or its German language data is missing."""
    try:
        check_ocr_ready()
    except OcrUnavailableError as exc:
        skip = pytest.mark.skip(reason=f"OCR not available: {exc}")
        for item in items:
            if "ocr" in item.keywords:
                item.add_marker(skip)


@pytest.fixture
def supplier() -> Party:
    return Party(
        name="Nordlicht Bürotechnik GmbH",
        street="Musterstraße 12",
        postal_code="20095",
        city="Hamburg",
        vat_id="DE123456788",
    )


@pytest.fixture
def buyer() -> Party:
    return Party(
        name="Beispiel Logistik AG",
        street="Testweg 5",
        postal_code="80331",
        city="München",
        vat_id="DE987654328",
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
