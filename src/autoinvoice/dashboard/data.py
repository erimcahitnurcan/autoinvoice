"""Data preparation for the dashboard.

Everything here is plain Python and pandas, so it is unit-tested without
starting Streamlit; ``app.py`` only lays the results out.
"""

import io
import os
import tempfile
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pymupdf
from PIL import Image, ImageOps

from autoinvoice.extraction import limits
from autoinvoice.extraction.document import E_INVOICE_SUFFIXES, IMAGE_SUFFIXES
from autoinvoice.formatting import format_amount_de, format_date_de
from autoinvoice.pipeline import ProcessingStatus
from autoinvoice.reporting import (
    Report,
    ReportEntry,
    write_excel_report,
    write_invoices_csv,
    write_issues_csv,
)
from autoinvoice.validation import IssueCode, Severity

EXTRACTION_FAILED = "Extraction failed"

# Issue codes grouped into the categories a reviewer thinks in.
ISSUE_CATEGORIES: dict[IssueCode, str] = {
    IssueCode.MISSING_FIELD: "Missing fields",
    IssueCode.INVALID_VAT_ID: "VAT ID",
    IssueCode.UNVERIFIED_VAT_ID: "VAT ID",
    IssueCode.VAT_AMOUNT_MISMATCH: "VAT amount and rate",
    IssueCode.UNUSUAL_VAT_RATE: "VAT amount and rate",
    IssueCode.TOTAL_MISMATCH: "Totals",
    IssueCode.NON_POSITIVE_TOTAL: "Totals",
    IssueCode.FUTURE_INVOICE_DATE: "Dates",
    IssueCode.DUE_BEFORE_INVOICE: "Dates",
    IssueCode.INVALID_INVOICE_NUMBER: "Invoice number",
}
_CATEGORY_ORDER = tuple(dict.fromkeys(ISSUE_CATEGORIES.values())) + (EXTRACTION_FAILED,)
_ATTENTION = (ProcessingStatus.INVALID, ProcessingStatus.NEEDS_REVIEW, ProcessingStatus.FAILED)
_MISSING = "-"


@dataclass(frozen=True, slots=True)
class Kpis:
    documents: int
    issues: int
    errors: int
    warnings: int
    needs_attention: int
    duplicates: int
    payable_count: int
    payable_gross: Decimal


def compute_kpis(report: Report) -> Kpis:
    severities = Counter(issue.severity for entry in report.entries for issue in entry.issues)
    summary = report.summary
    return Kpis(
        documents=summary.total_documents,
        issues=sum(severities.values()),
        errors=severities[Severity.ERROR],
        warnings=severities[Severity.WARNING],
        needs_attention=sum(summary.status_counts[status] for status in _ATTENTION),
        duplicates=summary.duplicates,
        payable_count=summary.payable_count,
        payable_gross=summary.payable_gross,
    )


def invoices_frame(report: Report) -> pd.DataFrame:
    """One row per document, in database order, with display-friendly columns."""
    rows = []
    for entry in report.entries:
        doc, f = entry.document, entry.document.fields
        severities = Counter(issue.severity for issue in entry.issues)
        rows.append(
            {
                "id": doc.id,
                "file": doc.file_name,
                "invoice_number": f.invoice_number,
                "invoice_date": f.invoice_date,
                "supplier": f.supplier_name,
                "gross": float(f.gross_total) if f.gross_total is not None else None,
                "currency": f.currency,
                "status": str(doc.status),
                "errors": severities[Severity.ERROR],
                "warnings": severities[Severity.WARNING],
                "duplicate_of": doc.duplicate_of,
                "duplicate_reason": str(doc.duplicate_reason) if doc.duplicate_reason else None,
            }
        )
    frame = pd.DataFrame(rows, columns=_FRAME_COLUMNS)
    return frame.astype({"id": "Int64", "duplicate_of": "Int64", "gross": "Float64"})


_FRAME_COLUMNS = (
    "id",
    "file",
    "invoice_number",
    "invoice_date",
    "supplier",
    "gross",
    "currency",
    "status",
    "errors",
    "warnings",
    "duplicate_of",
    "duplicate_reason",
)


def filter_invoices(
    frame: pd.DataFrame,
    *,
    statuses: list[str] | None = None,
    suppliers: list[str] | None = None,
    include_duplicates: bool = True,
    search: str = "",
) -> pd.DataFrame:
    """Rows matching every given filter. ``search`` is literal text, case-insensitive."""
    mask = pd.Series(True, index=frame.index)
    if statuses:
        mask &= frame["status"].isin(statuses)
    if suppliers:
        mask &= frame["supplier"].isin(suppliers)
    if not include_duplicates:
        mask &= frame["duplicate_of"].isna()
    if search.strip():
        needle = search.strip()
        found = pd.Series(False, index=frame.index)
        for column in ("file", "invoice_number", "supplier"):
            found |= (
                frame[column]
                .astype("string")
                .str.contains(needle, case=False, regex=False, na=False)
            )
        mask &= found
    return frame[mask]


def issue_type_counts(report: Report) -> list[tuple[str, int]]:
    """Issues per category, most frequent first; failed documents count as one each."""
    counts: Counter[str] = Counter()
    for entry in report.entries:
        if entry.document.status is ProcessingStatus.FAILED:
            counts[EXTRACTION_FAILED] += 1
        for issue in entry.issues:
            counts[ISSUE_CATEGORIES[issue.code]] += 1
    ordered = [(name, counts[name]) for name in _CATEGORY_ORDER if counts[name]]
    return sorted(ordered, key=lambda pair: -pair[1])  # stable: ties keep category order


