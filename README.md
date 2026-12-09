# AutoInvoice – RPA Invoice Processor

![Python](https://img.shields.io/badge/python-3.12%2B-blue)
![Status](https://img.shields.io/badge/status-in%20development-orange)
![License](https://img.shields.io/badge/license-MIT-green)

AutoInvoice automates the processing of PDF and image invoices: it extracts key fields,
validates them, detects duplicates, stores the results and generates reports.

> **Data notice:** This project uses **synthetic invoices only**. No real customer data is
> included or required.

## Features (Roadmap)

- [x] Project setup and tooling
- [x] Synthetic German invoice generator (reproducible, seed-based)
- [x] Text extraction from PDFs (PyMuPDF)
- [x] OCR for scanned PDFs and images (Tesseract), with automatic PDF-text/OCR routing
- [ ] Field extraction: invoice number, dates, VAT, net and gross totals
- [ ] Validation rules (format, date plausibility, VAT and total consistency)
- [ ] Duplicate invoice detection
- [ ] SQLite persistence
- [ ] CSV and Excel reports
- [ ] Streamlit dashboard
- [ ] RPA workflow (folder watching and automated processing)

## Tech Stack

| Area        | Technology                  |
|-------------|-----------------------------|
| Language    | Python 3.12+                |
| PDF parsing | PyMuPDF                     |
| OCR         | Tesseract, pytesseract      |
| Data        | pandas, SQLite              |
| Reporting   | CSV, Excel (openpyxl)       |
| UI          | Streamlit                   |
| Quality     | pytest, ruff                |

## Project Structure

```
src/autoinvoice/   Application package
  models.py        Invoice domain model (Decimal money, derived totals)
  formatting.py    German number and date formatting
  synthetic/       Synthetic invoice generator, PDF renderer and scan simulator
  extraction/      Text extraction: PDF text layer, Tesseract OCR and a router
  validation/      Business rule validation
  storage/         SQLite persistence and duplicate detection
  reporting/       CSV and Excel export
  dashboard/       Streamlit app
tests/             pytest test suite
data/samples/      Synthetic sample invoices
scripts/           Helper scripts
```

## Getting Started (Windows)

```powershell
git clone https://github.com/<your-username>/autoinvoice.git
cd autoinvoice
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pip install -e .
pytest
```

### Tesseract OCR (for scanned invoices)

Tesseract is a separate program. Install it and add the German language model:

```powershell
winget install -e --id UB-Mannheim.TesseractOCR
```

Then, in a PowerShell **run as administrator**:

```powershell
Invoke-WebRequest "https://github.com/tesseract-ocr/tessdata/raw/main/deu.traineddata" -OutFile "C:\Program Files\Tesseract-OCR\tessdata\deu.traineddata"
```

AutoInvoice finds Tesseract on `PATH` or in `C:\Program Files\Tesseract-OCR`. For other
locations set `AUTOINVOICE_TESSERACT_CMD` to the full path of `tesseract.exe`.
Tests marked `ocr` are skipped automatically when Tesseract or the German model is missing.

## Usage

Generate synthetic invoices (written to `data/samples/` by default):

```powershell
python scripts/generate_samples.py --count 5 --seed 2026
```

Also create simulated scans (PNG image and image-only PDF):

```powershell
python scripts/generate_samples.py --scan-formats png pdf
```

Print the extracted text of any invoice file. Digital PDFs are read directly,
scanned PDFs and images go through OCR:

```powershell
python scripts/extract_text.py data/samples/RE-2026-00001.pdf data/samples/RE-2026-00001_scan.png
```

## How text extraction works

| Input                          | Method                   | Speed           |
|--------------------------------|--------------------------|-----------------|
| PDF with text layer            | PyMuPDF reads text       | milliseconds    |
| PDF without text layer (scan)  | render at 300 DPI → OCR  | ~1–2 s per page |
| PNG / JPEG / TIFF / BMP        | preprocess → OCR         | ~1–2 s per page |

OCR preprocessing: EXIF orientation fix, grayscale, upscaling of low-resolution images
and contrast stretching. A denoising median filter was tried and removed: it erased the
small dots of German umlauts ("Fälligkeitsdatum" became "Falligkeitsdatum").

Run the tests with a coverage report:

```powershell
pytest --cov=autoinvoice --cov-report=term-missing
```

## License

MIT
