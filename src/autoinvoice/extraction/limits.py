"""Resource limits for untrusted invoice files.

Invoices arrive from outside (e-mail attachments, uploads). Without limits a single
file can exhaust memory or CPU: a small PNG that decompresses to billions of pixels,
a PDF page rendered at 300 DPI into a 60000 x 60000 bitmap, or a PDF with thousands
of pages to OCR. Every check runs *before* the expensive step.

Limits are module attributes, read at call time, so a deployment (or a test) can
adjust them in one place.
"""

from pathlib import Path

from autoinvoice.extraction.errors import ExtractionError

MAX_FILE_BYTES = 25 * 1024 * 1024  # 25 MB, far above a normal invoice (< 1 MB)
MAX_PAGES = 20  # invoices are a few pages; long documents belong to a human
MAX_PIXELS = 50_000_000  # per page or image: A4 at 600 DPI is about 35 Mpx


class ResourceLimitError(ExtractionError):
    """The file is too large, has too many pages or would decode to too many pixels."""


def check_file_size(path: Path) -> None:
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        raise ResourceLimitError(
            f"{path.name}: file size {size:,} bytes exceeds the limit of {MAX_FILE_BYTES:,}"
        )


def check_page_count(count: int, name: str) -> None:
    if count > MAX_PAGES:
        raise ResourceLimitError(f"{name}: {count} pages exceed the limit of {MAX_PAGES}")


def check_pixels(width: float, height: float, name: str) -> None:
    pixels = int(width) * int(height)
    if pixels > MAX_PIXELS:
        raise ResourceLimitError(
            f"{name}: {int(width)} x {int(height)} = {pixels:,} pixels exceed the limit "
            f"of {MAX_PIXELS:,}"
        )
