"""Ingest a folder of invoices into the SQLite database, with duplicate detection.

Usage (from the project root, with the virtual environment active):

    python scripts/ingest_invoices.py            # data/samples -> data/output/autoinvoice.db
    python scripts/ingest_invoices.py data/input --db data/output/test.db
    python scripts/ingest_invoices.py --list     # show what is stored
"""

import argparse
import sys
from collections import Counter
from pathlib import Path

from autoinvoice.formatting import format_amount_de
from autoinvoice.ingest import IngestAction, ingest_folder
from autoinvoice.storage import InvoiceDatabase, StoredDocument

DEFAULT_DB = Path("data/output/autoinvoice.db")


def main() -> int:
    parser = argparse.ArgumentParser(description="Ingest invoices into SQLite.")
    parser.add_argument("folder", type=Path, nargs="?", default=Path("data/samples"))
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help=f"default: {DEFAULT_DB}")
    parser.add_argument("--list", action="store_true", help="only list the stored documents")
    args = parser.parse_args()

    with InvoiceDatabase(args.db) as db:
        if args.list:
            _print_documents(db.list_documents())
            return 0

        outcomes = ingest_folder(args.folder, db)
        print(f"{'File':<28} {'Action':<10} {'ID':>4}  {'Status':<13} Note")
        print("-" * 80)
        for outcome in outcomes:
            note = ""
            if outcome.duplicate_of is not None:
                note = f"{outcome.duplicate_reason} of #{outcome.duplicate_of}"
            elif outcome.action is IngestAction.SKIPPED:
                note = "file already ingested"
            print(
                f"{outcome.path.name:<28} {outcome.action:<10} {outcome.document_id:>4}  "
                f"{outcome.status:<13} {note}"
            )

        counts = Counter(outcome.action for outcome in outcomes)
        print("-" * 80)
        print(" | ".join(f"{action}: {counts.get(action, 0)}" for action in IngestAction))
        print(f"Database: {args.db} ({len(db.list_documents())} documents)")
    return 0


def _print_documents(documents: list[StoredDocument]) -> None:
    print(f"{'ID':>4}  {'File':<28} {'Invoice no.':<16} {'Gross':>14}  {'Status':<13} Duplicate")
    print("-" * 90)
    for doc in documents:
        gross = doc.fields.gross_total
        gross_text = f"{format_amount_de(gross)} EUR" if gross is not None else "-"
        duplicate = f"#{doc.duplicate_of} ({doc.duplicate_reason})" if doc.is_duplicate else ""
        print(
            f"{doc.id:>4}  {doc.file_name:<28} {doc.fields.invoice_number or '-':<16} "
            f"{gross_text:>14}  {doc.status:<13} {duplicate}"
        )


if __name__ == "__main__":
    sys.exit(main())
