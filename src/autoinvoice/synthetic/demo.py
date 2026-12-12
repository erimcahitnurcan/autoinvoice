"""A synthetic demo inbox with deliberate faults, so the dashboard has something to show.

Clean sample invoices all pass validation. A realistic inbox also contains
manipulated amounts, wrong VAT IDs, re-sent copies and broken uploads; this module
creates such files from synthetic invoices. All data stays invented.
"""

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pymupdf

from autoinvoice.formatting import format_amount_de
from autoinvoice.models import Invoice
from autoinvoice.synthetic.einvoice import render_cii_xml, render_ubl_xml, render_zugferd_pdf
from autoinvoice.synthetic.generator import generate_invoices
from autoinvoice.synthetic.pdf_renderer import render_invoice_pdf, render_invoice_pdf_bytes

DEMO_SEED = 4711
_CLEAN_COUNT = 5
_FONT_BOLD = "hebo"
_FONT_SIZE = 10


def tamper_gross_total(pdf_path: str | Path, invoice: Invoice, new_gross: Decimal) -> Path:
    """Replace the printed gross total, like a manipulated PDF would.

    The old amount is removed with a redaction (the text is really deleted, not
    just covered) and the new amount is written right-aligned in its place.
    """
    path = Path(pdf_path)
    old_text = f"{format_amount_de(invoice.gross_total)} {invoice.currency}"
    new_text = f"{format_amount_de(new_gross)} {invoice.currency}"

    with pymupdf.open(path) as doc:
        page = doc[0]
        hits = page.search_for(old_text)
        if not hits:
            raise ValueError(f"{old_text!r} not found in {path}")
        rect = hits[-1]  # the gross total is the last amount on the page
        page.add_redact_annot(rect, fill=(1, 1, 1))
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE)
        width = pymupdf.get_text_length(new_text, fontname=_FONT_BOLD, fontsize=_FONT_SIZE)
        baseline = rect.y1 - rect.height * 0.22
        page.insert_text(
            (rect.x1 - width, baseline), new_text, fontname=_FONT_BOLD, fontsize=_FONT_SIZE
        )
        data = doc.tobytes(garbage=3, deflate=True, no_new_id=True)
    path.write_bytes(data)
    return path


def build_demo_set(
    folder: str | Path, *, seed: int = DEMO_SEED, reference_date: date | None = None
) -> list[Path]:
    """Write the demo inbox to ``folder`` and return the created files, sorted by name.

    Five clean PDF invoices and three clean e-invoices (``xrechnung_ubl.xml``,
    ``xrechnung_cii.xml``, ``zugferd.pdf``), then one file per fault:

    * ``tampered_total.pdf``      printed gross does not match net + VAT (invalid)
    * ``invalid_vat_id.pdf``      supplier VAT ID with a wrong check digit (invalid)
    * ``future_date.pdf``         invoice dated three weeks ahead (invalid)
    * ``unusual_vat_rate.pdf``    16 % VAT, not a current German rate (needs review)
    * ``<no>_korrigiert.pdf``     same number as invoice 2, different amount (conflict)
    * ``<no>_erneut.pdf``         invoice 3 sent again as a new file (same invoice)
    * ``damaged_upload.pdf``      not a readable PDF (failed)
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    reference_date = reference_date or date.today()
    # The e-invoices come last so the earlier files stay the same as before.
    invoices = generate_invoices(_CLEAN_COUNT + 7, seed=seed, reference_date=reference_date)
    clean = invoices[:_CLEAN_COUNT]
    tampered, bad_vat, future, odd_rate = invoices[_CLEAN_COUNT : _CLEAN_COUNT + 4]
    ubl, cii, zugferd = invoices[_CLEAN_COUNT + 4 :]

    for invoice in clean:
        render_invoice_pdf(invoice, folder / f"{invoice.invoice_number}.pdf")

    tampered_pdf = render_invoice_pdf(tampered, folder / "tampered_total.pdf")
    tamper_gross_total(tampered_pdf, tampered, tampered.gross_total + Decimal("100.00"))

    bad_supplier = replace(bad_vat.supplier, vat_id=_break_check_digit(bad_vat.supplier.vat_id))
    render_invoice_pdf(replace(bad_vat, supplier=bad_supplier), folder / "invalid_vat_id.pdf")

    future_date = reference_date + timedelta(days=21)
    render_invoice_pdf(
        replace(future, invoice_date=future_date, due_date=future_date + timedelta(days=14)),
        folder / "future_date.pdf",
    )

    render_invoice_pdf(replace(odd_rate, vat_rate=Decimal("0.16")), folder / "unusual_vat_rate.pdf")

    corrected = clean[1]
    first_item = corrected.items[0]
    changed_items = (replace(first_item, quantity=first_item.quantity + 1), *corrected.items[1:])
    render_invoice_pdf(
        replace(corrected, items=changed_items),
        folder / f"{corrected.invoice_number}_korrigiert.pdf",
    )

    resent = clean[2]
    (folder / f"{resent.invoice_number}_erneut.pdf").write_bytes(
        _with_title(render_invoice_pdf_bytes(resent), "Erneut gesendet")
    )

    (folder / "damaged_upload.pdf").write_bytes(b"%PDF-1.7\nupload interrupted")

    (folder / "xrechnung_ubl.xml").write_bytes(render_ubl_xml(ubl))
    (folder / "xrechnung_cii.xml").write_bytes(render_cii_xml(cii))
    render_zugferd_pdf(zugferd, folder / "zugferd.pdf")

    return sorted(p for p in folder.iterdir() if p.is_file())


def _break_check_digit(vat_id: str) -> str:
    """Change the last digit so the ISO 7064 check digit no longer matches."""
    return vat_id[:-1] + str((int(vat_id[-1]) + 1) % 10)


def _with_title(pdf_bytes: bytes, title: str) -> bytes:
    """Same visible invoice, different file bytes (as when a PDF is exported again)."""
    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as doc:
        doc.set_metadata({**doc.metadata, "title": title})
        return doc.tobytes(no_new_id=True)  # no random /ID: same invoice, same bytes
