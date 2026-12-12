"""Tests for CSV export."""

import csv
from pathlib import Path

from autoinvoice.reporting import build_report
from autoinvoice.reporting.csv_export import (
    EXCEL_DE,
    INVOICE_COLUMNS,
    STANDARD,
    CsvStyle,
    write_invoices_csv,
    write_issues_csv,
)
from autoinvoice.storage import InvoiceDatabase


def _read(path: Path, style: CsvStyle) -> list[dict[str, str]]:
    with path.open(encoding=style.encoding, newline="") as file:
        return list(csv.DictReader(file, delimiter=style.delimiter))


def _by_file(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    return {row["file_name"]: row for row in rows}


def test_excel_de_style(populated_db: InvoiceDatabase, tmp_path: Path) -> None:
    path = write_invoices_csv(build_report(populated_db), tmp_path / "invoices.csv")

    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM so Excel shows umlauts correctly
    assert raw[3:].split(b"\r\n")[0].count(b";") == len(INVOICE_COLUMNS) - 1

    row = _by_file(_read(path, EXCEL_DE))["b.pdf"]
    assert row["supplier_name"] == "Nordlicht Bürotechnik GmbH"
    assert row["invoice_date"] == "01.12.2026"
    assert row["net_total"] == "200,00"
    assert row["vat_rate"] == "7"
    assert row["gross_total"] == "214,00"
    assert row["status"] == "valid"


def test_standard_style(populated_db: InvoiceDatabase, tmp_path: Path) -> None:
    path = write_invoices_csv(build_report(populated_db), tmp_path / "invoices.csv", style=STANDARD)

    assert not path.read_bytes().startswith(b"\xef\xbb\xbf")
    row = _by_file(_read(path, STANDARD))["b.pdf"]
    assert row["invoice_date"] == "2026-12-01"
    assert row["net_total"] == "200.00"
    assert row["gross_total"] == "214.00"


def test_header_and_one_row_per_document(populated_db: InvoiceDatabase, tmp_path: Path) -> None:
    rows = _read(write_invoices_csv(build_report(populated_db), tmp_path / "i.csv"), EXCEL_DE)

    assert list(rows[0].keys()) == list(INVOICE_COLUMNS)
    assert len(rows) == 6


def test_duplicate_failed_and_missing_values(populated_db: InvoiceDatabase, tmp_path: Path) -> None:
    rows = _by_file(
        _read(write_invoices_csv(build_report(populated_db), tmp_path / "i.csv"), EXCEL_DE)
    )

    assert rows["c.pdf"]["duplicate_of"] == "1"
    assert rows["c.pdf"]["duplicate_reason"] == "same_invoice"
    assert rows["a.pdf"]["duplicate_of"] == ""
    assert rows["z.pdf"]["status"] == "failed"
    assert rows["z.pdf"]["gross_total"] == ""  # None becomes an empty cell
    assert "z.pdf" in rows["z.pdf"]["error"]
    assert rows["d.pdf"]["issue_count"] == "1"


def test_formula_like_file_name_is_neutralized(
    populated_db: InvoiceDatabase, tmp_path: Path
) -> None:
    rows = _read(write_invoices_csv(build_report(populated_db), tmp_path / "i.csv"), EXCEL_DE)

    names = [row["file_name"] for row in rows]
    assert "'=1+2.pdf" in names
    assert "=1+2.pdf" not in names


def test_issues_csv(populated_db: InvoiceDatabase, tmp_path: Path) -> None:
    path = write_issues_csv(build_report(populated_db), tmp_path / "issues.csv")

    rows = _read(path, EXCEL_DE)
    assert len(rows) == 1
    [issue] = rows
    assert issue["file_name"] == "d.pdf"
    assert issue["severity"] == "error"
    assert issue["code"] == "total_mismatch"
    assert "129,00 EUR" in issue["message"]  # the message itself contains ";"-free German amounts


def test_creates_parent_folder(populated_db: InvoiceDatabase, tmp_path: Path) -> None:
    path = write_invoices_csv(build_report(populated_db), tmp_path / "out" / "deep" / "i.csv")
    assert path.is_file()
