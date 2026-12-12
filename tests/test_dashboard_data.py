"""Tests for the dashboard data layer (no Streamlit needed)."""

import io
import os
import re
import zipfile
from pathlib import Path

import pymupdf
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
    markdown_text,
    render_preview,
    report_downloads,
    resolve_inbox,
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


def test_render_preview_refuses_oversized_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from autoinvoice.extraction import limits

    big = tmp_path / "big.png"
    Image.new("L", (2000, 2000), 255).save(big)
    huge_page = tmp_path / "huge.pdf"
    with pymupdf.open() as doc:
        doc.new_page(width=14400, height=10)  # 1 pt per 900 px: 14 million px tall preview
        doc.save(huge_page)

    monkeypatch.setattr(limits, "MAX_PIXELS", 1_000_000)
    assert render_preview(big) is None
    assert render_preview(huge_page, width=900) is not None  # wide and short: still small

    tall_page = tmp_path / "tall.pdf"
    with pymupdf.open() as doc:
        doc.new_page(width=10, height=14400)
        doc.save(tall_page)
    assert render_preview(tall_page, width=900) is None


def test_render_preview_survives_a_decompression_bomb(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bomb = tmp_path / "bomb.png"
    Image.new("L", (2000, 2000), 255).save(bomb)
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1_000_000)

    assert render_preview(bomb) is None


@pytest.mark.parametrize(
    "text",
    [
        r"\\attacker\share",  # UNC: Windows would send the user's NTLM hash
        "//attacker/share",
        r"\\?\UNC\attacker\share",
        r"\\?\C:\Windows",
        r"\\.\pipe\x",
        r"C:\Windows",
        "data/../..",
        "data/input/../../secrets",
        "..",
        "",
    ],
)
def test_resolve_inbox_rejects_paths_outside_the_data_folder(
    text: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_filesystem(*args, **kwargs):
        raise AssertionError("the check must not touch the file system")

    monkeypatch.setattr(Path, "resolve", no_filesystem)
    monkeypatch.setattr(os.path, "realpath", no_filesystem)

    with pytest.raises(ValueError, match="data folder"):
        resolve_inbox(text, root=tmp_path / "data")


@pytest.mark.parametrize("text", ["data/input", "data\\input\\demo", "data"])
def test_resolve_inbox_accepts_folders_inside_the_data_folder(
    text: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    resolved = resolve_inbox(text, root=Path("data"))

    assert resolved.is_absolute()
    assert resolved.is_relative_to(tmp_path / "data")


def test_resolve_inbox_accepts_an_absolute_path_inside(tmp_path: Path) -> None:
    root = tmp_path / "data"

    assert resolve_inbox(str(root / "input"), root=root) == root / "input"


@pytest.mark.parametrize(
    "text",
    [
        "![x](https://evil.example/pixel.png)",
        "[click](javascript:alert(1))",
        ":red[alarm] :material/warning: **bold** $x^2$ <b>html</b>",
        "# heading\n- item",
        "a_b_c `code` ~~strike~~ | table |",
    ],
)
def test_markdown_text_escapes_every_markdown_character(text: str) -> None:
    escaped = markdown_text(text)

    unescaped = re.sub(r"\\(.)", r"\1", escaped)
    assert unescaped == text.replace("\n", " ")
    assert "\n" not in escaped
    # every ASCII punctuation character is backslash-escaped
    punctuation = r"[!-/:-@\[-`{-~]"
    assert re.fullmatch(rf"(?:\\{punctuation}|(?!{punctuation}).)*", escaped)


def test_markdown_text_keeps_plain_text() -> None:
    assert markdown_text("RE 2026 00500 ä") == "RE 2026 00500 ä"


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("registered", "registered (12.12.2026)"),
        ("not_registered", "not registered (12.12.2026)"),
        ("unavailable", "not reachable (12.12.2026)"),
        (None, "not checked"),
    ],
)
def test_extracted_fields_show_vies_status(
    status: str | None, expected: str, report: Report
) -> None:
    from dataclasses import replace
    from datetime import UTC, datetime

    from autoinvoice.validation.vies import ViesStatus

    entry = _entry(report, "a.pdf")
    document = replace(
        entry.document,
        vies_status=ViesStatus(status) if status else None,
        vies_checked_at=datetime(2026, 12, 12, 9, 0, tzinfo=UTC) if status else None,
    )

    fields = dict(extracted_fields(replace(entry, document=document)))

    assert fields["VIES check"] == expected


@pytest.mark.parametrize(
    ("method", "label"),
    [
        ("pdf_text", "PDF text layer"),
        ("ocr", "OCR"),
        ("xrechnung_ubl", "XRechnung (UBL)"),
        ("xrechnung_cii", "XRechnung (CII)"),
        ("zugferd", "ZUGFeRD / Factur-X"),
        ("something_new", "something_new"),
        (None, "-"),
    ],
)
def test_method_label(method: str | None, label: str) -> None:
    from autoinvoice.dashboard.data import method_label

    assert method_label(method) == label


def test_extracted_fields_show_the_method_label(report: Report) -> None:
    fields = dict(extracted_fields(_entry(report, "a.pdf")))

    assert fields["Extraction method"] == "PDF text layer"


def test_xml_has_no_preview(tmp_path: Path) -> None:
    xml = tmp_path / "a.xml"
    xml.write_bytes(b"<Invoice/>")

    assert render_preview(xml) is None
