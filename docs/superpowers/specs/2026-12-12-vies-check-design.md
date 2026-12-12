# VIES VAT ID check – design

Date: 2026-12-12 · Status: draft, waiting for approval

## Intent

AutoInvoice checks supplier VAT IDs only offline (format and German check digit). That
cannot tell whether a number is actually registered, and foreign EU IDs are not checked
at all. The EU's VIES service answers exactly that question.

The project is a portfolio piece, so the feature exists to show a **carefully built
integration of an unreliable external service**: timeouts, retries, caching, graceful
degradation, network-free tests and data minimisation, inside the existing RPA flow.

## Goals

- Optional online check of the supplier VAT ID against VIES, used by the RPA bot and the
  dashboard's "Process folder".
- The bot never stops or loses a file because VIES is slow or down.
- The test suite never needs the internet.

## Non-goals

- Re-checking documents that are already stored.
- Qualified confirmation (BZSt "qualifizierte Bestätigungsanfrage", needs our own VAT ID).
- Matching the supplier name or address against VIES.

## Anti-goals (a failure even if it works)

- Real company data entering the project: VIES may return a real firm's name and address
  for a random synthetic number. **Name and address are never stored or shown.**
- The default run or the demo needing the internet.

## Approaches considered

| | Approach | Trade-off |
|---|---|---|
| **A (chosen)** | Optional pipeline step, off by default, with cache and graceful degradation | Most to show (resilience, caching, tests); touches several modules |
| B | Manual "Verify in VIES" button in the dashboard only | Smaller, but the RPA bot does not benefit: a weaker automation story |
| C | Always on | Tests need the network; the synthetic demo fills up with warnings |

Chosen: **A**, because it shows the most in one feature, and the pattern is the one real
RPA projects use for external services.

## Design

**Turned on** with `--vies` in `scripts/run_workflow.py` and a sidebar toggle
"Check VAT IDs online (VIES)" in the dashboard. Off by default.

**When it runs:** after the offline validation, only for a VAT ID that passed the offline
check (valid German ID, or plausible EU format). An ID that already failed offline is not
sent anywhere.

**Client** (`autoinvoice/validation/vies.py`), standard library only (`urllib`, `json`):
- `POST https://ec.europa.eu/taxation_customs/vies/rest-api/check-vat-number` with
  `{"countryCode": "DE", "vatNumber": "136695976"}`; reads the boolean `valid`.
  Base URL is configurable (tests point it at a local fake server). Greece is `EL`.
- 10 s timeout, up to 2 retries with short backoff on network errors, HTTP 5xx and VIES
  error responses (`actionSucceed: false`). Then: "unavailable".
- Only the VAT ID is sent. No requester number, no invoice data.

**Results and issues:**

| VIES answer | Issue | Severity | Effect |
|---|---|---|---|
| valid | (none); for a foreign ID the "not verified offline" warning is dropped | – | unchanged |
| not registered | `vat_id_not_registered` | **error** | invalid, `review/`, not payable |
| unavailable | `vat_id_not_checked` ("VIES could not be reached") | warning | `review/` stays possible, processing continues |

**Cache:** new table `vies_checks(vat_id PRIMARY KEY, valid, checked_at)` in the same
SQLite database (schema version 3, automatic migration). Only definite answers
(valid / not registered) are cached, for 24 hours; "unavailable" is never cached, so the
next file retries.

**Dashboard:** the issues tab shows the new issues as today; "Extracted data" gets a line
"VIES: registered / not registered / not checked (date)".

**Tests:**
- Unit tests for the client against a local fake HTTP server (`http.server` in a thread):
  valid, invalid, 500, timeout, malformed JSON, VIES error body, retry count.
- Pipeline, cache and migration tests with a fake client.
- One optional live test against the EU's `check-vat-test-service`, marked `network`
  and skipped unless run with `-m network`.

**Docs:** README section "Online VAT ID check (VIES)", including the privacy note.

## Left to the builder

Exact backoff timings, message wording, the layout of the dashboard line, and how the
`network` marker is registered.
