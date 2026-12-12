# VIES VAT ID Check Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An optional, off-by-default online check of supplier VAT IDs against the EU VIES service, used by the RPA bot and the dashboard, that never stops processing when VIES fails.

**Architecture:** A standard-library HTTP client (`validation/vies.py`) answers REGISTERED / NOT_REGISTERED / UNAVAILABLE. A caching checker wraps it, with the SQLite database as cache. `process_document` takes an optional checker and turns its answer into validation issues. `ingest`, the RPA workflow, the CLI and the dashboard only pass the checker through.

**Tech Stack:** Python 3.12+, `urllib.request`, `json`, `http.server` (tests only), SQLite, Streamlit, pytest.

**Spec:** `docs/superpowers/specs/2026-12-12-vies-check-design.md`

## Global Constraints

- No new runtime dependency: only `urllib`, `json` and `http.server` from the standard library.
- Off by default. Without `--vies` or the dashboard toggle, no network call is made.
- Only the VAT ID is sent, as `{"countryCode": "DE", "vatNumber": "136695976"}`. The VIES `name` and `address` fields are never read into a model, stored or shown.
- Endpoint: `POST https://ec.europa.eu/taxation_customs/vies/rest-api/check-vat-number`. The base URL must be configurable. Greece is `EL`.
- 10 s timeout, at most 2 retries; "unavailable" is never cached; definite answers are cached for 24 h.
- `vat_id_not_registered` is an **error**; `vat_id_not_checked` is a **warning**.
- The test suite must pass without internet. The live test is marked `network` and skipped by default.
- Code and messages in English. ruff clean (line length 100). Do not commit until the user asks.

## Review Focus

1. **VIES answers 200 but `valid` is missing or not a boolean** (or the body is not JSON): the result must be UNAVAILABLE, never REGISTERED. Test in Task 1.
2. **A hostile or broken endpoint streams a huge body:** read at most 64 KiB, then UNAVAILABLE. Test in Task 1.
3. **VIES is down while a folder of many files is processed:** 3 attempts × 10 s per file would stall the bot for minutes. After an UNAVAILABLE answer, the checker returns UNAVAILABLE without calling VIES for 60 s (cool-down). This is the builder's call, beyond the spec. Test in Task 3.
4. **The same ID written differently** (`de 136 695 976`, `EL…` vs `GR…`): normalise before sending and before using it as the cache key. Tests in Tasks 1 and 3.
5. **Cache age exactly at 24 h:** older than or equal to 24 h counts as stale. Test in Task 3.

---

### Task 1: VIES HTTP client

**Files:**
- Create: `src/autoinvoice/validation/vies.py`
- Create: `tests/test_vies_client.py` (includes a reusable `FakeVies` local server fixture)
- Modify: `pyproject.toml` (register the `network` marker; add `-m "not network"` to `addopts`)

**Interfaces:**
- Produces:
  - `class ViesStatus(StrEnum)`: `REGISTERED = "registered"`, `NOT_REGISTERED = "not_registered"`, `UNAVAILABLE = "unavailable"`.
  - `@dataclass(frozen=True, slots=True) class ViesResult`: `vat_id: str`, `status: ViesStatus`, `checked_at: datetime` (UTC), `detail: str = ""`.
  - `DEFAULT_BASE_URL = "https://ec.europa.eu/taxation_customs/vies/rest-api"`.
  - `class ViesClient(base_url=DEFAULT_BASE_URL, *, timeout=10.0, retries=2, backoff=(1.0, 3.0), sleep=time.sleep, path="/check-vat-number")` with method `check(vat_id: str) -> ViesResult`.
  - `split_vat_id(vat_id: str) -> tuple[str, str]`: normalises with `normalize_vat_id`, maps `GR` to `EL`, and returns `(country, number)`.

