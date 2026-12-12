"""End-to-end processing of invoice files: extract -> parse -> validate.

A single broken file never stops a batch: it is reported with status ``FAILED``
and the error message, and the remaining files are processed normally.
"""

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path

from autoinvoice.einvoice import (
    CreditNoteError,
    EInvoiceError,
    EInvoiceSyntax,
    find_embedded_invoice,
    read_e_invoice,
)
from autoinvoice.extraction import ExtractionError, ExtractionMethod, extract_text, limits
from autoinvoice.extraction.document import E_INVOICE_SUFFIXES, SUPPORTED_SUFFIXES
from autoinvoice.parsing import InvoiceFields, parse_invoice_fields
from autoinvoice.validation import (
    IssueCode,
    Severity,
    ValidationIssue,
    ValidationResult,
    normalize_vat_id,
    validate_invoice,
)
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
        method, text, fields, notes = _read(path)
    except (ExtractionError, FileNotFoundError) as exc:
        return ProcessedInvoice(
            source=path,
            method=None,
            text="",
            fields=InvoiceFields(),
            validation=ValidationResult(()),
            error=str(exc),
        )

    validation = validate_invoice(fields, today=today)
    validation = ValidationResult(validation.issues + notes)
    vies = None
    offline_invalid = any(i.code is IssueCode.INVALID_VAT_ID for i in validation.issues)
    if vat_checker is not None and fields.supplier_vat_id and not offline_invalid:
        vies = vat_checker.check(normalize_vat_id(fields.supplier_vat_id))
        validation = apply_vies(validation, vies)
    return ProcessedInvoice(
        source=path,
        method=method,
        text=text,
        fields=fields,
        validation=validation,
        vies=vies,
    )


_SYNTAX_METHODS = {
    EInvoiceSyntax.UBL: ExtractionMethod.XRECHNUNG_UBL,
    EInvoiceSyntax.CII: ExtractionMethod.XRECHNUNG_CII,
}


def _read(
    path: Path,
) -> tuple[ExtractionMethod, str, InvoiceFields, tuple[ValidationIssue, ...]]:
    """Method, text, fields and extra issues of one file.

    E-invoice XML is read as data. A PDF is checked for embedded invoice XML
    (ZUGFeRD / Factur-X), which wins over its text; if that XML exists but cannot
    be used, the text is parsed as usual and a warning says why. A credit note is
    never parsed as an invoice, embedded or not.

    Raises:
        ExtractionError, FileNotFoundError: the file cannot be read at all.
    """
    if path.suffix.lower() in E_INVOICE_SUFFIXES:
        if not path.is_file():
            raise FileNotFoundError(f"file not found: {path}")
        limits.check_file_size(path)
        data = path.read_bytes()
        invoice = read_e_invoice(data)
        return _SYNTAX_METHODS[invoice.syntax], data.decode("utf-8", "replace"), invoice.fields, ()

    extracted = extract_text(path)
    if path.suffix.lower() == ".pdf":
        try:
            embedded = find_embedded_invoice(path)
            if embedded is not None:
                fields = read_e_invoice(embedded).fields
                return ExtractionMethod.ZUGFERD, extracted.text, fields, ()
        except CreditNoteError:
            raise
        except EInvoiceError as exc:
            note = ValidationIssue(
                IssueCode.E_INVOICE_NOT_USED,
                Severity.WARNING,
                "file",
                f"embedded e-invoice not used: {exc}",
            )
            return extracted.method, extracted.text, parse_invoice_fields(extracted.text), (note,)
    return extracted.method, extracted.text, parse_invoice_fields(extracted.text), ()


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
