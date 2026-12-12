"""CSV export of invoices and validation issues.

Two styles:

* ``EXCEL_DE`` (default): ``;`` separator, decimal comma, ``DD.MM.YYYY`` dates and a
  UTF-8 byte order mark, so German Excel opens the file with correct umlauts.
* ``STANDARD``: ``,`` separator, decimal point, ISO dates, plain UTF-8 for tools
  such as pandas.

Amounts are written without thousands separators, which import tools handle best.
Every text value goes through ``neutralize_formula`` (CSV injection protection).
"""

import csv
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from autoinvoice.reporting.report import Report, ReportEntry
from autoinvoice.reporting.safety import neutralize_formula

type CellValue = str | int | Decimal | date | datetime | None


@dataclass(frozen=True, slots=True)
class CsvStyle:
    delimiter: str
    decimal_comma: bool
    date_format: str
    encoding: str


EXCEL_DE = CsvStyle(delimiter=";", decimal_comma=True, date_format="%d.%m.%Y", encoding="utf-8-sig")
STANDARD = CsvStyle(delimiter=",", decimal_comma=False, date_format="%Y-%m-%d", encoding="utf-8")

INVOICE_COLUMNS = (
    "id",
    "file_name",
    "status",
    "method",
    "invoice_number",
    "invoice_date",
    "due_date",
    "supplier_name",
    "supplier_vat_id",
    "net_total",
    "vat_rate",
    "vat_amount",
    "gross_total",
    "currency",
    "duplicate_of",
    "duplicate_reason",
    "issue_count",
    "processed_at",
    "error",
)
ISSUE_COLUMNS = ("document_id", "file_name", "severity", "code", "field", "message")


def invoice_values(entry: ReportEntry) -> dict[str, CellValue]:
    """Typed values of one invoice row, shared by the CSV and Excel exports."""
    doc, f = entry.document, entry.document.fields
    return {
        "id": doc.id,
        "file_name": doc.file_name,
        "status": str(doc.status),
        "method": doc.method,
        "invoice_number": f.invoice_number,
        "invoice_date": f.invoice_date,
        "due_date": f.due_date,
        "supplier_name": f.supplier_name,
        "supplier_vat_id": f.supplier_vat_id,
        "net_total": f.net_total,
        # percent; normalize() turns 19.00 into 19 (amounts keep their two decimals)
        "vat_rate": (f.vat_rate * 100).normalize() if f.vat_rate is not None else None,
        "vat_amount": f.vat_amount,
        "gross_total": f.gross_total,
        "currency": f.currency,
        "duplicate_of": doc.duplicate_of,
        "duplicate_reason": str(doc.duplicate_reason) if doc.duplicate_reason else None,
        "issue_count": len(entry.issues),
        "processed_at": doc.processed_at,
        "error": doc.error,
    }


def write_invoices_csv(report: Report, path: str | Path, *, style: CsvStyle = EXCEL_DE) -> Path:
    """Write one row per stored document."""
    rows = (invoice_values(entry) for entry in report.entries)
    return _write(path, INVOICE_COLUMNS, rows, style)


def write_issues_csv(report: Report, path: str | Path, *, style: CsvStyle = EXCEL_DE) -> Path:
    """Write one row per validation issue."""
    rows = (
        {
            "document_id": entry.document.id,
            "file_name": entry.document.file_name,
            "severity": str(issue.severity),
            "code": str(issue.code),
            "field": issue.field,
            "message": issue.message,
        }
        for entry in report.entries
        for issue in entry.issues
    )
    return _write(path, ISSUE_COLUMNS, rows, style)


def _write(path, columns, rows, style: CsvStyle) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # newline="" lets the csv module write its own \r\n line endings (RFC 4180).
    with path.open("w", encoding=style.encoding, newline="") as file:
        writer = csv.writer(file, delimiter=style.delimiter)
        writer.writerow(columns)
        for row in rows:
            writer.writerow(_format(row[column], style) for column in columns)
    return path


def _format(value: CellValue, style: CsvStyle) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):  # check before date: datetime is a date subclass
        return value.isoformat(timespec="seconds")
    if isinstance(value, date):
        return value.strftime(style.date_format)
    if isinstance(value, Decimal):
        text = f"{value:f}"  # keeps the value's own precision: 200.00 stays 200.00
        return text.replace(".", ",") if style.decimal_comma else text
    if isinstance(value, int):
        return str(value)
    return neutralize_formula(value)
