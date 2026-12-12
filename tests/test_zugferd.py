"""Tests for finding invoice XML embedded in a PDF (ZUGFeRD / Factur-X)."""

from pathlib import Path

import pymupdf
import pytest

from autoinvoice.einvoice import EmbeddedInvoiceError, find_embedded_invoice
from autoinvoice.extraction.errors import ExtractionError

XML = b"<Invoice>synthetic</Invoice>"


def _pdf(path: Path, attachments: dict[str, bytes]) -> Path:
    doc = pymupdf.open()
    doc.new_page()
    for name, data in attachments.items():
        doc.embfile_add(name, data, filename=name)
    doc.save(path, deflate=True)
    doc.close()
    return path


@pytest.mark.parametrize("name", ["factur-x.xml", "ZUGFeRD-invoice.xml", "xrechnung.xml"])
def test_finds_each_name(tmp_path: Path, name: str) -> None:
    pdf = _pdf(tmp_path / "a.pdf", {name: XML})

    assert find_embedded_invoice(pdf) == XML


def test_no_embedded_file_returns_none(tmp_path: Path) -> None:
    assert find_embedded_invoice(_pdf(tmp_path / "a.pdf", {})) is None


def test_other_attachments_are_ignored(tmp_path: Path) -> None:
    assert find_embedded_invoice(_pdf(tmp_path / "a.pdf", {"notes.txt": b"hi"})) is None


def test_priority_when_several(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", {"xrechnung.xml": b"<second/>", "factur-x.xml": XML})

    assert find_embedded_invoice(pdf) == XML


def test_zip_bomb_is_refused(tmp_path: Path) -> None:
    bomb = b"<a>" + b" " * (26 * 1024 * 1024) + b"</a>"
    pdf = _pdf(tmp_path / "a.pdf", {"factur-x.xml": bomb})
    assert pdf.stat().st_size < 1024 * 1024  # small on disk, huge unpacked

    with pytest.raises(EmbeddedInvoiceError, match="25 MB"):
        find_embedded_invoice(pdf)


def test_oversized_other_attachment_is_refused(tmp_path: Path) -> None:
    big = b" " * (26 * 1024 * 1024)
    pdf = _pdf(tmp_path / "a.pdf", {"other.bin": big, "factur-x.xml": XML})

    with pytest.raises(EmbeddedInvoiceError):
        find_embedded_invoice(pdf)


def test_unsupported_stream_encoding_is_refused(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", {"factur-x.xml": XML})
    with pymupdf.open(pdf) as doc:
        xref = next(
            x
            for x in range(1, doc.xref_length())
            if doc.xref_get_key(x, "Type")[1] == "/EmbeddedFile"
        )
        doc.xref_set_key(xref, "Filter", "/LZWDecode")
        doc.save(tmp_path / "b.pdf")

    with pytest.raises(EmbeddedInvoiceError, match="encoding"):
        find_embedded_invoice(tmp_path / "b.pdf")


def test_damaged_stream_is_refused(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", {"factur-x.xml": XML})
    with pymupdf.open(pdf) as doc:
        xref = next(
            x
            for x in range(1, doc.xref_length())
            if doc.xref_get_key(x, "Type")[1] == "/EmbeddedFile"
        )
        doc.update_stream(xref, b"not deflate data", compress=False)
        doc.xref_set_key(xref, "Filter", "/FlateDecode")
        doc.save(tmp_path / "b.pdf")

    with pytest.raises(EmbeddedInvoiceError, match="damaged"):
        find_embedded_invoice(tmp_path / "b.pdf")


def test_broken_pdf_raises_extraction_error(tmp_path: Path) -> None:
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"%PDF-1.7 garbage")

    with pytest.raises(ExtractionError):
        find_embedded_invoice(broken)


def test_zip_bomb_without_type_key_is_refused(tmp_path: Path) -> None:
    # Review finding: /Type is optional on embedded file streams; the size check must
    # not depend on it.
    bomb = b"<a>" + b" " * (26 * 1024 * 1024) + b"</a>"
    pdf = _pdf(tmp_path / "a.pdf", {"factur-x.xml": bomb})
    with pymupdf.open(pdf) as doc:
        xref = next(
            x
            for x in range(1, doc.xref_length())
            if doc.xref_get_key(x, "Type")[1] == "/EmbeddedFile"
        )
        doc.xref_set_key(xref, "Type", "null")
        doc.save(tmp_path / "b.pdf", deflate=True)

    with pytest.raises(EmbeddedInvoiceError, match="25 MB"):
        find_embedded_invoice(tmp_path / "b.pdf")


def test_type_less_small_stream_is_still_read(tmp_path: Path) -> None:
    pdf = _pdf(tmp_path / "a.pdf", {"factur-x.xml": XML})
    with pymupdf.open(pdf) as doc:
        xref = next(
            x
            for x in range(1, doc.xref_length())
            if doc.xref_get_key(x, "Type")[1] == "/EmbeddedFile"
        )
        doc.xref_set_key(xref, "Type", "null")
        doc.save(tmp_path / "b.pdf", deflate=True)

    assert find_embedded_invoice(tmp_path / "b.pdf") == XML
