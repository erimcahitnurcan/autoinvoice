"""SQLite persistence for processed invoices.

Design decisions:

* Money is stored as INTEGER cents. SQLite has no decimal type and REAL would
  introduce float rounding errors; integer cents stay exact, even in ``SUM()``.
* The VAT rate is stored as TEXT (``"0.19"``) and dates as ISO TEXT (``"2026-11-03"``).
* Every query uses ``?`` placeholders, so text read from an invoice can never be
  executed as SQL.
* ``PRAGMA user_version`` records the schema version for future migrations.
"""

import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import Self

from autoinvoice.parsing import InvoiceFields
from autoinvoice.pipeline import ProcessedInvoice, ProcessingStatus
from autoinvoice.validation import IssueCode, Severity, ValidationIssue, normalize_vat_id
from autoinvoice.validation.vies import ViesStatus

# 2: invoice_number_key ignores separators and leading zeros; 3: VIES results and cache
SCHEMA_VERSION = 3

_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id                  INTEGER PRIMARY KEY,
    file_name           TEXT    NOT NULL,
    file_path           TEXT    NOT NULL,
    file_sha256         TEXT    NOT NULL,
    processed_at        TEXT    NOT NULL,
    method              TEXT,
    status              TEXT    NOT NULL,
    error               TEXT,
    invoice_number      TEXT,
    invoice_number_key  TEXT,
    invoice_date        TEXT,
    due_date            TEXT,
    supplier_name       TEXT,
    supplier_vat_id     TEXT,
    net_total_cents     INTEGER,
    vat_rate            TEXT,
    vat_amount_cents    INTEGER,
    gross_total_cents   INTEGER,
    currency            TEXT,
    duplicate_of        INTEGER REFERENCES documents(id),
    duplicate_reason    TEXT,
    vies_status         TEXT,
    vies_checked_at     TEXT,
    CHECK ((duplicate_of IS NULL) = (duplicate_reason IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_documents_sha256 ON documents(file_sha256);
CREATE INDEX IF NOT EXISTS idx_documents_invoice_key
    ON documents(supplier_vat_id, invoice_number_key);
CREATE INDEX IF NOT EXISTS idx_documents_similar
    ON documents(supplier_vat_id, invoice_date, gross_total_cents);

CREATE TABLE IF NOT EXISTS issues (
    id           INTEGER PRIMARY KEY,
    document_id  INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    code         TEXT    NOT NULL,
    severity     TEXT    NOT NULL,
    field        TEXT    NOT NULL,
    message      TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_issues_document ON issues(document_id);

-- Cache of definite VIES answers (registered or not); "unavailable" is never stored.
CREATE TABLE IF NOT EXISTS vies_checks (
    vat_id      TEXT    PRIMARY KEY,
    registered  INTEGER NOT NULL,
    checked_at  TEXT    NOT NULL
);
"""


class DuplicateReason(StrEnum):
    SAME_INVOICE = "same_invoice"  # same supplier VAT ID, number and gross total
    CONFLICTING_AMOUNT = "conflicting_amount"  # same supplier and number, different total
    # Different number, but same supplier, invoice date and gross total: probably the
    # same invoice sent again with a reformatted number. A human must decide.
    POSSIBLE_DUPLICATE = "possible_duplicate"


@dataclass(frozen=True, slots=True)
class StoredDocument:
    id: int
    file_name: str
    file_path: str
    file_sha256: str
    processed_at: datetime
    method: str | None
    status: ProcessingStatus
    error: str | None
    fields: InvoiceFields
    duplicate_of: int | None
    duplicate_reason: DuplicateReason | None
    vies_status: ViesStatus | None = None
    vies_checked_at: datetime | None = None

    @property
    def is_duplicate(self) -> bool:
        return self.duplicate_of is not None


_LEADING_ZEROS = re.compile(r"(?<!\d)0+(?=\d)", re.ASCII)
_NOT_ALNUM = re.compile(r"[^0-9A-Z]")


def invoice_number_key(number: str) -> str:
    """Comparison key for invoice numbers, robust against reformatting.

    Upper case, leading zeros of every digit group dropped, then every separator
    removed: "RE-2026-00500", "re-2026/500" and "RE2026-500" all become "RE2026500",
    while "RE-2026-00050" stays different. Zeros are dropped before the separators,
    so a number whose groups merge ("RE202600500") gets another key; the
    possible-duplicate check (same supplier, date and total) catches that case.
    """
    return _NOT_ALNUM.sub("", _LEADING_ZEROS.sub("", number.upper()))


class InvoiceDatabase:
    """Repository for processed invoices. Use as a context manager."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        try:
            self.connection.row_factory = sqlite3.Row
            self.connection.execute("PRAGMA foreign_keys = ON")
            self._migrate()
        except Exception:
            self.connection.close()  # do not leak the file handle if setup fails
            raise

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self.connection.close()

    @contextmanager
    def exclusive(self) -> Iterator[None]:
        """Hold SQLite's write lock, so a check followed by an insert is atomic.

        Other processes (the RPA bot, the dashboard) wait at their own ``exclusive()``
        until this block ends. ``save()`` inside the block commits it, so make the
        save the last step. Keep the block short: never run OCR inside it.
        """
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.connection.rollback()
            raise
        if self.connection.in_transaction:
            self.connection.commit()

    # --- writing ---------------------------------------------------------------------

    def save(
        self,
        processed: ProcessedInvoice,
        *,
        file_sha256: str,
        duplicate_of: int | None = None,
        duplicate_reason: DuplicateReason | None = None,
    ) -> int:
        """Store a processed invoice and its issues; return the new document id."""
        f = processed.fields
        with self.connection:  # one transaction: document and issues, or nothing
            cursor = self.connection.execute(
                """
                INSERT INTO documents (
                    file_name, file_path, file_sha256, processed_at, method, status, error,
                    invoice_number, invoice_number_key, invoice_date, due_date,
                    supplier_name, supplier_vat_id, net_total_cents, vat_rate,
                    vat_amount_cents, gross_total_cents, currency,
                    duplicate_of, duplicate_reason, vies_status, vies_checked_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    processed.source.name,
                    str(processed.source),
                    file_sha256,
                    datetime.now(UTC).isoformat(timespec="seconds"),
                    processed.method,
                    processed.status,
                    processed.error,
                    f.invoice_number,
                    invoice_number_key(f.invoice_number) if f.invoice_number else None,
                    _date_to_text(f.invoice_date),
                    _date_to_text(f.due_date),
                    f.supplier_name,
                    normalize_vat_id(f.supplier_vat_id) if f.supplier_vat_id else None,
                    _to_cents(f.net_total),
                    str(f.vat_rate) if f.vat_rate is not None else None,
                    _to_cents(f.vat_amount),
                    _to_cents(f.gross_total),
                    f.currency,
                    duplicate_of,
                    duplicate_reason,
                    processed.vies.status if processed.vies else None,
                    processed.vies.checked_at.isoformat() if processed.vies else None,
                ),
            )
            document_id = cursor.lastrowid
            self.connection.executemany(
                "INSERT INTO issues (document_id, code, severity, field, message)"
                " VALUES (?, ?, ?, ?, ?)",
                [
                    (document_id, i.code, i.severity, i.field, i.message)
                    for i in processed.validation.issues
                ],
            )
        assert document_id is not None
        return document_id

    def update_file_location(self, document_id: int, path: str | Path) -> None:
        """Record that the document's file was moved (e.g. by the RPA workflow)."""
        path = Path(path)
        with self.connection:
            cursor = self.connection.execute(
                "UPDATE documents SET file_path = ?, file_name = ? WHERE id = ?",
                (str(path), path.name, document_id),
            )
        if cursor.rowcount == 0:
            raise KeyError(f"no document with id {document_id}")

    # --- reading ---------------------------------------------------------------------

    def get(self, document_id: int) -> StoredDocument:
        row = self.connection.execute(
            "SELECT * FROM documents WHERE id = ?", (document_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"no document with id {document_id}")
        return _row_to_document(row)

    def list_documents(self) -> list[StoredDocument]:
        rows = self.connection.execute("SELECT * FROM documents ORDER BY id").fetchall()
        return [_row_to_document(row) for row in rows]

    def issues_for(self, document_id: int) -> list[ValidationIssue]:
        rows = self.connection.execute(
            "SELECT code, severity, field, message FROM issues WHERE document_id = ? ORDER BY id",
            (document_id,),
        ).fetchall()
        return [
            ValidationIssue(IssueCode(r["code"]), Severity(r["severity"]), r["field"], r["message"])
            for r in rows
        ]

    def get_vies_check(self, vat_id: str) -> tuple[bool, datetime] | None:
        """Cached VIES answer for a normalised VAT ID: (registered, checked at), or None."""
        row = self.connection.execute(
            "SELECT registered, checked_at FROM vies_checks WHERE vat_id = ?", (vat_id,)
        ).fetchone()
        if row is None:
            return None
        return bool(row["registered"]), datetime.fromisoformat(row["checked_at"])

    def save_vies_check(self, vat_id: str, registered: bool, checked_at: datetime) -> None:
        """Store or replace the cached VIES answer for a normalised VAT ID."""
        with self.connection:
            self.connection.execute(
                "INSERT INTO vies_checks (vat_id, registered, checked_at) VALUES (?, ?, ?) "
                "ON CONFLICT(vat_id) DO UPDATE SET "
                "registered = excluded.registered, checked_at = excluded.checked_at",
                (vat_id, int(registered), checked_at.isoformat()),
            )

    def find_by_sha256(self, file_sha256: str) -> StoredDocument | None:
        row = self.connection.execute(
            "SELECT * FROM documents WHERE file_sha256 = ? ORDER BY id LIMIT 1", (file_sha256,)
        ).fetchone()
        return _row_to_document(row) if row else None

    def find_similar(
        self, supplier_vat_id: str, invoice_date: date, gross_total: Decimal
    ) -> StoredDocument | None:
        """The first original, readable document with this supplier, date and gross total."""
        row = self.connection.execute(
            """
            SELECT * FROM documents
            WHERE supplier_vat_id = ? AND invoice_date = ? AND gross_total_cents = ?
              AND duplicate_of IS NULL AND status != ?
            ORDER BY id LIMIT 1
            """,
            (
                normalize_vat_id(supplier_vat_id),
                _date_to_text(invoice_date),
                _to_cents(gross_total),
                ProcessingStatus.FAILED,
            ),
        ).fetchone()
        return _row_to_document(row) if row else None

    def find_original(self, supplier_vat_id: str, invoice_number: str) -> StoredDocument | None:
        """The first non-duplicate, readable document with this supplier and invoice number."""
        row = self.connection.execute(
            """
            SELECT * FROM documents
            WHERE supplier_vat_id = ? AND invoice_number_key = ?
              AND duplicate_of IS NULL AND status != ?
            ORDER BY id LIMIT 1
            """,
            (
                normalize_vat_id(supplier_vat_id),
                invoice_number_key(invoice_number),
                ProcessingStatus.FAILED,
            ),
        ).fetchone()
        return _row_to_document(row) if row else None

    # --- schema ----------------------------------------------------------------------

    def _migrate(self) -> None:
        version = self.connection.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RuntimeError(
                f"{self.path} uses schema version {version}, newer than this program "
                f"({SCHEMA_VERSION})"
            )
        if version < SCHEMA_VERSION:
            with self.connection:
                self.connection.executescript(_SCHEMA)
                if 0 < version < 2:  # keys were stored with the old, weaker normalisation
                    rows = self.connection.execute(
                        "SELECT id, invoice_number FROM documents WHERE invoice_number IS NOT NULL"
                    ).fetchall()
                    self.connection.executemany(
                        "UPDATE documents SET invoice_number_key = ? WHERE id = ?",
                        [(invoice_number_key(r["invoice_number"]), r["id"]) for r in rows],
                    )
                if 0 < version < 3:  # CREATE TABLE IF NOT EXISTS leaves old tables alone
                    columns = {
                        row["name"]
                        for row in self.connection.execute("PRAGMA table_info(documents)")
                    }
                    for column in ("vies_status", "vies_checked_at"):
                        if column not in columns:
                            self.connection.execute(
                                f"ALTER TABLE documents ADD COLUMN {column} TEXT"  # constant
                            )
                self.connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def _to_cents(amount: Decimal | None) -> int | None:
    return None if amount is None else int((amount * 100).to_integral_exact())


def _from_cents(cents: int | None) -> Decimal | None:
    return None if cents is None else Decimal(cents).scaleb(-2)


def _date_to_text(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _text_to_date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _row_to_document(row: sqlite3.Row) -> StoredDocument:
    return StoredDocument(
        id=row["id"],
        file_name=row["file_name"],
        file_path=row["file_path"],
        file_sha256=row["file_sha256"],
        processed_at=datetime.fromisoformat(row["processed_at"]),
        method=row["method"],
        status=ProcessingStatus(row["status"]),
        error=row["error"],
        fields=InvoiceFields(
            invoice_number=row["invoice_number"],
            invoice_date=_text_to_date(row["invoice_date"]),
            due_date=_text_to_date(row["due_date"]),
            supplier_name=row["supplier_name"],
            supplier_vat_id=row["supplier_vat_id"],
            net_total=_from_cents(row["net_total_cents"]),
            vat_rate=Decimal(row["vat_rate"]) if row["vat_rate"] is not None else None,
            vat_amount=_from_cents(row["vat_amount_cents"]),
            gross_total=_from_cents(row["gross_total_cents"]),
            currency=row["currency"],
        ),
        duplicate_of=row["duplicate_of"],
        duplicate_reason=(
            DuplicateReason(row["duplicate_reason"]) if row["duplicate_reason"] else None
        ),
        vies_status=ViesStatus(row["vies_status"]) if row["vies_status"] else None,
        vies_checked_at=(
            datetime.fromisoformat(row["vies_checked_at"]) if row["vies_checked_at"] else None
        ),
    )
