# AutoInvoice – RPA Invoice Processor

[![CI](https://github.com/erimcahitnurcan/autoinvoice/actions/workflows/ci.yml/badge.svg)](https://github.com/erimcahitnurcan/autoinvoice/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12%2B-blue)
![Coverage](https://img.shields.io/badge/coverage-99%25-brightgreen)
[![Ruff](https://img.shields.io/badge/code%20style-ruff-261230)](https://docs.astral.sh/ruff/)
![License](https://img.shields.io/badge/license-MIT-green)

AutoInvoice automates the processing of PDF, image and e-invoices (XRechnung, ZUGFeRD):
it extracts key fields, validates them, detects duplicates, stores the results and
generates reports. A bot watches an inbox folder and files every invoice by its result,
like an RPA process in accounts payable.

![AutoInvoice dashboard](docs/images/dashboard.png)

> **Data notice:** This project uses **synthetic invoices only**. No real customer data is
> included or required.

## Features

- **Synthetic German invoice generator** (reproducible, seed-based), including a demo set
  with deliberate faults
- **E-invoices:** reads XRechnung (UBL and CII) and ZUGFeRD / Factur-X, with safe XML
  parsing
- **Text extraction** from PDFs (PyMuPDF) and **OCR** for scans and images (Tesseract),
  routed automatically
- **Field extraction:** invoice number, dates, supplier, VAT ID, VAT rate, net and gross totals
- **Validation rules:** VAT ID check digit, date plausibility, VAT and total consistency,
  plus an optional online VAT ID check against EU VIES
- **Duplicate detection:** same file (SHA-256), same invoice (VAT ID + number), and
  reformatted resends (same supplier, date and total)
- **SQLite persistence:** exact money as integer cents, schema versioning and migration
- **CSV and Excel reports:** German Excel friendly, formula-injection safe
- **Streamlit dashboard:** KPIs, filters, charts, invoice details, document preview, downloads
- **RPA workflow:** inbox watching, filing by result, crash-safe, audit trail, Task Scheduler
- **Security hardening:** resource limits for hostile files, localhost-only dashboard
  (see [Security](#security))

## How it works

```mermaid
flowchart TD
    inbox[/"Inbox folder<br/>PDF, PNG, JPG, TIFF, XML"/] --> watcher["RPA watcher<br/>waits for complete files"]
    watcher --> einv{"E-invoice XML?<br/>.xml or embedded in PDF"}
    einv -- yes --> xml["Read EN 16931 fields<br/>UBL or CII"]
    einv -- no --> route{"Text layer?"}
    route -- yes --> text["PyMuPDF<br/>text extraction"]
    route -- no --> ocr["Tesseract OCR"]
    text --> check["Parse fields<br/>validate rules<br/>check duplicates"]
    ocr --> check
    xml --> check
    check --> db[("SQLite")]
    db --> folders["Filed into processed/,<br/>review/, duplicates/, failed/"]
    db --> reports["CSV and Excel reports"]
    db --> dashboard["Streamlit dashboard"]
```

Every step is a plain Python module with its own tests; the dashboard and the bot share
the same pipeline and database.

## Tech Stack

| Area        | Technology                  |
|-------------|-----------------------------|
| Language    | Python 3.12+                |
| PDF parsing | PyMuPDF                     |
| E-invoices  | defusedxml (XRechnung, ZUGFeRD) |
| OCR         | Tesseract, pytesseract      |
| Data        | pandas, SQLite              |
| Reporting   | CSV, Excel (openpyxl)       |
| UI          | Streamlit, Plotly           |
| Quality     | pytest, ruff, pip-audit, GitHub Actions |

## Project Structure

```
src/autoinvoice/   Application package
  models.py        Invoice domain model (Decimal money, derived totals)
  formatting.py    German number and date formatting
  synthetic/       Synthetic invoice generator, PDF renderer, scan simulator, faulty demo set
  extraction/      Text extraction: PDF text layer, Tesseract OCR and a router
  einvoice/        E-invoices: XRechnung / Factur-X XML reader, embedded XML in PDFs
  parsing/         Field extraction from text (OCR-tolerant regular expressions)
  validation/      Business rules and German VAT ID check digit
  pipeline.py      extract -> parse -> validate, per file or per folder
  storage/         SQLite repository (documents and validation issues)
  ingest.py        Store results with duplicate detection; re-runs are idempotent
  reporting/       Report data and summary, CSV and Excel export
  dashboard/       Streamlit app (data.py and charts.py are tested without a browser)
  rpa/             Inbox workflow: watcher, routing and moving, logging and audit trail
tests/             pytest test suite
data/samples/      Synthetic sample invoices
scripts/           Helper scripts
docs/images/       README screenshots
.github/           CI workflow and Dependabot configuration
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

Process and validate every invoice in a folder (exit code 1 if any invoice is
invalid or unreadable, so the script can be used in automation):

```powershell
python scripts/process_invoices.py data/samples --details
```

```
File                         Method    Invoice no.               Gross  Status
--------------------------------------------------------------------------------
falsche_summe.pdf            pdf_text  RE-2026-00901        129,00 EUR  INVALID (1)
                             - ERROR: gross total 129,00 EUR != net 100,00 EUR + VAT 19,00 EUR = 119,00 EUR
RE-2026-00001_scan.png       ocr       RE-2026-00001      6.773,46 EUR  OK
```

Store the results in SQLite (`data/output/autoinvoice.db`, not committed) and list them:

```powershell
python scripts/ingest_invoices.py data/samples
python scripts/ingest_invoices.py --list
```

```
  ID  File                         Invoice no.               Gross  Status        Duplicate
   1  RE-2026-00001.pdf            RE-2026-00001      6.773,46 EUR  valid
   2  RE-2026-00001_scan.pdf       RE-2026-00001      6.773,46 EUR  valid         #1 (same_invoice)
```

## Duplicate detection

| Case | Detected by | Result |
|------|-------------|--------|
| Same file again (re-run, renamed copy) | SHA-256 of the file content | skipped before processing, no OCR |
| Same invoice in another file (PDF + scan) | supplier VAT ID + invoice number, same gross | stored as `same_invoice` duplicate |
| Same number, different amount | supplier VAT ID + invoice number, other gross | stored as `conflicting_amount` |
| Other number, same supplier, date and gross | supplier VAT ID + invoice date + gross | stored as `possible_duplicate` |

Invoice numbers are compared without case, separators and leading zeros
(`RE-2026-00500` = `re-2026/500`); VAT IDs are normalised. The last rule catches an invoice
sent again under a reformatted number, the classic way to get paid twice. Duplicates are
never counted as payable.

## Database

Two tables: `documents` (one row per ingested file with the extracted fields,
status and duplicate link) and `issues` (validation issues per document).
Money is stored as **integer cents** because SQLite has no decimal type and REAL
would introduce rounding errors. All queries use parameters (`?`), so text read
from an invoice is never executed as SQL. `PRAGMA user_version` tracks the schema version.

## RPA workflow

The bot watches an inbox folder, processes every new invoice and files it by result:

```powershell
python scripts/run_workflow.py           # watch data/input until Ctrl+C
python scripts/run_workflow.py --once    # one pass, for scheduled runs
```

| Result | Moved to `data/output/...` |
|--------|----------------------------|
| valid | `processed/` |
| needs review or invalid | `review/` |
| same number, different amount, or a possible duplicate | `review/` (a human must decide) |
| same invoice in another file, or the identical file again | `duplicates/` |
| unreadable or not an invoice file type | `failed/` |

* **Waits for complete files:** a file is handled only after its size and modification
  time stayed the same across two polls, so half-copied PDFs are never read.
  Temporary files (`~$...`, `.part`, `.crdownload`, `.tmp`) and subfolders are ignored.
* **Crash-safe:** the database is written before the file is moved. If the bot stops in
  between, the next pass recognises the file at the same path and finishes the move
  instead of filing it as a duplicate. A file that is still open elsewhere, or a busy
  database, leaves it in the inbox for a retry; any other error moves it to `failed/`,
  so one malformed file can never block the bot.
* **Never overwrites:** name clashes become `invoice (1).pdf`, `invoice (2).pdf`, ...
* **Traceable:** `data/output/logs/autoinvoice.log` (rotating, for operators) and
  `data/output/logs/audit.jsonl` (append-only, one JSON line per file and decision).
* The database keeps the new location, so the dashboard preview still works after a move.
* Polling instead of file-system events: no extra dependency, and it behaves the same
  on network shares, where change notifications are unreliable.

### Run it with the Windows Task Scheduler

Run once in PowerShell from the project root to register a pass every 15 minutes
(remove it again with `Unregister-ScheduledTask -TaskName AutoInvoice`):

```powershell
$action = New-ScheduledTaskAction -Execute "$PWD\.venv\Scripts\python.exe" -Argument "scripts\run_workflow.py --once" -WorkingDirectory $PWD
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 15)
Register-ScheduledTask -TaskName "AutoInvoice" -Action $action -Trigger $trigger
```

`--once` exits with code 1 when a file had to stay in the inbox, so the Task Scheduler
history shows failed runs.

## Dashboard

```powershell
streamlit run src/autoinvoice/dashboard/app.py
```

Opens at http://localhost:8501. Click **Create demo inbox** in the sidebar to generate
synthetic invoices with deliberate faults (manipulated total, wrong VAT ID check digit,
future date, unusual VAT rate, corrected copy, re-sent copy, damaged upload) and process
them, or **Process folder** to ingest your own inbox (default `data/input`).

* **KPI cards:** issues, documents that need attention, duplicates and the payable total.
* **Invoices:** search and filter by status and supplier, hide duplicates, select a row.
* **Validation summary:** status split, issues by severity, top issue types, payable per supplier.
* **Details:** detected issues, extracted fields and a preview of the original document.
* **Downloads:** the CSV and Excel reports from Phase 6.

The database defaults to `data/output/autoinvoice.db`; change it with the `AUTOINVOICE_DB`
environment variable. Viewing never creates an empty database. The dashboard has no login, so
`.streamlit/config.toml` makes it listen on localhost only, and **Process folder** accepts only
folders inside `data/`.

Chart choices follow a data-visualisation guide: a segmented bar instead of a donut
(lengths compare better than angles), fixed status colours that always come with a label,
one hue for rankings, and HTML-escaped labels because supplier names are untrusted input.

## Reports

```powershell
python scripts/export_reports.py
```

writes three files to `data/output/reports/` (not committed):

| File | Content |
|------|---------|
| `invoice_report.xlsx` | **Summary** (status counts, payable totals, totals per supplier), **Invoices** (one row per document, coloured status, filters) and **Issues** |
| `invoices.csv` | one row per document |
| `issues.csv` | one row per validation issue |

* **Payable** means readable, without validation errors and not a duplicate; these
  are the totals accounts payable would actually pay.
* CSV defaults to German Excel: `;` separator, decimal comma, `DD.MM.YYYY`, UTF-8 with
  BOM. Use `--csv-style standard` for `,`, decimal point and ISO dates (e.g. pandas).
* In Excel, amounts and dates are real numbers and dates, so they can be summed and sorted.
* **CSV/formula injection:** file names and invoice text are untrusted. A file called
  `=HYPERLINK(...).pdf` must not become a formula on the accountant's machine. CSV cells
  starting with `= + - @` get a leading apostrophe; Excel cells are always written as text cells.

## Validation rules

| Rule | Severity |
|------|----------|
| Required field missing (number, date, VAT ID, net, VAT, gross) | error |
| Net + VAT ≠ gross (1 cent tolerance) | error |
| VAT amount ≠ net × VAT rate | error |
| German VAT ID wrong format or check digit (ISO 7064 MOD 11,10) | error |
| Invoice date in the future, due date before invoice date | error |
| VAT rate other than 19 %, 7 %, 0 % | warning |
| Due date, supplier name, VAT rate or currency missing | warning |
| Foreign VAT ID (format only, not verified offline) | warning |
| ZUGFeRD PDF whose embedded XML could not be used | warning |
| Gross total zero or negative (credit note?) | warning |

Status per invoice: `valid` (no issues), `needs_review` (warnings only),
`invalid` (at least one error), `failed` (file could not be read).

## E-invoices (XRechnung, ZUGFeRD)

Since 2025 German businesses must be able to receive structured e-invoices (EN 16931).
Their data is XML, so AutoInvoice reads it directly instead of guessing from text:

| Input | Read from | Method shown |
|-------|-----------|--------------|
| XRechnung `.xml`, UBL 2.1 syntax | the XML | XRechnung (UBL) |
| XRechnung `.xml`, UN/CEFACT CII syntax | the XML | XRechnung (CII) |
| ZUGFeRD 2.x / Factur-X PDF | the embedded XML (`factur-x.xml`, `zugferd-invoice.xml`, `xrechnung.xml`) | ZUGFeRD / Factur-X |

The fields (number, dates, supplier, VAT ID, net, VAT rate, VAT, gross, currency) then go
through the same validation, VIES check, duplicate detection and filing as any other
invoice: a tampered total in an XML is just as invalid as in a PDF, and the same invoice
received as XML and as PDF is a duplicate.

* **Hybrid PDFs:** the XML is the legal invoice and wins over the printed text. If the
  embedded XML cannot be used (damaged, too large, ZUGFeRD 1.0, or the Factur-X profiles
  MINIMUM / BASIC WL, which are not full invoices), the PDF text is read as usual and the
  invoice gets the warning `e_invoice_not_used`, so a person looks at it.
* **Credit notes** (UBL `CreditNote`, or a credit-note type code such as 381) are not
  processed: they end up in `failed/`, never as payable invoices.
* **Safe parsing:** XML is parsed with `defusedxml`; documents with a DTD are rejected, so
  entity expansion ("billion laughs") and external entities cannot work. Embedded files
  are unpacked with a 25 MB cap, whatever size the PDF claims.
* **Not checked:** full conformance (XSD, Schematron, the official KoSIT validator). The
  project checks the invoice's content, not its formal syntax.

The demo set contains one XRechnung in each syntax and one ZUGFeRD PDF, all synthetic.

## Online VAT ID check (VIES)

The offline rules check a VAT ID's format and German check digit, but not whether the
number is actually registered. The optional online check asks the EU's
[VIES](https://ec.europa.eu/taxation_customs/vies/) service. It is **off by default**:

```powershell
python scripts/run_workflow.py --vies
```

In the dashboard, turn on **Check VAT IDs online (VIES)** in the sidebar before
**Process folder**.

| VIES answer | Issue | Result |
|-------------|-------|--------|
| registered | none (a foreign ID also loses its "not verified offline" warning) | unchanged |
| not registered | `vat_id_not_registered` (error) | invalid, `review/`, not payable |
| not reachable | `vat_id_not_checked` (warning) | needs review; processing continues |

Built for an unreliable external service:

* **Resilient:** 10 s timeout, two retries with backoff; VIES errors, broken or oversized
  answers count as "not reachable". The bot never stops because of VIES.
* **Considerate:** definite answers are cached in SQLite for 24 hours; after an outage,
  VIES is left alone for 60 seconds instead of being asked for every file.
* **Private:** only the VAT ID is sent. VIES may answer with a company's name and address;
  they are never stored or shown (a random synthetic ID could belong to a real firm).
* **Tested without internet:** the client is tested against a local fake server. One live
  test against the EU's test endpoint runs only on request: `pytest -m network`.

The synthetic demo invoices use invented VAT IDs, so with the check on they are reported
as not registered: exactly what the check is for.

## Security

Invoices are untrusted input, so the project treats them that way:

* **Resource limits** (`extraction/limits.py`): at most 25 MB, 20 pages and 50 megapixels
  per page, checked *before* rendering or decoding; embedded e-invoice files are unpacked
  with the same 25 MB cap.
* **XML:** e-invoices are parsed with `defusedxml`; a DTD is rejected, so XXE and entity
  expansion attacks fail. Decompression bombs, giant PDF pages
  and endless PDFs end up in `failed/` instead of exhausting memory.
* **Dashboard:** no login, so it listens on `localhost` only, with a Host allow-list against
  DNS rebinding. The database path is not editable in the browser, and **Process folder**
  accepts only folders inside `data/` (network paths would leak Windows credentials).
* **Output encoding:** SQL uses placeholders only; CSV/Excel cells cannot become formulas;
  file names and invoice text are escaped in HTML, Markdown, charts and log lines.
* **Duplicate payments:** see [Duplicate detection](#duplicate-detection); concurrent runs
  (scheduled bot + dashboard) re-check under SQLite's write lock before storing.
* **Data:** every invoice in this repository is synthetic; no secrets are stored.

## How text extraction works

| Input                          | Method                   | Speed           |
|--------------------------------|--------------------------|-----------------|
| PDF with text layer            | PyMuPDF reads text       | milliseconds    |
| PDF without text layer (scan)  | render at 300 DPI → OCR  | ~1–2 s per page |
| PNG / JPEG / TIFF / BMP        | preprocess → OCR         | ~1–2 s per page |
| XRechnung XML, ZUGFeRD PDF     | XML read as data         | milliseconds    |

OCR preprocessing: EXIF orientation fix, grayscale, upscaling of low-resolution images
and contrast stretching. A denoising median filter was tried and removed: it erased the
small dots of German umlauts ("Fälligkeitsdatum" became "Falligkeitsdatum").

## Testing and CI

Run the tests with a coverage report, the linter and the dependency audit:

```powershell
pytest --cov --cov-report=term-missing
ruff check .
pip-audit -r requirements.txt
```

GitHub Actions runs the same checks on every push and pull request
(`.github/workflows/ci.yml`): ruff, the test suite on Windows with Python 3.12 and 3.13,
and pip-audit. The CI runner has no Tesseract, so tests marked `ocr` are skipped there
and run locally. Actions are pinned to commit SHAs, and Dependabot proposes updates weekly.

## License

MIT
