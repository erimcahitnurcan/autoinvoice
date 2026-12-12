"""RPA workflow: process invoices from the inbox and file them by result.

Usage (from the project root, with the virtual environment active):

    python scripts/run_workflow.py              # watch data/input until Ctrl+C
    python scripts/run_workflow.py --once       # one pass, e.g. from the Task Scheduler
    python scripts/run_workflow.py --interval 10 --inbox C:/Invoices/Inbox
    python scripts/run_workflow.py --vies       # also check VAT IDs online (EU VIES)

Results are moved to data/output/{processed,review,duplicates,failed}; the log
and the audit trail are written to data/output/logs/.
"""

import argparse
import sys
from collections import Counter
from pathlib import Path

from autoinvoice.rpa import AuditLog, Destination, WorkflowFolders, configure_logging, run_once
from autoinvoice.rpa.watcher import watch
from autoinvoice.storage import InvoiceDatabase
from autoinvoice.validation.vies import CachedViesChecker, ViesClient

# Defaults relative to the project, not to the current folder: the Windows Task
# Scheduler starts programs in C:\Windows\System32.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INBOX = PROJECT_ROOT / "data" / "input"
DEFAULT_OUT = PROJECT_ROOT / "data" / "output"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the AutoInvoice RPA workflow.")
    parser.add_argument("--inbox", type=Path, default=DEFAULT_INBOX)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="root of the result folders")
    parser.add_argument("--db", type=Path, help="default: <out>/autoinvoice.db")
    parser.add_argument("--once", action="store_true", help="one pass instead of watching")
    parser.add_argument("--interval", type=float, default=5.0, help="seconds between polls")
    parser.add_argument(
        "--vies", action="store_true", help="check supplier VAT IDs online in EU VIES (off)"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    db_path = args.db or args.out / "autoinvoice.db"
    logger = configure_logging(args.out / "logs" / "autoinvoice.log")
    audit = AuditLog(args.out / "logs" / "audit.jsonl")
    folders = WorkflowFolders.under(args.out, inbox=args.inbox)

    with InvoiceDatabase(db_path) as db:
        vat_checker = CachedViesChecker(ViesClient(), db) if args.vies else None
        logger.info("VIES check: %s", "on" if vat_checker else "off")
        if args.once:
            results = run_once(folders, db, audit=audit, vat_checker=vat_checker)
            counts = Counter(r.destination for r in results if not r.error)
            errors = sum(1 for r in results if r.error)
            summary = ", ".join(f"{d}: {counts.get(d, 0)}" for d in Destination)
            logger.info(
                "pass finished: %d files (%s, left in inbox: %d)", len(results), summary, errors
            )
            return 1 if errors else 0

        try:
            watch(folders, db, interval=args.interval, audit=audit, vat_checker=vat_checker)
        except KeyboardInterrupt:
            logger.info("stopped by user")
    return 0


if __name__ == "__main__":
    sys.exit(main())
