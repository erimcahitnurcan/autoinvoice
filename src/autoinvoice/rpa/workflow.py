"""Process the inbox and move every file to the folder that matches its result.

One pass (``run_once``) is safe to repeat and safe to interrupt:

* The database is written before the file is moved. If the program stops in
  between, the next pass finds the file already stored *at the same path* and
  only finishes the move ("recovered"), instead of calling it a duplicate.
* A file that cannot be moved (e.g. still open in another program) or meets a busy
  database stays in the inbox and is retried on the next pass. Any other error moves
  it to failed/, so one malformed file can never block the bot forever.
* Files in the target folders are never overwritten.
"""

import logging
import os
import sqlite3
import time
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path

from autoinvoice.extraction.document import SUPPORTED_SUFFIXES
from autoinvoice.ingest import IngestAction, ingest_file
from autoinvoice.pipeline import ProcessingStatus
from autoinvoice.rpa.audit import LOGGER_NAME, AuditLog
from autoinvoice.storage import DuplicateReason, InvoiceDatabase
from autoinvoice.validation.vies import VatIdChecker

logger = logging.getLogger(LOGGER_NAME)

# Errors that go away by themselves; everything else moves the file to failed/.
_TRANSIENT_ERRORS = (OSError, sqlite3.OperationalError)

# Files that are still being written by a browser, an e-mail client or Office.
_TEMPORARY_SUFFIXES = frozenset({".tmp", ".part", ".partial", ".crdownload", ".download"})
_TEMPORARY_PREFIXES = ("~$", ".")


class Destination(StrEnum):
    PROCESSED = "processed"  # valid, ready for payment
    REVIEW = "review"  # needs a human: validation errors, warnings, conflicting duplicate
    DUPLICATES = "duplicates"  # the same invoice or the same file was received before
    FAILED = "failed"  # unreadable or not an invoice file type


@dataclass(frozen=True, slots=True)
class WorkflowFolders:
    inbox: Path
    processed: Path
    review: Path
    duplicates: Path
    failed: Path

    @classmethod
    def under(cls, root: str | Path, *, inbox: str | Path) -> "WorkflowFolders":
        root = Path(root)
        return cls(Path(inbox), *(root / d.value for d in Destination))

    def folder_for(self, destination: Destination) -> Path:
        return getattr(self, destination.value)

    def ensure(self) -> None:
        for folder in (self.inbox, *(self.folder_for(d) for d in Destination)):
            folder.mkdir(parents=True, exist_ok=True)


@dataclass(frozen=True, slots=True)
class FileResult:
    source: Path
    destination: Destination
    target: Path | None  # None if the file could not be moved
    document_id: int | None = None
    action: IngestAction | None = None
    status: ProcessingStatus | None = None
    note: str = ""
    error: str | None = None


class StabilityTracker:
    """Reports a file as ready only once its size and mtime stopped changing.

    A file that is still being copied into the inbox changes between two looks;
    processing it then would read a truncated PDF.
    """

    def __init__(self) -> None:
        self._previous: dict[Path, tuple[int, int]] = {}

    def ready(self, paths: list[Path]) -> list[Path]:
        current: dict[Path, tuple[int, int]] = {}
        for path in paths:
            try:
                stat = path.stat()
            except FileNotFoundError:  # removed in the meantime
                continue
            current[path] = (stat.st_size, stat.st_mtime_ns)
        stable = [p for p, signature in current.items() if self._previous.get(p) == signature]
        self._previous = current
        return stable


def inbox_files(inbox: Path) -> list[Path]:
    """Files directly in the inbox, without temporary files, sorted by name."""
    return sorted(
        path
        for path in inbox.iterdir()
        if path.is_file()
        and not path.name.startswith(_TEMPORARY_PREFIXES)
        and path.suffix.lower() not in _TEMPORARY_SUFFIXES
    )


def run_once(
    folders: WorkflowFolders,
    db: InvoiceDatabase,
    *,
    today: date | None = None,
    audit: AuditLog | None = None,
    settle_seconds: float = 1.0,
    vat_checker: VatIdChecker | None = None,
) -> list[FileResult]:
    """Handle every stable file in the inbox once (for scheduled runs)."""
    folders.ensure()
    tracker = StabilityTracker()
    tracker.ready(inbox_files(folders.inbox))
    if settle_seconds:
        time.sleep(settle_seconds)
    ready = tracker.ready(inbox_files(folders.inbox))
    return [
        handle_file(path, folders, db, today=today, audit=audit, vat_checker=vat_checker)
        for path in ready
    ]