def issues_frame(entry: ReportEntry) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "severity": str(issue.severity),
                "code": str(issue.code),
                "field": issue.field,
                "message": issue.message,
            }
            for issue in entry.issues
        ],
        columns=("severity", "code", "field", "message"),
    )


_METHOD_LABELS = {
    "pdf_text": "PDF text layer",
    "ocr": "OCR",
    "xrechnung_ubl": "XRechnung (UBL)",
    "xrechnung_cii": "XRechnung (CII)",
    "zugferd": "ZUGFeRD / Factur-X",
}


def method_label(method: str | None) -> str:
    """Readable name of how a document was read (unknown values are shown as they are)."""
    if method is None:
        return _MISSING
    return _METHOD_LABELS.get(method, method)


def extracted_fields(entry: ReportEntry) -> list[tuple[str, str]]:
    """Label/value pairs of what was read from the document, German-formatted."""
    doc, f = entry.document, entry.document.fields
    currency = f.currency or "EUR"
    vat_rate = f"{(f.vat_rate * 100).normalize():f} %" if f.vat_rate is not None else _MISSING
    return [
        ("Invoice number", f.invoice_number or _MISSING),
        ("Invoice date", _date(f.invoice_date)),
        ("Due date", _date(f.due_date)),
        ("Supplier", f.supplier_name or _MISSING),
        ("Supplier VAT ID", f.supplier_vat_id or _MISSING),
        ("Net total", _money(f.net_total, currency)),
        ("VAT rate", vat_rate),
        ("VAT amount", _money(f.vat_amount, currency)),
        ("Gross total", _money(f.gross_total, currency)),
        ("VIES check", _vies_text(doc.vies_status, doc.vies_checked_at)),
        ("Extraction method", method_label(doc.method)),
        ("Processed at (UTC)", doc.processed_at.strftime("%d.%m.%Y %H:%M")),
    ]


# Streamlit renders headings, alerts and captions as Markdown (links, images, ":red[..]"
# colours, ":material/..:" icons, LaTeX). CommonMark lets *every* ASCII punctuation
# character be backslash-escaped, so escaping all of them is complete, not a denylist.
_MARKDOWN_ESCAPES = {ord(char): "\\" + char for char in "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~"} | {
    ord(char): " " for char in "\r\n\t\v\f"
}


def markdown_text(value: object) -> str:
    """``value`` as Markdown that displays literally (file names, error text, invoice data)."""
    return str(value).translate(_MARKDOWN_ESCAPES)


# The dashboard may only process folders below this one (relative to the project root).
DATA_ROOT = Path("data")


def resolve_inbox(text: str, *, root: Path = DATA_ROOT) -> Path:
    """Absolute path of a folder typed in the browser, allowed only inside ``root``.

    The check is purely lexical, on purpose: resolving ``\\\\host\\share`` would already
    make Windows connect to that host and send the user's NTLM credentials.

    Raises:
        ValueError: the path is empty, a network/device path or outside ``root``.
    """
    raw = text.strip()
    if not raw or raw[:2].replace("/", "\\") == "\\\\":  # UNC, \\?\ and \\.\ device paths
        raise ValueError("Choose a folder inside the data folder; network paths are not allowed.")
    full = Path(os.path.abspath(raw))  # abspath only normalises text; it opens nothing
    if not full.is_relative_to(os.path.abspath(root)):
        raise ValueError(f"Choose a folder inside the data folder ({root}).")
    return full


_VIES_LABELS = {
    "registered": "registered",
    "not_registered": "not registered",
    "unavailable": "not reachable",
}


def _vies_text(status: str | None, checked_at: datetime | None) -> str:
    if status is None or checked_at is None:
        return "not checked"
    return f"{_VIES_LABELS[status]} ({format_date_de(checked_at.date())})"


def render_preview(path: str | Path, *, width: int = 900) -> bytes | None:
    """First page of a PDF or an image as PNG bytes, or None if it cannot be shown."""
    path = Path(path)
    if not path.is_file() or path.suffix.lower() in E_INVOICE_SUFFIXES:
        return None  # e-invoice XML has no pages (MuPDF would render the raw XML text)
    try:
        limits.check_file_size(path)
        if path.suffix.lower() in IMAGE_SUFFIXES:
            with Image.open(path) as image:  # header only; pixels are decoded below
                limits.check_pixels(image.width, image.height, path.name)
                page = ImageOps.exif_transpose(image).convert("RGB")
                height = round(page.height * width / page.width)
                limits.check_pixels(width, height, path.name)
                buffer = io.BytesIO()
                page.resize((width, height), Image.Resampling.LANCZOS).save(buffer, "PNG")
                return buffer.getvalue()
        with pymupdf.open(path) as doc:
            if doc.page_count == 0:
                return None
            page = doc[0]
            zoom = width / page.rect.width
            limits.check_pixels(width, page.rect.height * zoom, path.name)  # before rendering
            return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("png")
    except (limits.ResourceLimitError, Image.DecompressionBombError):
        return None  # untrusted file too large to preview safely
    except (RuntimeError, ValueError, OSError):  # pymupdf and PIL errors for broken files
        return None


def report_downloads(report: Report) -> dict[str, bytes]:
    """The Phase 6 report files as bytes, for download buttons."""
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder)
        paths = [
            write_invoices_csv(report, out / "invoices.csv"),
            write_issues_csv(report, out / "issues.csv"),
            write_excel_report(report, out / "invoice_report.xlsx"),
        ]
        return {path.name: path.read_bytes() for path in paths}


def _date(value: date | None) -> str:
    return format_date_de(value) if value else _MISSING


def _money(value: Decimal | None, currency: str) -> str:
    return f"{format_amount_de(value)} {currency}" if value is not None else _MISSING
