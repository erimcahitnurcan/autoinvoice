"""Build small invoice PDFs with exactly the fields a test needs (synthetic data only)."""

from pathlib import Path

import pymupdf


def text_invoice_pdf(
    path: Path,
    *,
    supplier: str = "Muster Handel GmbH",
    number: str = "RE-2026-00500",
    invoice_date: str = "01.12.2026",
    due_date: str = "15.12.2026",
    net: str = "100,00",
    vat_rate: str = "19",
    vat: str = "19,00",
    gross: str = "119,00",
    vat_id: str = "DE136695976",
    extra_line: str = "",
) -> Path:
    """Write a one-page invoice PDF; ``extra_line`` changes the bytes but not the fields."""
    lines = [
        f"{supplier} · Weg 1 · 10115 Berlin",
        f"Rechnungsnummer: {number}",
        f"Rechnungsdatum: {invoice_date}",
        f"Fälligkeitsdatum: {due_date}",
        f"Nettobetrag: {net} EUR",
        f"zzgl. USt. {vat_rate} %: {vat} EUR",
        f"Gesamtbetrag: {gross} EUR",
        f"USt-IdNr.: {vat_id}",
        extra_line,
    ]
    with pymupdf.open() as doc:
        page = doc.new_page()
        for index, line in enumerate(lines):
            page.insert_text((50, 80 + 16 * index), line, fontname="helv", fontsize=10)
        doc.save(path)
    return path