def handle_file(
    path: Path,
    folders: WorkflowFolders,
    db: InvoiceDatabase,
    *,
    today: date | None = None,
    audit: AuditLog | None = None,
    vat_checker: VatIdChecker | None = None,
) -> FileResult:
    """Process one inbox file, move it and record the decision. Never raises."""
    try:
        result = _process_and_move(path, folders, db, today, vat_checker)
    except _TRANSIENT_ERRORS as exc:  # file locked, database busy: retry on the next pass
        result = FileResult(path, Destination.FAILED, None, error=f"{type(exc).__name__}: {exc}")
    except Exception as exc:  # anything else: a poison file must not be retried forever
        logger.exception("unexpected error with %s", path.name)
        result = _move(
            path, folders, Destination.FAILED, note=f"unexpected error: {type(exc).__name__}: {exc}"
        )

    if result.error:
        logger.warning("%s: left in inbox (%s)", path.name, result.error)
    else:
        logger.info(
            "%s -> %s/%s%s",
            path.name,
            result.destination,
            result.target.name if result.target else "-",
            f" ({result.note})" if result.note else "",
        )
    if audit is not None:
        audit.record(
            file=path.name,
            destination=result.destination,
            target=result.target,
            document_id=result.document_id,
            action=result.action,
            status=result.status,
            note=result.note,
            error=result.error,
        )
    return result


def move_unique(source: Path, folder: Path) -> Path:
    """Move ``source`` into ``folder``; add " (1)", " (2)" ... instead of overwriting."""
    folder.mkdir(parents=True, exist_ok=True)
    counter = 0
    while True:
        suffix = f" ({counter})" if counter else ""
        target = folder / f"{source.stem}{suffix}{source.suffix}"
        if not target.exists():
            source.rename(target)  # same drive; on Windows rename never overwrites
            return target
        counter += 1


def _process_and_move(
    path: Path,
    folders: WorkflowFolders,
    db: InvoiceDatabase,
    today: date | None,
    vat_checker: VatIdChecker | None = None,
) -> FileResult:
    if path.suffix.lower() not in SUPPORTED_SUFFIXES:
        return _move(path, folders, Destination.FAILED, note="unsupported file type")

    outcome = ingest_file(path, db, today=today, vat_checker=vat_checker)
    stored = db.get(outcome.document_id)
    note, update_location = "", True

    if outcome.action is IngestAction.SKIPPED:
        if _same_file(Path(stored.file_path), path):
            note = "recovered: stored earlier, now moved"
            destination = _destination(stored.status, stored.duplicate_reason)
        else:
            note = f"identical file already stored as document #{stored.id}"
            destination, update_location = Destination.DUPLICATES, False
    else:
        destination = _destination(outcome.status, outcome.duplicate_reason)
        if outcome.duplicate_of is not None:
            note = f"{outcome.duplicate_reason} of document #{outcome.duplicate_of}"

    result = _move(
        path,
        folders,
        destination,
        note=note,
        document_id=outcome.document_id,
        action=outcome.action,
        status=stored.status,
    )
    if result.target is not None and update_location:
        db.update_file_location(outcome.document_id, result.target)
    return result


def _destination(status: ProcessingStatus, reason: DuplicateReason | None) -> Destination:
    if reason is DuplicateReason.SAME_INVOICE:
        return Destination.DUPLICATES
    if reason in (DuplicateReason.CONFLICTING_AMOUNT, DuplicateReason.POSSIBLE_DUPLICATE):
        return Destination.REVIEW  # not certain to be the same invoice: a human must decide
    return {
        ProcessingStatus.VALID: Destination.PROCESSED,
        ProcessingStatus.NEEDS_REVIEW: Destination.REVIEW,
        ProcessingStatus.INVALID: Destination.REVIEW,
        ProcessingStatus.FAILED: Destination.FAILED,
    }[status]


def _move(path: Path, folders: WorkflowFolders, destination: Destination, **fields) -> FileResult:
    try:
        target = move_unique(path, folders.folder_for(destination))
    except OSError as exc:  # e.g. the file is still open in another program
        return FileResult(path, destination, None, error=str(exc), **fields)
    return FileResult(path, destination, target, **fields)


def _same_file(a: Path, b: Path) -> bool:
    return os.path.normcase(a.resolve()) == os.path.normcase(b.resolve())
