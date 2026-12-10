"""Extract, parse and validate every invoice in a folder and print a summary.

Usage (from the project root, with the virtual environment active):

    python scripts/process_invoices.py
    python scripts/process_invoices.py data/input --details
"""

import argparse
import sys
from collections import Counter
from pathlib import Path

from autoinvoice.formatting import format_amount_de
from autoinvoice.pipeline import ProcessedInvoice, ProcessingStatus, process_folder

_STATUS_LABEL = {
    ProcessingStatus.VALID: "OK",
    ProcessingStatus.NEEDS_REVIEW: "REVIEW",
    ProcessingStatus.INVALID: "INVALID",
    ProcessingStatus.FAILED: "FAILED",
}


def main() -> int:
    parser = argparse.ArgumentParser(description="Process all invoices in a folder.")
    parser.add_argument("folder", type=Path, nargs="?", default=Path("data/samples"))
    parser.add_argument("--details", action="store_true", help="list every issue per invoice")
    args = parser.parse_args()

    results = process_folder(args.folder)
    if not results:
        print(f"No PDF or image files in {args.folder}")
        return 0

    print(f"{'File':<28} {'Method':<9} {'Invoice no.':<16} {'Gross':>14}  Status")
    print("-" * 80)
    for result in results:
        print(_row(result))
        if args.details:
            for issue in (*result.validation.issues,):
                print(f"{'':<28} - {issue.severity.upper()}: {issue.message}")
            if result.error:
                print(f"{'':<28} - {result.error}")

    counts = Counter(result.status for result in results)
    print("-" * 80)
    print(" | ".join(f"{_STATUS_LABEL[s]}: {counts.get(s, 0)}" for s in ProcessingStatus))
    return 1 if counts[ProcessingStatus.INVALID] or counts[ProcessingStatus.FAILED] else 0


def _row(result: ProcessedInvoice) -> str:
    gross = result.fields.gross_total
    gross_text = f"{format_amount_de(gross)} EUR" if gross is not None else "-"
    issues = len(result.validation.issues)
    status = _STATUS_LABEL[result.status] + (f" ({issues})" if issues else "")
    return (
        f"{result.source.name:<28} {result.method or '-':<9} "
        f"{result.fields.invoice_number or '-':<16} {gross_text:>14}  {status}"
    )


if __name__ == "__main__":
    sys.exit(main())
