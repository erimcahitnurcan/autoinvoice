"""Synthetic invoice generation.

Every company, address, VAT ID and amount produced here is invented.
The project never uses real customer data.
"""

from autoinvoice.synthetic.generator import generate_invoices
from autoinvoice.synthetic.pdf_renderer import render_invoice_pdf, render_invoice_pdf_bytes
from autoinvoice.synthetic.scan import render_scanned_invoice

__all__ = [
    "generate_invoices",
    "render_invoice_pdf",
    "render_invoice_pdf_bytes",
    "render_scanned_invoice",
]
