# E-invoice support (XRechnung, ZUGFeRD / Factur-X) – design

Status: approved by the user on 2026-12-12 (approach and outline); this document
writes the approved outline down.

## Intent

Since 1 January 2025 every German business must be able to receive structured
e-invoices (EN 16931), and issuing them becomes mandatory in 2027/2028. An
invoice processor aimed at German employers that only reads PDFs and scans misses
the topic they care about most right now. This is the last feature of the
portfolio project; afterwards the project is released as 1.0.0.

E-invoices carry their data as XML, so nothing has to be guessed: the fields are
read from the XML instead of being found in text with regular expressions.

## Goals

* Read **XRechnung** files (`.xml`) in both EN 16931 syntaxes:
  * **UBL 2.1** – root `Invoice`, namespace
    `urn:oasis:names:specification:ubl:schema:xsd:Invoice-2`
  * **UN/CEFACT CII** – root `CrossIndustryInvoice`, namespace
    `urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100`
* Read **ZUGFeRD 2.x / Factur-X** PDFs: a PDF with an embedded CII XML. When the
  XML is there it is used instead of the PDF text (legally the XML is the invoice).
* Everything after field extraction stays as it is: validation rules, VIES,
  duplicate detection, storage, RPA folders, reports, dashboard.
* Untrusted XML cannot attack the program (XXE, entity expansion, oversized input).

## Non-goals

* Full conformance validation (XSD, Schematron, the official KoSIT validator –
  it needs Java). A readable e-invoice with wrong totals is still caught by the
  existing validation rules, which is what this project is about.
* Creating e-invoices for real use. The project only generates synthetic ones for
  tests and the demo.
* Line items, payment details (IBAN), buyer data, allowances/charges: the project's
  data model (`InvoiceFields`) has none of them today.
* Comparing a ZUGFeRD PDF's visible text with its XML.
* Credit notes (UBL `CreditNote`, CII type code 381) – see "Errors" below.
* PDF/A-3 conformance of the synthetic ZUGFeRD files.

## Anti-goals

* Parsing XML with anything that resolves DTDs or entities.
* A broken or hostile e-invoice that stops the bot or the dashboard run.
* Real company data in tests or the demo (synthetic invoices only, as always).

## Approaches considered

1. **Read both XRechnung XML and ZUGFeRD PDFs (chosen).** Covers what German
   companies actually receive: XRechnung is the public-sector standard, ZUGFeRD the
   common B2B hybrid.
2. **Only ZUGFeRD.** Less work, but leaves out XRechnung, the core of the mandate.
3. **Also run the official validator.** Needs a Java runtime and the KoSIT
   configuration; far too heavy for the value it adds here.

The user approved approach 1.

## Design

### Where it fits

```
file ─┬─ .xml ──────────────────────────────► e-invoice reader ─┐
      ├─ .pdf with embedded invoice XML ────► e-invoice reader ─┼─► InvoiceFields ─► validation, VIES, DB, RPA …
      ├─ .pdf with text layer ──► text ──► regex parser ────────┤
      └─ scan / image ──► OCR ──► text ──► regex parser ────────┘
```

`process_document` decides the route. `extract_text` stays responsible for text;
the new package `autoinvoice/einvoice/` is responsible for XML.

### New package `autoinvoice/einvoice/`