- [ ] **Step 1: Write failing tests** against a `FakeVies` fixture. This is a `ThreadingHTTPServer` on `127.0.0.1:0` that serves a queue of scripted responses (status, body, delay) and records each request body.
  - `test_registered`: body `{"valid": true, "name": "Real Firm GmbH", "address": "x"}` gives `REGISTERED`. The request JSON equals `{"countryCode": "DE", "vatNumber": "136695976"}`.
  - `test_not_registered`: `{"valid": false}` gives `NOT_REGISTERED`.
  - `test_input_is_normalised`: `"de 136 695 976"` sends `DE`/`136695976`; `"GR123456789"` sends `EL`.
  - `test_server_error_is_retried_then_unavailable`: three 500 responses give `UNAVAILABLE`, with exactly 3 requests and `sleep` called with 1.0 then 3.0.
  - `test_retry_succeeds`: a 500 followed by `{"valid": true}` gives `REGISTERED`.
  - `test_vies_error_body`: `{"actionSucceed": false, "errorWrappers": [{"error": "MS_UNAVAILABLE"}]}` gives `UNAVAILABLE`, and `detail` contains `MS_UNAVAILABLE`.
  - `test_bad_payloads` (parametrised): `{}`, `{"valid": "true"}`, `not json` and `[]` all give `UNAVAILABLE`.
  - `test_timeout`: with `timeout=0.2` and a 1 s delay, the result is `UNAVAILABLE`.
  - `test_huge_body`: a 1 MiB body gives `UNAVAILABLE`.
  - `test_http_400_is_not_retried`: a 400 gives `UNAVAILABLE` after exactly 1 request.
  - `test_result_has_no_name_or_address`: `ViesResult` has no `name`/`address` attribute.
  - `test_live_test_service` (`@pytest.mark.network`): `ViesClient(path="/check-vat-test-service").check("DE100")` is `REGISTERED` and `"DE200"` is `NOT_REGISTERED`. These are the EU's documented test values; adjust if the service documents others.
- [ ] **Step 2:** Run `pytest tests/test_vies_client.py -v`. Expected: collection error, because `autoinvoice.validation.vies` does not exist yet.
- [ ] **Step 3: Implement** with `urllib.request.Request(method="POST")`.
  - Headers: `Content-Type`/`Accept: application/json`, and a generic `User-Agent: AutoInvoice/0.1`.
  - `response.read(64 * 1024 + 1)`; more than 64 KiB means UNAVAILABLE.
  - Retry on `URLError`, `TimeoutError`, HTTP 5xx and `actionSucceed is false`. Do not retry on other 4xx.
  - Only `isinstance(data.get("valid"), bool)` counts as an answer.
  - Never raise to the caller.
- [ ] **Step 4:** Run `pytest tests/test_vies_client.py -v`. Expected: all pass, and the `network` test is deselected.

### Task 2: Storage – schema v3

**Files:**
- Modify: `src/autoinvoice/storage/database.py`
- Modify: `src/autoinvoice/pipeline.py` (only adds the field `ProcessedInvoice.vies: ViesResult | None = None`)
- Test: `tests/test_database.py`

**Interfaces:**
- Consumes: `ViesStatus` and `ViesResult` (Task 1).
- Produces:
  - `SCHEMA_VERSION = 3`.
  - Table `vies_checks(vat_id TEXT PRIMARY KEY, registered INTEGER NOT NULL, checked_at TEXT NOT NULL)`.
  - New `documents` columns `vies_status TEXT`, `vies_checked_at TEXT`, added in the migration with `ALTER TABLE` when `version < 3`.
  - `StoredDocument.vies_status: ViesStatus | None`, `StoredDocument.vies_checked_at: datetime | None`.
  - `InvoiceDatabase.get_vies_check(vat_id: str) -> tuple[bool, datetime] | None`.
  - `InvoiceDatabase.save_vies_check(vat_id: str, registered: bool, checked_at: datetime) -> None` (upsert).
  - `save()` stores `processed.vies` in the two new columns.

