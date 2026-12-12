"""Watch the inbox and process files as they arrive.

Polling instead of file-system events: it needs no extra dependency, works the
same on network shares (where change notifications are unreliable), and the poll
interval doubles as the "has the copy finished?" check of ``StabilityTracker``.
"""

import logging
import threading
from collections.abc import Callable
from datetime import date

from autoinvoice.rpa.audit import LOGGER_NAME, AuditLog
from autoinvoice.rpa.workflow import (
    FileResult,
    StabilityTracker,
    WorkflowFolders,
    handle_file,
    inbox_files,
)
from autoinvoice.storage import InvoiceDatabase
from autoinvoice.validation.vies import VatIdChecker

logger = logging.getLogger(LOGGER_NAME)


def watch(
    folders: WorkflowFolders,
    db: InvoiceDatabase,
    *,
    interval: float = 5.0,
    max_cycles: int | None = None,
    stop: threading.Event | None = None,
    today: date | None = None,
    audit: AuditLog | None = None,
    on_result: Callable[[FileResult], None] | None = None,
    on_cycle: Callable[[int], None] | None = None,
    vat_checker: VatIdChecker | None = None,
) -> int:
    """Poll the inbox every ``interval`` seconds until stopped; return the cycles run.

    A file is handled once it has looked the same in two consecutive polls.
    ``max_cycles`` and ``stop`` end the loop (tests, services); Ctrl+C works too.
    """
    if interval < 0:
        raise ValueError(f"interval must not be negative, got {interval}")
    stop = stop or threading.Event()
    folders.ensure()
    tracker = StabilityTracker()
    logger.info("watching %s every %ss", folders.inbox, interval)

    cycles = 0
    while not stop.is_set() and (max_cycles is None or cycles < max_cycles):
        cycles += 1
        for path in tracker.ready(inbox_files(folders.inbox)):
            result = handle_file(
                path, folders, db, today=today, audit=audit, vat_checker=vat_checker
            )
            if on_result is not None:
                on_result(result)
        if on_cycle is not None:
            on_cycle(cycles)
        if max_cycles is None or cycles < max_cycles:
            stop.wait(interval)  # sleeps, but wakes up immediately when stop is set
    return cycles
