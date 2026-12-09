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
- [ ] OCR for scanned PDFs and images (Tesseract)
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
  synthetic/       Synthetic invoice generator and PDF renderer
  extraction/      PDF and OCR text extraction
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

## Usage

Generate synthetic invoices (written to `data/samples/` by default):

```powershell
python scripts/generate_samples.py --count 5 --seed 2026
```

Print the extracted text of a PDF:

```powershell
python scripts/extract_text.py data/samples/RE-2026-00001.pdf
```

Run the tests with a coverage report:

```powershell
pytest --cov=autoinvoice --cov-report=term-missing
```

## License

MIT