- [ ] **Step 1: Write failing tests:**
  - `test_vies_check_round_trip_and_upsert`
  - `test_document_keeps_vies_result`, which saves a `ProcessedInvoice` with `vies=ViesResult(...)` and reads it back.
  - `test_migration_v2_to_v3`, which builds a v2 database by hand: it inserts a row and sets `user_version = 2`. After reopening, the row has `vies_status is None` and the version is 3.
  - `test_creates_schema_with_version`, already present: it uses `SCHEMA_VERSION`, so it keeps working.
- [ ] **Step 2:** Run `pytest tests/test_database.py -v`. Expected: the new tests fail.
- [ ] **Step 3: Implement.**
  - The `CREATE TABLE` statements in `_SCHEMA` get the new columns for fresh databases.
  - For an existing database, `_migrate` runs `ALTER TABLE documents ADD COLUMN …` only when the column is missing. Check with `PRAGMA table_info`, so that re-running is safe.
- [ ] **Step 4:** Run `pytest tests/test_database.py tests/test_ingest.py -v`. Expected: all pass.

### Task 3: Caching checker with cool-down

**Files:**
- Modify: `src/autoinvoice/validation/vies.py`
- Test: `tests/test_vies_checker.py`

**Interfaces:**
- Consumes: `ViesClient`, `ViesResult` (Task 1); the cache methods `get_vies_check` and `save_vies_check` (Task 2), through a `Protocol`. `vies.py` must not import `storage`, which would be a cycle.
- Produces:
  - `class VatIdChecker(Protocol)`: `check(vat_id: str) -> ViesResult`.
  - `class ViesCache(Protocol)`: the two cache methods above.
  - `class CachedViesChecker(client: VatIdChecker, cache: ViesCache, *, max_age=timedelta(hours=24), cooldown=timedelta(seconds=60), now=lambda: datetime.now(UTC))`, which implements `VatIdChecker`.

- [ ] **Step 1: Write failing tests** with a counting fake client, an in-memory cache and a fake clock:
  - `test_definite_answers_are_cached`: 2 checks lead to 1 client call.
  - `test_cache_key_is_normalised`: `de136695976` and `DE 136695976` lead to 1 call.
  - `test_unavailable_is_not_cached`.
  - `test_stale_at_exactly_24h`: after 24 h, a new call is made.
  - `test_cooldown_skips_calls_for_60s_after_unavailable`: the second check within 60 s makes no call and returns UNAVAILABLE; after 61 s a call is made again.
  - `test_works_with_the_real_database`, using `InvoiceDatabase` as the cache.
- [ ] **Step 2:** Run `pytest tests/test_vies_checker.py -v`. Expected: fail.
- [ ] **Step 3: Implement.** A cache hit returns `ViesResult` with the cached `checked_at`. Only REGISTERED/NOT_REGISTERED are saved.
- [ ] **Step 4:** Run `pytest tests/test_vies_checker.py -v`. Expected: pass.

### Task 4: Pipeline issues and pass-through to ingest and RPA

**Files:**
- Modify: `src/autoinvoice/validation/rules.py` (new `IssueCode`s)
- Modify: `src/autoinvoice/validation/vies.py` (`apply_vies`)
- Modify: `src/autoinvoice/pipeline.py`
- Modify: `src/autoinvoice/ingest.py`
- Modify: `src/autoinvoice/rpa/workflow.py`, `src/autoinvoice/rpa/watcher.py`
- Test: `tests/test_vies_pipeline.py`, `tests/test_rpa_workflow.py`

**Interfaces:**
- Consumes: `VatIdChecker`, `ViesResult` (Tasks 1 and 3); `ProcessedInvoice.vies` (Task 2).
- Produces:
  - `IssueCode.VAT_ID_NOT_REGISTERED = "vat_id_not_registered"` (error), `IssueCode.VAT_ID_NOT_CHECKED = "vat_id_not_checked"` (warning).
  - `apply_vies(validation: ValidationResult, result: ViesResult) -> ValidationResult`.
  - A keyword-only `vat_checker: VatIdChecker | None = None` parameter on `process_document`, `process_folder`, `ingest_file`, `ingest_folder`, `run_once` and `watch`.

