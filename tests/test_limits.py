"""Resource limits for untrusted invoice files (decompression bombs, huge or endless PDFs)."""

import logging
from datetime import date
from pathlib import Path

import pymupdf
import pytest
from PIL import Image

from autoinvoice.extraction import ResourceLimitError, extract_text, limits
from autoinvoice.extraction.ocr import preprocess
from autoinvoice.pipeline import ProcessingStatus, process_document
from autoinvoice.rpa import Destination, WorkflowFolders, run_once
from autoinvoice.storage import InvoiceDatabase


def _blank_pdf(path: Path, *, pages: int = 1, size: tuple[float, float] = (595, 842)) -> Path:
    """An image-free, text-free PDF: it takes the OCR route."""
    with pymupdf.open() as doc:
        for _ in range(pages):
            doc.new_page(width=size[0], height=size[1])
        doc.save(path)
    return path


def test_file_size_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "MAX_FILE_BYTES", 100)
    pdf = _blank_pdf(tmp_path / "big.pdf")

    with pytest.raises(ResourceLimitError, match="file size"):
        extract_text(pdf)


def test_huge_pdf_page_is_refused_before_rendering(tmp_path: Path) -> None:
    # 14400 pt is the largest PDF page; at 300 DPI it would be a 60000 x 60000 bitmap.
    pdf = _blank_pdf(tmp_path / "huge.pdf", size=(14400, 14400))

    with pytest.raises(ResourceLimitError, match="pixels"):
        extract_text(pdf)


def test_page_count_limit_for_scanned_pdf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "MAX_PAGES", 3)
    pdf = _blank_pdf(tmp_path / "long.pdf", pages=5)

    with pytest.raises(ResourceLimitError, match="pages"):
        extract_text(pdf)


def test_page_count_limit_for_text_pdf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "MAX_PAGES", 3)
    pdf = tmp_path / "long_text.pdf"
    with pymupdf.open() as doc:
        for _ in range(5):
            doc.new_page().insert_text((50, 80), "Rechnungsnummer: RE-2026-00001 " * 3)
        doc.save(pdf)

    with pytest.raises(ResourceLimitError, match="pages"):
        extract_text(pdf)


def test_image_pixel_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "MAX_PIXELS", 1_000_000)
    image = tmp_path / "big.png"
    Image.new("L", (2000, 2000), 255).save(image)

    with pytest.raises(ResourceLimitError, match="pixels"):
        extract_text(image)


def test_pillow_decompression_bomb_becomes_a_limit_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    image = tmp_path / "bomb.png"
    Image.new("L", (2000, 2000), 255).save(image)
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1_000_000)  # 4 Mpx > 2x limit -> error

    with pytest.raises(ResourceLimitError):
        extract_text(image)


def test_tiff_frame_limit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "MAX_PAGES", 2)
    tiff = tmp_path / "many.tif"
    frames = [Image.new("L", (100, 100), 255) for _ in range(4)]
    frames[0].save(tiff, save_all=True, append_images=frames[1:])

    with pytest.raises(ResourceLimitError, match="pages"):
        extract_text(tiff)


def test_upscaling_a_thin_image_is_limited_too() -> None:
    # 1 px wide and 100 000 px tall: harmless now, 160 Gpx after upscaling to 1600 px.
    thin = Image.new("L", (1, 100_000), 255)

    with pytest.raises(ResourceLimitError, match="pixels"):
        preprocess(thin)


def test_pipeline_reports_a_limit_as_failed(tmp_path: Path) -> None:
    pdf = _blank_pdf(tmp_path / "huge.pdf", size=(14400, 14400))

    result = process_document(pdf)

    assert result.status is ProcessingStatus.FAILED
    assert "pixels" in result.error


def test_rpa_moves_an_oversized_file_to_failed_on_the_first_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Regression for the audit finding: the file used to stay in the inbox forever.
    logging.getLogger("autoinvoice.rpa").disabled = True
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1_000_000)
    folders = WorkflowFolders.under(tmp_path / "out", inbox=tmp_path / "inbox")
    folders.ensure()
    Image.new("L", (2000, 2000), 255).save(folders.inbox / "bomb.png")

    with InvoiceDatabase(tmp_path / "rpa.db") as db:
        [result] = run_once(folders, db, today=date(2026, 12, 10), settle_seconds=0)

    logging.getLogger("autoinvoice.rpa").disabled = False
    assert result.destination is Destination.FAILED
    assert result.error is None
    assert (folders.failed / "bomb.png").is_file()
    assert not (folders.inbox / "bomb.png").exists()
