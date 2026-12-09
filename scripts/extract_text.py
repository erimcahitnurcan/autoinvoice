"""Print the text of invoice files (digital PDFs directly, scans via OCR).

Usage (from the project root, with the virtual environment active):

    python scripts/extract_text.py data/samples/RE-2026-00001.pdf
    python scripts/extract_text.py data/samples/RE-2026-00001_scan.png
"""

import argparse
import sys
import time
from pathlib import Path

from autoinvoice.extraction import ExtractionError, extract_text


def main() -> int:
    parser = argparse.ArgumentParser(description="Print the text of PDF or image invoices.")
    parser.add_argument("files", nargs="+", type=Path, help="PDF or image file(s) to read")
    parser.add_argument("--lang", default="deu+eng", help="Tesseract languages (default: deu+eng)")
    args = parser.parse_args()

    exit_code = 0
    for file in args.files:
        print(f"===== {file} =====")
        started = time.perf_counter()
        try:
            result = extract_text(file, lang=args.lang)
        except (FileNotFoundError, ExtractionError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            exit_code = 1
            continue

        elapsed = time.perf_counter() - started
        print(f"method: {result.method} | pages: {result.page_count} | {elapsed:.1f}s\n")
        print(result.text)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
