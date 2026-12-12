"""End-to-end processing of invoice files: extract -> parse -> validate.

A single broken file never stops a batch: it is reported with status ``FAILED``
and the error message, and the remaining files are processed normally.
"""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path

from autoinvoice.extraction import ExtractionError, ExtractionMethod, extract_text
from autoinvoice.extraction.document import SUPPORTED_SUFFIXES
from autoinvoice.parsing import InvoiceFields, parse_invoice_fields
from autoinvoice.validation import IssueCode, ValidationResult, normalize_vat_id, validate_invoice
from autoinvoice.validation.vies import VatIdChecker, ViesResult, apply_vies


class ProcessingStatus(StrEnum):
    VALID = "valid"  # no issues
    NEEDS_REVIEW = "needs_review"  # warnings only
    INVALID = "invalid"  # at least one error
    FAILED = "failed"  # the file could not be read


@dataclass(frozen=True, slots=True)
class ProcessedInvoice:
    source: Path
    method: ExtractionMethod | None
    text: str
    fields: InvoiceFields
    validation: ValidationResult
    error: str | None = None
    vies: ViesResult | None = None  # None: the online check was off or not applicable

    @property
    def status(self) -> ProcessingStatus:
        if self.error is not None:
            return ProcessingStatus.FAILED
        if self.validation.errors:
            return ProcessingStatus.INVALID
        if self.validation.warnings:
            return ProcessingStatus.NEEDS_REVIEW
        return ProcessingStatus.VALID


def process_document(
    path: str | Path, *, today: date | None = None, vat_checker: VatIdChecker | None = None
) -> ProcessedInvoice:
    """Extract, parse and validate one invoice file.

    With ``vat_checker`` (the optional online VIES check), a supplier VAT ID that
    passed the offline check is also looked up; nothing else is ever sent.
    """
    path = Path(path)
    try:
        extracted = extract_text(path)
    except (ExtractionError, FileNotFoundError) as exc:
        return ProcessedInvoice(
            source=path,
            method=None,
            text="",
            fields=InvoiceFields(),
            validation=ValidationResult(()),
            error=str(exc),
        )

    fields = parse_invoice_fields(extracted.text)
    validation = validate_invoice(fields, today=today)
    vies = None
    offline_invalid = any(i.code is IssueCode.INVALID_VAT_ID for i in validation.issues)
    if vat_checker is not None and fields.supplier_vat_id and not offline_invalid:
        vies = vat_checker.check(normalize_vat_id(fields.supplier_vat_id))
        validation = apply_vies(validation, vies)
    return ProcessedInvoice(
        source=path,
        method=extracted.method,
        text=extracted.text,
        fields=fields,
        validation=validation,
        vies=vies,
    )


def process_folder(
    folder: str | Path, *, today: date | None = None, vat_checker: VatIdChecker | None = None
) -> list[ProcessedInvoice]:
    """Process every supported file directly inside ``folder``, sorted by name."""
    folder = Path(folder)
    if not folder.is_dir():
        raise NotADirectoryError(f"not a folder: {folder}")

    files = sorted(
        p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_SUFFIXES
    )
    return [process_document(path, today=today, vat_checker=vat_checker) for path in files]
