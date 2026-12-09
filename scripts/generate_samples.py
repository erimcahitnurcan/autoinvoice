"""Generate synthetic invoice PDFs.

Usage (from the project root, with the virtual environment active):

    python scripts/generate_samples.py
    python scripts/generate_samples.py --count 20 --seed 7 --output data/input
"""

import argparse
from datetime import date
from pathlib import Path

from autoinvoice.synthetic import generate_invoices, render_invoice_pdf

DEFAULT_OUTPUT = Path("data/samples")
DEFAULT_SEED = 2026


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate synthetic invoice PDFs.")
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
    args = parser.parse_args()

    invoices = generate_invoices(args.count, seed=args.seed, reference_date=args.reference_date)
    for invoice in invoices:
        path = render_invoice_pdf(invoice, args.output / f"{invoice.invoice_number}.pdf")
        print(f"{path}  gross={invoice.gross_total} {invoice.currency}")

    print(f"\nCreated {len(invoices)} synthetic invoice(s) in {args.output}")


if __name__ == "__main__":
    main()
