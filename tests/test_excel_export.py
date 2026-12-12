"""Tests for the Excel report."""

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import load_workbook
from openpyxl.workbook.workbook import Workbook

from autoinvoice.reporting import build_report, write_excel_report
from autoinvoice.reporting.csv_export import INVOICE_COLUMNS
from autoinvoice.storage import InvoiceDatabase

GENERATED_AT = datetime(2026, 12, 12, 9, 30, tzinfo=UTC)


@pytest.fixture
def workbook(populated_db: InvoiceDatabase, tmp_path: Path) -> Workbook:
    report = build_report(populated_db, generated_at=GENERATED_AT)
    path = write_excel_report(report, tmp_path / "out" / "report.xlsx")
    wb = load_workbook(path)
    yield wb
    wb.close()


def _rows_by_file(wb: Workbook) -> dict[str, dict[str, object]]:
    sheet = wb["Invoices"]
    header = [cell.value for cell in sheet[1]]
    return {
        row[header.index("file_name")].value: {h: c for h, c in zip(header, row, strict=True)}
        for row in sheet.iter_rows(min_row=2)
    }


def test_has_three_sheets(workbook: Workbook) -> None:
    assert workbook.sheetnames == ["Summary", "Invoices", "Issues"]


def test_invoice_sheet_header_and_rows(workbook: Workbook) -> None:
    sheet = workbook["Invoices"]

    assert [cell.value for cell in sheet[1]] == list(INVOICE_COLUMNS)
    assert sheet.max_row == 1 + 6
    assert sheet.freeze_panes == "A2"
    assert sheet.auto_filter.ref is not None


def test_amounts_and_dates_are_real_values(workbook: Workbook) -> None:
    row = _rows_by_file(workbook)["b.pdf"]

    assert row["gross_total"].value == pytest.approx(214.00)
    assert row["gross_total"].number_format == "#,##0.00"
    assert row["vat_rate"].value == 7
    assert row["invoice_date"].value == datetime(2026, 12, 1)  # Excel stores dates as datetimes
    assert row["invoice_date"].number_format == "DD.MM.YYYY"
    assert row["supplier_name"].value == "Nordlicht Bürotechnik GmbH"


def test_missing_values_are_empty_cells(workbook: Workbook) -> None:
    row = _rows_by_file(workbook)["z.pdf"]

    assert row["status"].value == "failed"
    assert row["gross_total"].value is None
    assert "z.pdf" in row["error"].value


def test_formula_like_text_is_stored_as_plain_text(workbook: Workbook) -> None:
    row = _rows_by_file(workbook)["=1+2.pdf"]

    assert row["file_name"].data_type == "s"  # a string cell, never a formula
    assert row["file_name"].value == "=1+2.pdf"


def test_status_cells_are_coloured(workbook: Workbook) -> None:
    rows = _rows_by_file(workbook)

    colours = {name: rows[name]["status"].fill.fgColor.rgb for name in ("a.pdf", "d.pdf", "z.pdf")}
    assert len(set(colours.values())) == 3  # valid, invalid and failed look different


def test_issues_sheet(workbook: Workbook) -> None:
    sheet = workbook["Issues"]

    assert [cell.value for cell in sheet[1]] == [
        "document_id",
        "file_name",
        "severity",
        "code",
        "field",
        "message",
    ]
    assert [cell.value for cell in sheet[2]][1:4] == ["d.pdf", "error", "total_mismatch"]
    assert sheet.max_row == 2


def test_summary_sheet(workbook: Workbook) -> None:
    sheet = workbook["Summary"]
    values = {row[0].value: row[1].value for row in sheet.iter_rows(min_row=1) if row[0].value}

    assert values["Generated at (UTC)"] == datetime(2026, 12, 12, 9, 30)
    assert values["Documents"] == 6
    assert values["valid"] == 4
    assert values["invalid"] == 1
    assert values["failed"] == 1
    assert values["Duplicates"] == 1
    assert values["Payable invoices"] == 3
    assert values["Payable gross total"] == pytest.approx(float(Decimal("452.00")))
    assert values["Muster Handel GmbH"] == 2  # supplier table: name -> invoice count


def test_empty_database(tmp_path: Path) -> None:
    with InvoiceDatabase(tmp_path / "empty.db") as db:
        path = write_excel_report(build_report(db), tmp_path / "empty.xlsx")

    wb = load_workbook(path)
    try:
        assert wb["Invoices"].max_row == 1
        assert wb["Summary"]["B2"].value is not None
    finally:
        wb.close()