- [ ] **Step 1: Write failing tests** with a fake checker returning a fixed status. Use `tests/pdf_factory.text_invoice_pdf`.
  - `test_registered_german_id_stays_valid`: status VALID, `processed.vies.status` is REGISTERED.
  - `test_not_registered_is_an_error`: INVALID, with code `vat_id_not_registered` and severity ERROR.
  - `test_unavailable_is_a_warning`: NEEDS_REVIEW, with code `vat_id_not_checked`.
  - `test_registered_foreign_id_drops_unverified_warning`: `vat_id="ATU12345678"`, REGISTERED, no `unverified_vat_id`.
  - `test_offline_invalid_id_is_never_sent`: `vat_id="DE123456789"` (wrong check digit) leads to 0 checker calls.
  - `test_without_checker_nothing_changes`: `vies is None`.
  - `test_failed_file_is_never_checked`.
  - In `test_rpa_workflow.py`: `test_not_registered_supplier_goes_to_review_and_is_not_payable`, using `run_once(..., vat_checker=fake)`. It asserts `Destination.REVIEW` and `payable_count == 0`.
- [ ] **Step 2:** Run `pytest tests/test_vies_pipeline.py tests/test_rpa_workflow.py -v`. Expected: the new tests fail.
- [ ] **Step 3: Implement.**
  - `process_document` calls the checker only when there is no extraction error, the VAT ID is present, and no `invalid_vat_id` issue was raised.
  - It sends the normalised ID and stores the result in `ProcessedInvoice.vies`.
  - Every other function only passes `vat_checker` through.
- [ ] **Step 4:** Run `pytest -q`. Expected: the whole suite passes.

### Task 5: CLI flag, dashboard toggle, README

**Files:**
- Modify: `scripts/run_workflow.py`
- Modify: `src/autoinvoice/dashboard/app.py`, `src/autoinvoice/dashboard/data.py`
- Modify: `README.md`
- Test: `tests/test_dashboard_app.py`, `tests/test_dashboard_data.py`, `tests/test_run_workflow_script.py` (create if missing)

**Interfaces:**
- Consumes: `ViesClient`, `CachedViesChecker` (Tasks 1 and 3); the new `vat_checker` parameters (Task 4); `StoredDocument.vies_status`/`vies_checked_at` (Task 2).
- Produces:
  - `--vies` flag. When set: `CachedViesChecker(ViesClient(), db)` is passed to `watch`/`run_once`, and the start log line says `VIES check: on`.
  - Sidebar `st.toggle("Check VAT IDs online (VIES)", value=False)`, used by both "Process folder" and "Create demo inbox".
  - An `extracted_fields` row `("VIES check", …)` with one of these values: `"registered (12.12.2026)"`, `"not registered (12.12.2026)"`, `"not reachable (12.12.2026)"` or `"not checked"`.

- [ ] **Step 1: Write failing tests:**
  - `test_vies_toggle_is_off_by_default`: AppTest finds the toggle and its value is False.
  - `test_extracted_fields_show_vies_status` (parametrised over the 4 values).
  - `test_run_workflow_parses_vies_flag`: refactor `scripts/run_workflow.py` to expose `parse_args(argv)` and test that `--vies` sets `args.vies` and that the default is False.
- [ ] **Step 2:** Run the three test files. Expected: the new tests fail.
- [ ] **Step 3: Implement.** Add a README section "Online VAT ID check (VIES)" with:
  - how to turn it on (`python scripts/run_workflow.py --vies`, and the dashboard toggle);
  - the results table from the spec;
  - the privacy note ("only the VAT ID is sent; name and address are never stored");
  - `pytest -m network` for the live test.
- [ ] **Step 4: Verify.**
  - `ruff check .` and `ruff format --check .` are clean.
  - `pytest -q --cov`: all pass, network deselected, coverage ≥ 98 %.
  - `pytest -m network -q`: passes, or is reported honestly if the EU test service is down.
