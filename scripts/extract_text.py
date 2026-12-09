"""Print the text layer of one or more PDFs.

Usage (from the project root, with the virtual environment active):

    python scripts/extract_text.py data/samples/RE-2026-00001.pdf
"""

import argparse
import sys
from pathlib import Path

from autoinvoice.extraction import PdfExtractionError, extract_pdf_text


def main() -> int:
    parser = argparse.ArgumentParser(description="Print the text layer of PDF files.")
    parser.add_argument("pdfs", nargs="+", type=Path, help="PDF file(s) to read")
    args = parser.parse_args()

    exit_code = 0
    for pdf in args.pdfs:
        print(f"===== {pdf} =====")
        try:
            result = extract_pdf_text(pdf)
        except (FileNotFoundError, PdfExtractionError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            exit_code = 1
            continue

        print(f"pages: {result.page_count} | text layer: {result.has_text_layer}\n")
        print(result.text if result.has_text_layer else "(no text layer -> needs OCR)")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
