"""Excel report with three sheets: Summary, Invoices and Issues.

Amounts and dates are written as real Excel numbers and dates (with a display
format), so the accountant can sum, sort and filter them directly.

Formula injection: openpyxl turns any string that starts with ``=`` into a formula.
Text from invoices is untrusted, so every text cell is forced to the string type.
A string cell is never evaluated by Excel, so ``+``, ``-`` and ``@`` are harmless here
and the text stays exactly as it was (unlike CSV, where an apostrophe is needed).
"""

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook
from openpyxl.cell import Cell
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from autoinvoice.pipeline import ProcessingStatus
from autoinvoice.reporting.csv_export import (
    INVOICE_COLUMNS,
    ISSUE_COLUMNS,
    CellValue,
    invoice_values,
)
from autoinvoice.reporting.report import Report

AMOUNT_FORMAT = "#,##0.00"
DATE_FORMAT = "DD.MM.YYYY"
DATETIME_FORMAT = "DD.MM.YYYY HH:MM"

_AMOUNT_COLUMNS = frozenset({"net_total", "vat_amount", "gross_total"})
_HEADER_FONT = Font(bold=True, color="FFFFFF")
_HEADER_FILL = PatternFill("solid", fgColor="1F3A5F")
_TITLE_FONT = Font(bold=True, size=14)
_STATUS_FILLS = {
    ProcessingStatus.VALID: PatternFill("solid", fgColor="D9F2E3"),
    ProcessingStatus.NEEDS_REVIEW: PatternFill("solid", fgColor="FFF2CC"),
    ProcessingStatus.INVALID: PatternFill("solid", fgColor="F8D7DA"),
    ProcessingStatus.FAILED: PatternFill("solid", fgColor="D9D9D9"),
}
_MAX_COLUMN_WIDTH = 60


def write_excel_report(report: Report, path: str | Path) -> Path:
    """Write the report as an .xlsx file and return its path."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    workbook = Workbook()
    _write_summary(workbook.active, report)
    _write_invoices(workbook.create_sheet("Invoices"), report)
    _write_issues(workbook.create_sheet("Issues"), report)
    workbook.save(path)
    return path


def _write_summary(sheet: Worksheet, report: Report) -> None:
    sheet.title = "Summary"
    summary = report.summary
    sheet["A1"] = "AutoInvoice report"
    sheet["A1"].font = _TITLE_FONT

    rows: list[tuple[str, CellValue]] = [
        ("Generated at (UTC)", report.generated_at),
        ("Documents", summary.total_documents),
        *((str(status), count) for status, count in summary.status_counts.items()),
        ("Duplicates", summary.duplicates),
        ("Payable invoices", summary.payable_count),
        ("Payable net total", summary.payable_net),
        ("Payable VAT", summary.payable_vat),
        ("Payable gross total", summary.payable_gross),
    ]
    for offset, (label, value) in enumerate(rows):
        sheet.cell(row=2 + offset, column=1, value=label).font = Font(bold=True)
        _set(sheet.cell(row=2 + offset, column=2), value, amount=isinstance(value, Decimal))

    start = 2 + len(rows) + 1
    sheet.cell(row=start, column=1, value="Payable by supplier").font = _TITLE_FONT
    _write_header(sheet, start + 1, ("supplier", "invoices", "gross_total", "vat_id"))
    for offset, supplier in enumerate(summary.suppliers, start=start + 2):
        _set(sheet.cell(row=offset, column=1), supplier.name)
        _set(sheet.cell(row=offset, column=2), supplier.invoice_count)
        _set(sheet.cell(row=offset, column=3), supplier.gross_total, amount=True)
        _set(sheet.cell(row=offset, column=4), supplier.vat_id)

    sheet.column_dimensions["A"].width = 28
    sheet.column_dimensions["B"].width = 20
    sheet.column_dimensions["C"].width = 16
    sheet.column_dimensions["D"].width = 16


def _write_invoices(sheet: Worksheet, report: Report) -> None:
    _write_header(sheet, 1, INVOICE_COLUMNS)
    status_column = INVOICE_COLUMNS.index("status") + 1
    for row_index, entry in enumerate(report.entries, start=2):
        values = invoice_values(entry)
        for col_index, column in enumerate(INVOICE_COLUMNS, start=1):
            _set(
                sheet.cell(row=row_index, column=col_index),
                values[column],
                amount=column in _AMOUNT_COLUMNS,
            )
        sheet.cell(row=row_index, column=status_column).fill = _STATUS_FILLS[entry.document.status]
    _finish_table(sheet, len(INVOICE_COLUMNS))


def _write_issues(sheet: Worksheet, report: Report) -> None:
    _write_header(sheet, 1, ISSUE_COLUMNS)
    row_index = 2
    for entry in report.entries:
        for issue in entry.issues:
            values = (
                entry.document.id,
                entry.document.file_name,
                str(issue.severity),
                str(issue.code),
                issue.field,
                issue.message,
            )
            for col_index, value in enumerate(values, start=1):
                _set(sheet.cell(row=row_index, column=col_index), value)
            row_index += 1
    _finish_table(sheet, len(ISSUE_COLUMNS))


def _write_header(sheet: Worksheet, row: int, columns: tuple[str, ...]) -> None:
    for col_index, name in enumerate(columns, start=1):
        cell = sheet.cell(row=row, column=col_index, value=name)
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL


def _finish_table(sheet: Worksheet, column_count: int) -> None:
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(column_count)}{max(sheet.max_row, 1)}"
    for col_index in range(1, column_count + 1):
        letter = get_column_letter(col_index)
        longest = max(len(str(cell.value or "")) for cell in sheet[letter])
        sheet.column_dimensions[letter].width = min(longest + 2, _MAX_COLUMN_WIDTH)


def _set(cell: Cell, value: CellValue, *, amount: bool = False) -> None:
    """Write a typed value with a matching display format."""
    if value is None:
        return
    if isinstance(value, datetime):  # before date: datetime is a date subclass
        # Excel has no time zones; our timestamps are UTC (stated in the labels).
        cell.value = value.replace(tzinfo=None)
        cell.number_format = DATETIME_FORMAT
    elif isinstance(value, date):
        cell.value = value
        cell.number_format = DATE_FORMAT
    elif isinstance(value, Decimal):
        # Excel stores numbers as binary floats anyway; exact values live in the database.
        cell.value = float(value)
        if amount:
            cell.number_format = AMOUNT_FORMAT
    elif isinstance(value, int):
        cell.value = value
    else:
        cell.value = value
        cell.data_type = "s"  # never a formula, even if the text starts with "="
