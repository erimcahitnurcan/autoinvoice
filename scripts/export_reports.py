"""Export CSV and Excel reports from the invoice database.

Usage (from the project root, with the virtual environment active):

    python scripts/export_reports.py                     # all formats into data/output/reports
    python scripts/export_reports.py --format xlsx
    python scripts/export_reports.py --csv-style standard --out data/output/pandas

Run scripts/ingest_invoices.py first to fill the database.
"""

import argparse
import sys
from pathlib import Path

from autoinvoice.formatting import format_amount_de
from autoinvoice.reporting import (
    EXCEL_DE,
    STANDARD,
    build_report,
    write_excel_report,
    write_invoices_csv,
    write_issues_csv,
)
from autoinvoice.storage import InvoiceDatabase

DEFAULT_DB = Path("data/output/autoinvoice.db")
DEFAULT_OUT = Path("data/output/reports")
CSV_STYLES = {"excel-de": EXCEL_DE, "standard": STANDARD}


def main() -> int:
    parser = argparse.ArgumentParser(description="Export invoice reports.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help=f"default: {DEFAULT_DB}")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help=f"default: {DEFAULT_OUT}")
    parser.add_argument("--format", choices=["all", "csv", "xlsx"], default="all")
    parser.add_argument("--csv-style", choices=list(CSV_STYLES), default="excel-de")
    args = parser.parse_args()

    if not args.db.is_file():
        print(f"Database not found: {args.db}. Run scripts/ingest_invoices.py first.")
        return 1

    with InvoiceDatabase(args.db) as db:
        report = build_report(db)

    written: list[Path] = []
    if args.format in ("all", "csv"):
        style = CSV_STYLES[args.csv_style]
        written.append(write_invoices_csv(report, args.out / "invoices.csv", style=style))
        written.append(write_issues_csv(report, args.out / "issues.csv", style=style))
    if args.format in ("all", "xlsx"):
        written.append(write_excel_report(report, args.out / "invoice_report.xlsx"))

    summary = report.summary
    print(f"Documents: {summary.total_documents} | duplicates: {summary.duplicates}")
    print(
        f"Payable: {summary.payable_count} invoices, "
        f"{format_amount_de(summary.payable_gross)} EUR gross"
    )
    for path in written:
        print(f"Wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
