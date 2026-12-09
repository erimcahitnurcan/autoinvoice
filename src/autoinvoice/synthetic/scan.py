"""Simulate scanned paper invoices.

A digitally rendered invoice is rasterised to a grayscale image and then slightly
degraded (skew, blur, dust specks) so that it looks like the output of an office
scanner. The result has no text layer, so it can only be read with OCR.
"""

import io
import random
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFilter

from autoinvoice.models import Invoice
from autoinvoice.synthetic.pdf_renderer import render_invoice_pdf_bytes

IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".tif", ".tiff"})
SCAN_SUFFIXES = IMAGE_SUFFIXES | {".pdf"}

_WHITE = 255
_JPEG_QUALITY = 85


def render_scanned_invoice(
    invoice: Invoice,
    path: str | Path,
    *,
    dpi: int = 200,
    skew_degrees: float = 0.8,
    blur_radius: float = 0.6,
    specks: int = 150,
    seed: int | None = 0,
) -> Path:
    """Write a scan-like version of ``invoice`` to ``path``.

    The file type follows the suffix: ``.png``, ``.jpg``/``.jpeg``, ``.tif``/``.tiff``
    or ``.pdf`` (an image-only PDF without a text layer).
    """
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in SCAN_SUFFIXES:
        raise ValueError(f"unsupported scan format {suffix!r}, use one of {sorted(SCAN_SUFFIXES)}")

    image = rasterize_invoice(invoice, dpi=dpi)
    image = _degrade(image, random.Random(seed), skew_degrees, blur_radius, specks)

    path.parent.mkdir(parents=True, exist_ok=True)
    if suffix == ".pdf":
        _save_image_only_pdf(image, path)
    elif suffix in {".jpg", ".jpeg"}:
        image.save(path, quality=_JPEG_QUALITY, dpi=(dpi, dpi))
    else:
        image.save(path, dpi=(dpi, dpi))
    return path


def rasterize_invoice(invoice: Invoice, *, dpi: int) -> Image.Image:
    """Render the invoice's PDF page as a grayscale image."""
    with pymupdf.open(stream=render_invoice_pdf_bytes(invoice), filetype="pdf") as doc:
        pixmap = doc[0].get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
        return Image.frombytes("L", (pixmap.width, pixmap.height), pixmap.samples)


def _degrade(
    image: Image.Image,
    rng: random.Random,
    skew_degrees: float,
    blur_radius: float,
    specks: int,
) -> Image.Image:
    if skew_degrees:
        image = image.rotate(
            skew_degrees, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=_WHITE
        )
    if blur_radius:
        image = image.filter(ImageFilter.GaussianBlur(blur_radius))
    if specks:
        draw = ImageDraw.Draw(image)
        for _ in range(specks):
            x, y = rng.randrange(image.width), rng.randrange(image.height)
            size = rng.choice((1, 1, 2))
            draw.ellipse((x, y, x + size, y + size), fill=rng.randint(60, 160))
    return image


def _save_image_only_pdf(image: Image.Image, path: Path) -> None:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    width, height = pymupdf.paper_size("a4")
    with pymupdf.open() as doc:
        page = doc.new_page(width=width, height=height)
        page.insert_image(page.rect, stream=buffer.getvalue())
        # Without deflate the image is stored uncompressed (~4 MB per A4 page at 200 DPI).
        doc.save(path, deflate=True, deflate_images=True, garbage=3)
