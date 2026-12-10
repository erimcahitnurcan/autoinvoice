"""Ingest invoice files into the database with two-level duplicate detection.

1. Same file (identical SHA-256): skipped before any processing, so re-running a
   folder is safe and never repeats slow OCR (idempotent ingestion).
2. Same invoice in a different file (supplier VAT ID + invoice number): stored but
   linked to the original. A different gross total under the same number is flagged
   as a conflict, because it can indicate a corrected or a fraudulent invoice.
"""

import hashlib
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path

from autoinvoice.extraction.document import SUPPORTED_SUFFIXES
from autoinvoice.pipeline import ProcessedInvoice, ProcessingStatus, process_document
from autoinvoice.storage import DuplicateReason, InvoiceDatabase, StoredDocument

_CHUNK_SIZE = 64 * 1024


class IngestAction(StrEnum):
    STORED = "stored"  # new document saved
    DUPLICATE = "duplicate"  # saved and linked to an earlier document
    SKIPPED = "skipped"  # this exact file was already ingested


@dataclass(frozen=True, slots=True)
class IngestOutcome:
    path: Path
    action: IngestAction
    document_id: int
    status: ProcessingStatus
    duplicate_of: int | None = None
    duplicate_reason: DuplicateReason | None = None


def sha256_file(path: str | Path) -> str:
    """SHA-256 of the file content, read in chunks so large scans use little memory."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as file:
        while chunk := file.read(_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def ingest_file(
    path: str | Path, db: InvoiceDatabase, *, today: date | None = None
) -> IngestOutcome:
    """Process one file and store the result, unless the same file was stored before."""
    path = Path(path)
    file_hash = sha256_file(path)

    existing = db.find_by_sha256(file_hash)
    if existing is not None:
        return IngestOutcome(path, IngestAction.SKIPPED, existing.id, existing.status)

    processed = process_document(path, today=today)
    original = _find_original(processed, db)
    reason = _duplicate_reason(processed, original) if original else None

    document_id = db.save(
        processed,
        file_sha256=file_hash,
        duplicate_of=original.id if original else None,
        duplicate_reason=reason,
    )
    return IngestOutcome(
        path=path,
        action=IngestAction.DUPLICATE if original else IngestAction.STORED,
        document_id=document_id,
        status=processed.status,
        duplicate_of=original.id if original else None,
        duplicate_reason=reason,
    )


def ingest_folder(
    folder: str | Path, db: InvoiceDatabase, *, today: date | None = None
) -> list[IngestOutcome]:
    """Ingest every supported file directly inside ``folder``, sorted by name."""
    folder = Path(folder)
    if not folder.is_dir():
        raise NotADirectoryError(f"not a folder: {folder}")
    files = sorted(
        p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_SUFFIXES
    )
    return [ingest_file(path, db, today=today) for path in files]


def _find_original(processed: ProcessedInvoice, db: InvoiceDatabase) -> StoredDocument | None:
    fields = processed.fields
    if processed.error or not fields.supplier_vat_id or not fields.invoice_number:
        return None
    return db.find_original(fields.supplier_vat_id, fields.invoice_number)


def _duplicate_reason(processed: ProcessedInvoice, original: StoredDocument) -> DuplicateReason:
    if processed.fields.gross_total == original.fields.gross_total:
        return DuplicateReason.SAME_INVOICE
    return DuplicateReason.CONFLICTING_AMOUNT
