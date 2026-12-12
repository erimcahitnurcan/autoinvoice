"""OCR for scanned invoices with Tesseract (via pytesseract).

Tesseract is a separate program, not a Python package. It is located in this order:

1. the ``AUTOINVOICE_TESSERACT_CMD`` environment variable (full path to the binary),
2. ``tesseract`` on the system ``PATH``,
3. the default Windows install folder ``C:\\Program Files\\Tesseract-OCR``.
"""

import os
import shutil
from functools import cache
from pathlib import Path

import pymupdf
import pytesseract
from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError

from autoinvoice.extraction import limits
from autoinvoice.extraction.errors import OcrError, OcrUnavailableError

TESSERACT_ENV_VAR = "AUTOINVOICE_TESSERACT_CMD"
WINDOWS_DEFAULT_PATH = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")

# German first (umlauts, "ß"), English as a fallback for mixed-language invoices.
DEFAULT_LANG = "deu+eng"
# Scans are rendered at 300 DPI: Tesseract's accuracy drops noticeably below ~200 DPI.
DEFAULT_DPI = 300
# Images narrower than this (an A4 page below ~200 DPI) are enlarged before OCR.
_MIN_WIDTH = 1600
# "Assume a single uniform block of text" keeps table rows on one line.
_TESSERACT_CONFIG = "--psm 6"


def find_tesseract() -> Path:
    """Return the path of the Tesseract binary or raise ``OcrUnavailableError``."""
    configured = os.environ.get(TESSERACT_ENV_VAR)
    if configured:
        path = Path(configured)
        if not path.is_file():
            raise OcrUnavailableError(f"{TESSERACT_ENV_VAR} points to a missing file: {path}")
        return path

    on_path = shutil.which("tesseract")
    if on_path:
        return Path(on_path)

    if WINDOWS_DEFAULT_PATH.is_file():
        return WINDOWS_DEFAULT_PATH

    raise OcrUnavailableError(
        "Tesseract was not found. Install it (Windows: winget install UB-Mannheim.TesseractOCR) "
        f"or set {TESSERACT_ENV_VAR} to the full path of tesseract.exe."
    )


def check_ocr_ready(lang: str = DEFAULT_LANG) -> None:
    """Raise ``OcrUnavailableError`` unless Tesseract and every language in ``lang`` exist."""
    missing = set(lang.split("+")) - _installed_languages(find_tesseract())
    if missing:
        raise OcrUnavailableError(
            f"Tesseract language data missing: {', '.join(sorted(missing))}. "
            "Download <lang>.traineddata from https://github.com/tesseract-ocr/tessdata "
            "into Tesseract's tessdata folder."
        )


def preprocess(image: Image.Image) -> Image.Image:
    """Prepare an image for OCR.

    Steps: fix camera orientation, grayscale, upscale small images and stretch the
    contrast. Binarisation is left to Tesseract, whose built-in Otsu thresholding
    works well on clean grayscale.

    No median/denoise filter on purpose: at 200 DPI the dots of "ä", "ö", "ü" are only
    about 2 px wide and a 3x3 median erased them ("Fälligkeitsdatum" -> "Falligkeitsdatum").
    With the German model, dust specks produced no stray characters in our tests.
    """
    image = ImageOps.exif_transpose(image)
    image = image.convert("L")
    if image.width < _MIN_WIDTH:
        height = round(image.height * _MIN_WIDTH / image.width)
        limits.check_pixels(_MIN_WIDTH, height, "upscaled image")  # 1 px wide stays cheap
        image = image.resize((_MIN_WIDTH, height), resample=Image.Resampling.LANCZOS)
    return ImageOps.autocontrast(image, cutoff=1)


def ocr_image(image: Image.Image, *, lang: str = DEFAULT_LANG) -> str:
    """Return the text Tesseract recognises in ``image``."""
    check_ocr_ready(lang)
    pytesseract.pytesseract.tesseract_cmd = str(find_tesseract())
    try:
        return pytesseract.image_to_string(preprocess(image), lang=lang, config=_TESSERACT_CONFIG)
    except pytesseract.TesseractError as exc:
        raise OcrError(f"Tesseract failed: {exc}") from exc


def ocr_image_file(path: str | Path, *, lang: str = DEFAULT_LANG) -> tuple[str, ...]:
    """OCR an image file; multi-page TIFFs return one string per page."""
    path = Path(path)
    frames: list[Image.Image] = []
    try:
        with Image.open(path) as image:  # reads only the header; pixels are decoded later
            for index, frame in enumerate(ImageSequence.Iterator(image)):
                limits.check_page_count(index + 1, path.name)
                limits.check_pixels(frame.width, frame.height, path.name)
                frames.append(frame.copy())
    except Image.DecompressionBombError as exc:  # Pillow's own, stricter safety net
        raise limits.ResourceLimitError(f"{path.name}: {exc}") from exc
    except (UnidentifiedImageError, OSError) as exc:
        raise OcrError(f"cannot read image {path.name}: {exc}") from exc

    return tuple(ocr_image(frame, lang=lang) for frame in frames)


def ocr_pdf(
    path: str | Path, *, lang: str = DEFAULT_LANG, dpi: int = DEFAULT_DPI
) -> tuple[str, ...]:
    """Render every PDF page as an image and OCR it; returns one string per page."""
    path = Path(path)
    pages: list[str] = []
    with pymupdf.open(path) as doc:
        limits.check_page_count(doc.page_count, path.name)
        for page in doc:
            # Check the bitmap size before rendering: MuPDF would allocate it in full.
            zoom = dpi / 72
            name = f"{path.name} page {page.number + 1}"
            limits.check_pixels(page.rect.width * zoom, page.rect.height * zoom, name)
            pixmap = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
            image = Image.frombytes("L", (pixmap.width, pixmap.height), pixmap.samples)
            pages.append(ocr_image(image, lang=lang))
    return tuple(pages)


@cache
def _installed_languages(tesseract: Path) -> frozenset[str]:
    pytesseract.pytesseract.tesseract_cmd = str(tesseract)
    try:
        return frozenset(pytesseract.get_languages(config=""))
    except (pytesseract.TesseractError, OSError) as exc:
        raise OcrUnavailableError(f"cannot run Tesseract at {tesseract}: {exc}") from exc
