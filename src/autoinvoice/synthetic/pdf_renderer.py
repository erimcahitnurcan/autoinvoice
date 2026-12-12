"""Render an ``Invoice`` as a simple German-style A4 PDF using PyMuPDF."""

from pathlib import Path

import pymupdf

from autoinvoice.formatting import format_amount_de, format_date_de
from autoinvoice.models import Invoice, Party

_FONT = "helv"
_FONT_BOLD = "hebo"
_PAGE_WIDTH, _PAGE_HEIGHT = pymupdf.paper_size("a4")
_LEFT = 56.0
_RIGHT = _PAGE_WIDTH - 56.0

# Right edges of the table columns (amounts are right-aligned).
_COL_QTY = 360.0
_COL_UNIT = 450.0
_COL_TOTAL = _RIGHT


def render_invoice_pdf(invoice: Invoice, path: str | Path) -> Path:
    """Write ``invoice`` to ``path`` as a one-page PDF and return the path."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(render_invoice_pdf_bytes(invoice))
    return path


def render_invoice_pdf_bytes(invoice: Invoice) -> bytes:
    """Return ``invoice`` as the bytes of a one-page PDF, without touching the disk."""
    with pymupdf.open() as doc:
        page = doc.new_page(width=_PAGE_WIDTH, height=_PAGE_HEIGHT)
        _draw_invoice(page, invoice)
        doc.set_metadata({"title": f"Rechnung {invoice.invoice_number}", "creator": "AutoInvoice"})
        return doc.tobytes(no_new_id=True)  # no random /ID: same invoice, same bytes


def _draw_invoice(page: pymupdf.Page, invoice: Invoice) -> None:
    supplier = invoice.supplier

    # Sender line and buyer address block.
    _text(page, _LEFT, 60, _one_line(supplier), size=8)
    y = _address_block(page, _LEFT, 100, invoice.buyer)

    # Title and invoice meta data.
    y += 30
    _text(page, _LEFT, y, "Rechnung", size=18, bold=True)
    y += 28
    for label, value in (
        ("Rechnungsnummer:", invoice.invoice_number),
        ("Rechnungsdatum:", format_date_de(invoice.invoice_date)),
        ("Fälligkeitsdatum:", format_date_de(invoice.due_date)),
    ):
        _text(page, _LEFT, y, label)
        _text(page, _LEFT + 110, y, value)
        y += 15

    # Line item table.
    y += 20
    _table_row(page, y, "Pos.", "Beschreibung", "Menge", "Einzelpreis", "Gesamt", bold=True)
    y += 6
    page.draw_line((_LEFT, y), (_RIGHT, y), width=0.5)
    y += 14
    for position, item in enumerate(invoice.items, start=1):
        _table_row(
            page,
            y,
            str(position),
            item.description,
            str(item.quantity),
            f"{format_amount_de(item.unit_price)} {invoice.currency}",
            f"{format_amount_de(item.total)} {invoice.currency}",
        )
        y += 16
    page.draw_line((_LEFT, y - 8), (_RIGHT, y - 8), width=0.5)

    # Totals.
    y += 10
    vat_percent = format_amount_de(invoice.vat_rate * 100).removesuffix(",00")
    for label, amount, bold in (
        ("Nettobetrag:", invoice.net_total, False),
        (f"zzgl. USt. {vat_percent} %:", invoice.vat_amount, False),
        ("Gesamtbetrag:", invoice.gross_total, True),
    ):
        _text(page, _COL_UNIT - 110, y, label, bold=bold)
        _text_right(
            page, _COL_TOTAL, y, f"{format_amount_de(amount)} {invoice.currency}", bold=bold
        )
        y += 16

    # Payment note and footer.
    y += 20
    _text(
        page,
        _LEFT,
        y,
        f"Bitte überweisen Sie den Betrag bis zum {format_date_de(invoice.due_date)}.",
    )
    footer_y = _PAGE_HEIGHT - 60
    page.draw_line((_LEFT, footer_y - 12), (_RIGHT, footer_y - 12), width=0.5)
    _text(page, _LEFT, footer_y, _one_line(supplier), size=8)
    _text(page, _LEFT, footer_y + 11, f"USt-IdNr.: {supplier.vat_id}", size=8)
    _text(page, _LEFT, footer_y + 22, "Synthetisches Testdokument - keine echte Rechnung.", size=7)


def _address_block(page: pymupdf.Page, x: float, y: float, party: Party) -> float:
    for line in (party.name, party.street, f"{party.postal_code} {party.city}"):
        _text(page, x, y, line)
        y += 14
    return y


def _table_row(
    page: pymupdf.Page,
    y: float,
    position: str,
    description: str,
    quantity: str,
    unit_price: str,
    total: str,
    *,
    bold: bool = False,
) -> None:
    _text(page, _LEFT, y, position, bold=bold)
    _text(page, _LEFT + 35, y, description, bold=bold)
    _text_right(page, _COL_QTY, y, quantity, bold=bold)
    _text_right(page, _COL_UNIT, y, unit_price, bold=bold)
    _text_right(page, _COL_TOTAL, y, total, bold=bold)


def _one_line(party: Party) -> str:
    return f"{party.name} · {party.street} · {party.postal_code} {party.city}"


def _text(
    page: pymupdf.Page, x: float, y: float, text: str, *, size: float = 10, bold: bool = False
) -> None:
    page.insert_text((x, y), text, fontname=_FONT_BOLD if bold else _FONT, fontsize=size)


def _text_right(
    page: pymupdf.Page, right: float, y: float, text: str, *, size: float = 10, bold: bool = False
) -> None:
    font = _FONT_BOLD if bold else _FONT
    width = pymupdf.get_text_length(text, fontname=font, fontsize=size)
    page.insert_text((right - width, y), text, fontname=font, fontsize=size)
