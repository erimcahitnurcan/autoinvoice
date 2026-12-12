"""Find the invoice XML embedded in a ZUGFeRD / Factur-X PDF.

The embedded file comes from outside and is compressed, and its declared size is
whatever the sender wrote. MuPDF unpacks an embedded file without a size limit,
so before asking it for one, every embedded stream in the PDF is unpacked here
with a hard cap: a small PDF must not expand into gigabytes (a "zip bomb").
"""

import re
import zlib
from pathlib import Path

import pymupdf

from autoinvoice.einvoice.reader import EInvoiceError
from autoinvoice.extraction.limits import MAX_FILE_BYTES

# Names used by Factur-X / ZUGFeRD 2.x and XRechnung-in-PDF, in priority order.
EMBEDDED_NAMES = ("factur-x.xml", "zugferd-invoice.xml", "xrechnung.xml")
_LIMIT_TEXT = f"{MAX_FILE_BYTES // (1024 * 1024)} MB"
# A file specification's /EF dictionary, inline or referenced, and the streams it names.
_EF_INLINE = re.compile(rb"/EF\s*<<(.*?)>>", re.DOTALL)
_EF_REFERENCE = re.compile(rb"/EF\s+(\d+)\s+\d+\s+R")
_STREAM_REFERENCE = re.compile(rb"/(?:U?F|DOS|Mac|Unix)\s+(\d+)\s+\d+\s+R")


class EmbeddedInvoiceError(EInvoiceError):
    """The PDF has embedded data that cannot be taken out safely."""


def find_embedded_invoice(path: str | Path) -> bytes | None:
    """The embedded invoice XML of a PDF, or None if it has none.

    Raises:
        EmbeddedInvoiceError: an embedded stream is too large, damaged or uses an
            encoding that cannot be checked safely.
        EInvoiceError: the PDF itself cannot be opened.
    """
    try:
        with pymupdf.open(path) as doc:
            by_lower = {name.lower(): name for name in doc.embfile_names()}
            match = next((by_lower[n] for n in EMBEDDED_NAMES if n in by_lower), None)
            if match is None:
                return None
            streams = _embedded_streams(doc)
            if not streams:  # nothing found that we could check: do not let MuPDF unpack it
                raise EmbeddedInvoiceError("embedded file cannot be located safely")
            for xref in sorted(streams):
                _check_stream(doc, xref)
            return doc.embfile_get(match)
    except EInvoiceError:
        raise
    except (RuntimeError, ValueError) as exc:  # pymupdf.FileDataError is a RuntimeError
        raise EInvoiceError(f"cannot read the PDF's attachments: {exc}") from exc


def _embedded_streams(doc: pymupdf.Document) -> set[int]:
    """Every stream any file specification in the PDF points to as embedded data.

    ``/Type /EmbeddedFile`` is optional, so streams are found through the ``/EF``
    entries that MuPDF itself follows, in every object (file specifications are
    often inline in a name tree).
    """
    streams: set[int] = set()
    for xref in range(1, doc.xref_length()):
        if doc.xref_get_key(xref, "Type") == ("name", "/EmbeddedFile"):
            streams.add(xref)
        if doc.xref_is_stream(xref):
            continue
        source = doc.xref_object(xref, compressed=True).encode("latin-1", "replace")
        for block in _EF_INLINE.findall(source):
            streams.update(int(x) for x in _STREAM_REFERENCE.findall(block))
        for ef_xref in _EF_REFERENCE.findall(source):
            ef = doc.xref_object(int(ef_xref), compressed=True).encode("latin-1", "replace")
            streams.update(int(x) for x in _STREAM_REFERENCE.findall(ef))
    return {x for x in streams if 0 < x < doc.xref_length() and doc.xref_is_stream(x)}


def _check_stream(doc: pymupdf.Document, xref: int) -> None:
    """Unpack one embedded stream with a cap; raise if it is not provably small."""
    filter_type, filter_value = doc.xref_get_key(xref, "Filter")
    params_type, _ = doc.xref_get_key(xref, "DecodeParms")
    raw = doc.xref_stream_raw(xref) or b""
    if filter_type == "null":
        size = len(raw)
    elif filter_value == "/FlateDecode" and params_type == "null":
        try:
            size = len(zlib.decompressobj().decompress(raw, MAX_FILE_BYTES + 1))
        except zlib.error as exc:
            raise EmbeddedInvoiceError("embedded file is damaged") from exc
    else:
        raise EmbeddedInvoiceError("embedded file uses an unsupported encoding")
    if size > MAX_FILE_BYTES:
        raise EmbeddedInvoiceError(f"embedded file larger than {_LIMIT_TEXT}")
