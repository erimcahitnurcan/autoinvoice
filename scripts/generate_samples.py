"""Generate synthetic invoices as digital PDFs and/or simulated scans.

Usage (from the project root, with the virtual environment active):

    python scripts/generate_samples.py
    python scripts/generate_samples.py --count 20 --seed 7 --output data/input
    python scripts/generate_samples.py --scan-formats png jpg pdf
"""

import argparse
from datetime import date
from pathlib import Path

from autoinvoice.synthetic import generate_invoices, render_invoice_pdf, render_scanned_invoice

DEFAULT_OUTPUT = Path("data/samples")
DEFAULT_SEED = 2026
SCAN_FORMATS = ("png", "jpg", "tif", "pdf")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate synthetic invoice files.")
    parser.add_argument("--count", type=int, default=5, help="number of invoices (default: 5)")
    parser.add_argument(
        "--seed", type=int, default=DEFAULT_SEED, help="random seed for reproducible output"
    )
    parser.add_argument(
        "--reference-date",
        type=date.fromisoformat,
        default=date(2026, 12, 1),
        help="latest possible invoice date, YYYY-MM-DD (default: 2026-12-01)",
    )
    parser.add_argument(
        "--output", type=Path, default=DEFAULT_OUTPUT, help="output folder (default: data/samples)"
    )
    parser.add_argument(
        "--scan-formats",
        nargs="*",
        choices=SCAN_FORMATS,
        default=[],
        help="also write simulated scans in these formats (pdf = image-only PDF)",
    )
    parser.add_argument("--no-digital", action="store_true", help="skip the digital PDFs")
    args = parser.parse_args()

    invoices = generate_invoices(args.count, seed=args.seed, reference_date=args.reference_date)
    written = 0
    for invoice in invoices:
        if not args.no_digital:
            print(render_invoice_pdf(invoice, args.output / f"{invoice.invoice_number}.pdf"))
            written += 1
        for fmt in args.scan_formats:
            name = f"{invoice.invoice_number}_scan.{fmt}"
            print(render_scanned_invoice(invoice, args.output / name, seed=args.seed))
            written += 1

    print(f"\nCreated {written} file(s) for {len(invoices)} synthetic invoice(s) in {args.output}")


if __name__ == "__main__":
    main()
