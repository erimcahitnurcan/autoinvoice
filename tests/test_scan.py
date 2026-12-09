"""Tests for synthetic "scanned" invoices (images and image-only PDFs)."""

from pathlib import Path

import pytest
from PIL import Image

from autoinvoice.extraction import extract_pdf_text
from autoinvoice.models import Invoice
from autoinvoice.synthetic import render_scanned_invoice


@pytest.mark.parametrize("suffix", [".png", ".jpg", ".tif"])
def test_renders_image_formats(sample_invoice: Invoice, tmp_path: Path, suffix: str) -> None:
    path = render_scanned_invoice(sample_invoice, tmp_path / f"scan{suffix}", dpi=100)

    assert path.is_file()
    with Image.open(path) as image:
        assert image.mode == "L"  # grayscale, like a typical office scanner
        assert image.width > 700  # A4 at 100 DPI is about 827 x 1170 pixels


def test_scanned_pdf_has_no_text_layer(sample_invoice: Invoice, tmp_path: Path) -> None:
    path = render_scanned_invoice(sample_invoice, tmp_path / "scan.pdf", dpi=100)

    result = extract_pdf_text(path)
    assert result.page_count == 1
    assert not result.has_text_layer


def test_same_seed_gives_identical_scan(sample_invoice: Invoice, tmp_path: Path) -> None:
    first = render_scanned_invoice(sample_invoice, tmp_path / "a.png", dpi=80, seed=3)
    second = render_scanned_invoice(sample_invoice, tmp_path / "b.png", dpi=80, seed=3)
    assert first.read_bytes() == second.read_bytes()


def test_skew_rotates_and_enlarges_canvas(sample_invoice: Invoice, tmp_path: Path) -> None:
    straight = render_scanned_invoice(sample_invoice, tmp_path / "a.png", dpi=80, skew_degrees=0)
    skewed = render_scanned_invoice(sample_invoice, tmp_path / "b.png", dpi=80, skew_degrees=2)

    with Image.open(straight) as a, Image.open(skewed) as b:
        assert b.width > a.width


def test_unsupported_format_raises(sample_invoice: Invoice, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"\.docx"):
        render_scanned_invoice(sample_invoice, tmp_path / "scan.docx")
