"""Tests for the Tesseract OCR wrapper.

Tests marked ``ocr`` need the Tesseract binary with German language data and are
skipped automatically when it is not installed (see ``conftest.py``).
"""

from pathlib import Path

import pytest
from PIL import Image

from autoinvoice.extraction.ocr import (
    TESSERACT_ENV_VAR,
    OcrError,
    OcrUnavailableError,
    find_tesseract,
    ocr_image_file,
    ocr_pdf,
    preprocess,
)
from autoinvoice.models import Invoice
from autoinvoice.synthetic import render_scanned_invoice


def _compact(text: str) -> str:
    """Drop all whitespace so OCR spacing differences do not matter."""
    return "".join(text.split())


# --- Preprocessing (no Tesseract needed) -------------------------------------------------


def test_preprocess_converts_to_grayscale() -> None:
    image = Image.new("RGB", (2000, 2800), color=(200, 220, 240))
    assert preprocess(image).mode == "L"


def test_preprocess_upscales_low_resolution_images() -> None:
    small = Image.new("L", (600, 850), color=255)
    assert preprocess(small).width >= 1600


def test_preprocess_keeps_small_details_like_umlaut_dots() -> None:
    # Regression test: a median filter used to erase the 2 px dots of "ä", "ö", "ü".
    image = Image.new("L", (2000, 2000), color=255)
    image.putpixel((1000, 1000), 0)
    assert preprocess(image).getpixel((1000, 1000)) == 0


def test_preprocess_keeps_high_resolution_images() -> None:
    large = Image.new("L", (2480, 3508), color=255)
    assert preprocess(large).size == (2480, 3508)


# --- Locating the binary (no Tesseract needed) -------------------------------------------


def test_env_var_pointing_to_missing_file_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(TESSERACT_ENV_VAR, str(tmp_path / "missing" / "tesseract.exe"))
    with pytest.raises(OcrUnavailableError, match=TESSERACT_ENV_VAR):
        find_tesseract()


def test_env_var_takes_precedence(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    fake = tmp_path / "tesseract.exe"
    fake.write_bytes(b"")
    monkeypatch.setenv(TESSERACT_ENV_VAR, str(fake))
    assert find_tesseract() == fake


def test_unreadable_image_raises_ocr_error(tmp_path: Path) -> None:
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"not an image")
    with pytest.raises(OcrError, match="broken.png"):
        ocr_image_file(broken)


# --- Real OCR (needs Tesseract + German language data) -----------------------------------


@pytest.mark.ocr
def test_ocr_reads_key_fields_from_noisy_scan(sample_invoice: Invoice, tmp_path: Path) -> None:
    # Default scan: skew, blur and dust specks. Numbers must survive the noise.
    scan = render_scanned_invoice(sample_invoice, tmp_path / "scan.png", dpi=200)

    pages = ocr_image_file(scan)

    assert len(pages) == 1
    text = _compact(pages[0])
    assert "RE-2026-00042" in text
    assert "03.11.2026" in text
    assert "1.215,05" in text
    assert "DE123456788" in text


@pytest.mark.ocr
def test_ocr_reads_german_umlauts_on_clean_scan(sample_invoice: Invoice, tmp_path: Path) -> None:
    # On noisy scans a speck can hide an umlaut dot, so umlauts are checked on a clean scan.
    # Downstream field parsing must therefore tolerate "Falligkeitsdatum" as well.
    scan = render_scanned_invoice(sample_invoice, tmp_path / "scan.png", dpi=200, specks=0)

    text = _compact(ocr_image_file(scan)[0])

    for word in ("Fälligkeitsdatum", "Bürotechnik", "München", "Musterstraße"):
        assert word in text


@pytest.mark.ocr
def test_ocr_reads_image_only_pdf(sample_invoice: Invoice, tmp_path: Path) -> None:
    scan = render_scanned_invoice(sample_invoice, tmp_path / "scan.pdf", dpi=200)

    pages = ocr_pdf(scan)

    assert len(pages) == 1
    assert "RE-2026-00042" in _compact(pages[0])


@pytest.mark.ocr
def test_ocr_reads_every_frame_of_multipage_tiff(sample_invoice: Invoice, tmp_path: Path) -> None:
    single = render_scanned_invoice(sample_invoice, tmp_path / "page.png", dpi=150)
    multipage = tmp_path / "two-pages.tif"
    with Image.open(single) as page:
        page.save(multipage, save_all=True, append_images=[page.copy()])

    pages = ocr_image_file(multipage)

    assert len(pages) == 2
    assert all("RE-2026-00042" in _compact(page) for page in pages)