* `reader.py` – `read_e_invoice(xml: bytes) -> EInvoice`
  * `EInvoice` (frozen dataclass): `syntax` (`UBL` | `CII`), `fields: InvoiceFields`.
  * Parses with `defusedxml` (`forbid_dtd=True`; entities and external references
    are forbidden by default). The root element decides the syntax; anything else
    raises `EInvoiceError`.
  * Field mapping (EN 16931 business terms):

    | Field | BT | UBL | CII |
    |---|---|---|---|
    | invoice_number | BT-1 | `cbc:ID` | `rsm:ExchangedDocument/ram:ID` |
    | invoice_date | BT-2 | `cbc:IssueDate` (`YYYY-MM-DD`) | `ram:IssueDateTime/udt:DateTimeString` (format 102, `YYYYMMDD`) |
    | due_date | BT-9 | `cbc:DueDate` | `ram:SpecifiedTradePaymentTerms/ram:DueDateDateTime/udt:DateTimeString` |
    | supplier_name | BT-27 | `cac:AccountingSupplierParty/cac:Party/cac:PartyLegalEntity/cbc:RegistrationName` | `ram:SellerTradeParty/ram:Name` |
    | supplier_vat_id | BT-31 | `cac:PartyTaxScheme/cbc:CompanyID` whose `cac:TaxScheme/cbc:ID` is `VAT` | `ram:SpecifiedTaxRegistration/ram:ID[@schemeID="VA"]` |
    | net_total | BT-109 | `cac:LegalMonetaryTotal/cbc:TaxExclusiveAmount` | `ram:TaxBasisTotalAmount` |
    | vat_amount | BT-110 | `cac:TaxTotal/cbc:TaxAmount` in the document currency | `ram:TaxTotalAmount` in the document currency |
    | gross_total | BT-112 | `cac:LegalMonetaryTotal/cbc:TaxInclusiveAmount` | `ram:GrandTotalAmount` |
    | currency | BT-5 | `cbc:DocumentCurrencyCode` | `ram:InvoiceCurrencyCode` |
    | vat_rate | BT-119 | `cac:TaxSubtotal/cac:TaxCategory/cbc:Percent`, from the `cac:TaxTotal` in the document currency (a second `TaxTotal`, BT-111, has no subtotals) | `ram:ApplicableTradeTax/ram:RateApplicablePercent` (header level) |

    The paths are checked against the official EN 16931 / XRechnung documentation
    while planning; the table is the intent.
  * A value that is missing or cannot be read (bad date, bad number) becomes
    `None`, exactly like an unreadable field in a PDF today: the existing rules
    then report it.
  * `vat_rate` is the percentage as a fraction (`19` → `0.19`), like the parser
    produces today. With **more than one distinct VAT rate** it is `None` (the
    model holds one rate); the invoice then needs review. *(Builder's call.)*
* `zugferd.py` – `find_embedded_invoice(pdf_path) -> bytes | None`
  * Looks through the PDF's embedded files (PyMuPDF) for, case-insensitively,
    `factur-x.xml`, `zugferd-invoice.xml` or `xrechnung.xml`; with several, the
    first in that order wins. *(Builder's call.)*
  * The embedded file counts against the same 25 MB limit as any input file. The
    declared size is set by the sender and the stream is compressed, so the
    **unpacked bytes are capped** while decompressing: more than 25 MB, or a stream
    that cannot be read with a cap, means "XML not usable". *(Builder's call:
    a declared size alone would not meet the anti-goal.)*
* **Profiles.** Factur-X MINIMUM and BASIC WL (BT-24 contains `minimum` or
  `basicwl`) are not invoices under EN 16931 and do not count as e-invoices in
  Germany; MINIMUM has no VAT rate and no due date. They are "XML not usable".
  The same applies to ZUGFeRD 1.0 XML (root `CrossIndustryDocument`). *(Builder's
  call.)*

### Pipeline

* `.xml` → `read_e_invoice`. Extraction method `xrechnung_ubl` or `xrechnung_cii`.
* `.pdf` → `find_embedded_invoice` first.
  * XML found and readable → its fields; method `zugferd`.
  * XML found but **not usable** (broken, oversized, unknown root, ZUGFeRD 1.0,
    MINIMUM / BASIC WL profile) → fall back to the PDF text as today, and add a
    warning `e_invoice_not_used` whose message names the reason (needs review): a
    person should look at a hybrid invoice whose XML could not be used.
  * XML found and it is a **credit note** → FAILED, exactly as for a `.xml`
    credit note: falling back to the text would read the credit note as a payable
    invoice.
  * No XML → unchanged.
* `ProcessedInvoice.text`: the XML text for `.xml` files (so the dashboard and
  search have something to show); for ZUGFeRD the PDF text layer.
* `.xml` joins `SUPPORTED_SUFFIXES`, so the RPA bot, `ingest_folder` and the
  dashboard's folder processing accept it.
* `ExtractionMethod` gains `XRECHNUNG_UBL`, `XRECHNUNG_CII`, `ZUGFERD`. The
  database stores the method as text: no schema change.

### Errors

* Not well-formed XML, a DTD, an unknown root element, or a `.xml` file that is
  not an invoice → `EInvoiceError` (an `ExtractionError`) → status FAILED,
  `failed/` folder, as for a damaged PDF.
* Credit notes → FAILED with the message "credit notes are not supported", for
  `.xml` files and for XML embedded in a PDF. A credit note is a UBL `CreditNote`
  root, or an invoice type code (UBL `cbc:InvoiceTypeCode`, CII `ram:TypeCode`)
  from the UNTDID 1001 credit-note codes 81, 83, 261, 262, 296, 308, 381, 396, 420,
  458, 532. Their amounts mean money coming back, and treating them as payable
  invoices would be wrong. *(Builder's call.)*

### Duplicates

Nothing new: the same invoice arriving as XRechnung and as PDF has the same
supplier and invoice number and is caught by the existing number-key rule. A test
pins this.

### Dashboard and reports

* Method labels: "XRechnung (UBL)", "XRechnung (CII)", "ZUGFeRD / Factur-X".
* `.xml` files have no page image; the preview area says "E-invoice (XML): no page
  image – the data below comes from the XML".
* Reports and exports are unchanged (they already show the method text).

### Synthetic data

`autoinvoice/synthetic/einvoice.py`:

* `render_ubl_xml(invoice) -> bytes`, `render_cii_xml(invoice) -> bytes` – from the
  existing synthetic `Invoice` model, one VAT rate, EUR.
* `render_zugferd_pdf(invoice, path) -> Path` – the existing PDF rendering plus the
  CII XML embedded as `factur-x.xml`.
* The demo set gains three clean e-invoices: one UBL, one CII, one ZUGFeRD PDF.

Tests also use small hand-written XML fixtures written from the field table, so
that the reader is not tested only against our own generator.

### Dependency

`defusedxml>=0.7` (pure Python, widely used, maintained by a CPython core
developer). It is the documented way to parse untrusted XML in Python.

## Testing

* Reader: UBL and CII fixtures with every field; missing and unreadable values;
  several VAT rates; credit notes; DTD / entity expansion / external entity
  rejected; not well-formed; unknown root.
* ZUGFeRD: embedded XML found under each accepted name; no embedded XML; broken,
  oversized (unpacked), ZUGFeRD 1.0 and MINIMUM embedded XML → text fallback plus
  warning; embedded credit note → FAILED.
* Pipeline and RPA: an XRechnung lands in `processed/`; a tampered total in an XML
  lands in `review/` as invalid; XML and PDF of the same invoice → duplicate.
* Dashboard: method label, XML preview note.
* Coverage stays at or above 98 %; ruff clean.

## Finishing the project

* README: Features line, an "E-invoices" section, the "How it works" diagram gains
  the XML route.
* Version `1.0.0` in `pyproject.toml`.
* A release note text that the user publishes as GitHub Release `v1.0.0`.

## Left to the builder

Module-internal structure, exact error messages (except the ones quoted above),
test fixture layout, how the dashboard note is styled.
