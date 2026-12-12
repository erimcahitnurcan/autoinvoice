"""Tests for the dashboard data layer (no Streamlit needed)."""

import io
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from autoinvoice.dashboard.data import (
    EXTRACTION_FAILED,
    compute_kpis,
    extracted_fields,
    filter_invoices,
    invoices_frame,
    issue_type_counts,
    issues_frame,
    render_preview,
    report_downloads,
)
from autoinvoice.models import Invoice
from autoinvoice.reporting import Report, build_report
from autoinvoice.storage import InvoiceDatabase
from autoinvoice.synthetic import render_invoice_pdf, render_scanned_invoice


@pytest.fixture
def report(populated_db: InvoiceDatabase) -> Report:
    return build_report(populated_db)


def _entry(report: Report, file_name: str):
    return next(e for e in report.entries if e.document.file_name == file_name)


def test_kpis(report: Report) -> None:
    kpis = compute_kpis(report)

    assert kpis.documents == 6
    assert kpis.issues == 1  # d.pdf: total mismatch
    assert kpis.errors == 1
    assert kpis.warnings == 0
    assert kpis.needs_attention == 2  # d.pdf invalid + z.pdf failed
    assert kpis.duplicates == 1
    assert kpis.payable_count == 3
    assert str(kpis.payable_gross) == "452.00"


def test_invoices_frame(report: Report) -> None:
    frame = invoices_frame(report)

    assert list(frame["file"]) == ["a.pdf", "b.pdf", "c.pdf", "d.pdf", "=1+2.pdf", "z.pdf"]
    row = frame.set_index("file").loc["b.pdf"]
    assert row["supplier"] == "Nordlicht Bürotechnik GmbH"
    assert row["gross"] == pytest.approx(214.0)
    assert row["status"] == "valid"
    assert frame.set_index("file").loc["c.pdf", "duplicate_of"] == 1
    assert frame.set_index("file").loc["d.pdf", "errors"] == 1


def test_filter_by_status_supplier_and_search(report: Report) -> None:
    frame = invoices_frame(report)

    assert list(filter_invoices(frame, statuses=["invalid", "failed"])["file"]) == [
        "d.pdf",
        "z.pdf",
    ]
    assert list(filter_invoices(frame, suppliers=["Nordlicht Bürotechnik GmbH"])["file"]) == [
        "b.pdf"
    ]
    assert list(filter_invoices(frame, search="00600")["file"]) == ["b.pdf"]
    assert list(filter_invoices(frame, search="NORDLICHT")["file"]) == ["b.pdf"]


def test_filter_can_hide_duplicates(report: Report) -> None:
    frame = invoices_frame(report)

    assert "c.pdf" in list(filter_invoices(frame)["file"])
    assert "c.pdf" not in list(filter_invoices(frame, include_duplicates=False)["file"])


def test_search_is_literal_not_regex(report: Report) -> None:
    frame = invoices_frame(report)
    assert list(filter_invoices(frame, search="=1+2")["file"]) == ["=1+2.pdf"]
    assert filter_invoices(frame, search="(").empty


def test_issue_type_counts_include_failed_extractions(report: Report) -> None:
    assert issue_type_counts(report) == [("Totals", 1), (EXTRACTION_FAILED, 1)]


def test_issues_frame_and_extracted_fields(report: Report) -> None:
    issues = issues_frame(_entry(report, "d.pdf"))
    assert list(issues["severity"]) == ["error"]
    assert list(issues["code"]) == ["total_mismatch"]

    fields = dict(extracted_fields(_entry(report, "b.pdf")))
    assert fields["Invoice number"] == "RE-2026-00600"
    assert fields["Invoice date"] == "01.12.2026"
    assert fields["Gross total"] == "214,00 EUR"
    assert fields["VAT rate"] == "7 %"
    assert dict(extracted_fields(_entry(report, "z.pdf")))["Gross total"] == "-"


def test_render_preview_of_pdf_and_image(sample_invoice: Invoice, tmp_path: Path) -> None:
    pdf = render_invoice_pdf(sample_invoice, tmp_path / "inv.pdf")
    png = render_scanned_invoice(sample_invoice, tmp_path / "scan.png", dpi=100)

    for source in (pdf, png):
        image = Image.open(io.BytesIO(render_preview(source, width=600)))
        assert image.format == "PNG"
        assert image.width == 600


def test_render_preview_of_missing_or_broken_file(tmp_path: Path) -> None:
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"garbage")

    assert render_preview(tmp_path / "missing.pdf") is None
    assert render_preview(broken) is None


def test_report_downloads(report: Report) -> None:
    files = report_downloads(report)

    assert set(files) == {"invoices.csv", "issues.csv", "invoice_report.xlsx"}
    assert files["invoices.csv"].startswith(b"\xef\xbb\xbfid;file_name")
    assert zipfile.is_zipfile(io.BytesIO(files["invoice_report.xlsx"]))
