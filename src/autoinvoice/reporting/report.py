"""Collect report data from the database: one entry per document plus a summary.

"Payable" invoices are the ones accounts payable would actually pay: readable,
without validation errors (warnings are fine) and not a duplicate of another one.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from autoinvoice.pipeline import ProcessingStatus
from autoinvoice.storage import InvoiceDatabase, StoredDocument
from autoinvoice.validation import ValidationIssue

_PAYABLE_STATUSES = frozenset({ProcessingStatus.VALID, ProcessingStatus.NEEDS_REVIEW})
_ZERO = Decimal("0")


@dataclass(frozen=True, slots=True)
class ReportEntry:
    document: StoredDocument
    issues: tuple[ValidationIssue, ...]

    @property
    def is_payable(self) -> bool:
        return (
            self.document.status in _PAYABLE_STATUSES
            and not self.document.is_duplicate
            and self.document.fields.gross_total is not None
        )


@dataclass(frozen=True, slots=True)
class SupplierTotal:
    name: str
    vat_id: str | None
    invoice_count: int
    gross_total: Decimal


@dataclass(frozen=True, slots=True)
class ReportSummary:
    total_documents: int
    status_counts: dict[ProcessingStatus, int]
    duplicates: int
    payable_count: int
    payable_net: Decimal
    payable_vat: Decimal
    payable_gross: Decimal
    suppliers: tuple[SupplierTotal, ...]


@dataclass(frozen=True, slots=True)
class Report:
    generated_at: datetime
    entries: tuple[ReportEntry, ...]
    summary: ReportSummary


def build_report(db: InvoiceDatabase, *, generated_at: datetime | None = None) -> Report:
    """Read every stored document with its issues and compute the summary."""
    entries = tuple(
        ReportEntry(document=doc, issues=tuple(db.issues_for(doc.id)))
        for doc in db.list_documents()
    )
    return Report(
        generated_at=generated_at or datetime.now(UTC),
        entries=entries,
        summary=_summarize(entries),
    )


def _summarize(entries: tuple[ReportEntry, ...]) -> ReportSummary:
    status_counts = dict.fromkeys(ProcessingStatus, 0)
    for entry in entries:
        status_counts[entry.document.status] += 1

    payable = [entry.document for entry in entries if entry.is_payable]
    return ReportSummary(
        total_documents=len(entries),
        status_counts=status_counts,
        duplicates=sum(1 for entry in entries if entry.document.is_duplicate),
        payable_count=len(payable),
        payable_net=sum((d.fields.net_total or _ZERO for d in payable), _ZERO),
        payable_vat=sum((d.fields.vat_amount or _ZERO for d in payable), _ZERO),
        payable_gross=sum((d.fields.gross_total or _ZERO for d in payable), _ZERO),
        suppliers=_supplier_totals(payable),
    )


def _supplier_totals(payable: list[StoredDocument]) -> tuple[SupplierTotal, ...]:
    # Group by VAT ID when known (names vary in spelling), otherwise by name.
    groups: dict[str, list[StoredDocument]] = defaultdict(list)
    for doc in payable:
        key = doc.fields.supplier_vat_id or doc.fields.supplier_name or "(unknown)"
        groups[key].append(doc)

    totals = [
        SupplierTotal(
            name=docs[0].fields.supplier_name or "(unknown)",
            vat_id=docs[0].fields.supplier_vat_id,
            invoice_count=len(docs),
            gross_total=sum((d.fields.gross_total or _ZERO for d in docs), _ZERO),
        )
        for docs in groups.values()
    ]
    return tuple(sorted(totals, key=lambda s: (-s.gross_total, s.name)))
