"""Online VAT ID check against the EU VIES service (optional, off by default).

VIES is an external service that is often slow or partly down, so this module is
built to degrade gracefully:

* Every call has a timeout and a small number of retries; the caller always gets a
  ``ViesResult`` and never an exception.
* "Unavailable" is an answer of its own: processing continues with a warning.
* Only the VAT ID is sent. VIES may answer with a company's name and address;
  they are never read into the result (data minimisation: a random synthetic number
  could belong to a real firm).

Uses only the standard library (``urllib``), no extra dependency.
"""

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Protocol

from autoinvoice.validation.rules import (
    IssueCode,
    Severity,
    ValidationIssue,
    ValidationResult,
)
from autoinvoice.validation.vat_id import normalize_vat_id

DEFAULT_BASE_URL = "https://ec.europa.eu/taxation_customs/vies/rest-api"
_MAX_BODY_BYTES = 64 * 1024  # a VIES answer is a few hundred bytes


class ViesStatus(StrEnum):
    REGISTERED = "registered"
    NOT_REGISTERED = "not_registered"
    UNAVAILABLE = "unavailable"  # VIES could not give an answer this time


@dataclass(frozen=True, slots=True)
class ViesResult:
    vat_id: str
    status: ViesStatus
    checked_at: datetime  # UTC
    detail: str = ""  # why it is unavailable, for logs and the dashboard


class _Retryable(Exception):
    """A failure worth another attempt (network, timeout, server or VIES error)."""


class _Final(Exception):
    """A failure that another attempt will not fix (bad request, bad payload)."""


def split_vat_id(vat_id: str) -> tuple[str, str]:
    """``"de 136 695 976"`` -> ``("DE", "136695976")``; Greece is ``EL`` in VIES."""
    normalized = normalize_vat_id(vat_id)
    country, number = normalized[:2], normalized[2:]
    return ("EL" if country == "GR" else country), number


class ViesClient:
    """Asks VIES whether a VAT ID is registered."""

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        *,
        timeout: float = 10.0,
        retries: int = 2,
        backoff: Sequence[float] = (1.0, 3.0),
        sleep: Callable[[float], None] = time.sleep,
        path: str = "/check-vat-number",
    ) -> None:
        self.url = base_url.rstrip("/") + path
        self.timeout = timeout
        self.retries = retries
        self.backoff = tuple(backoff)
        self.sleep = sleep

    def check(self, vat_id: str) -> ViesResult:
        """Never raises: any failure becomes ``ViesStatus.UNAVAILABLE`` with a detail."""
        country, number = split_vat_id(vat_id)
        normalized = country + number
        detail = ""
        for attempt in range(self.retries + 1):
            if attempt:
                self.sleep(self.backoff[min(attempt - 1, len(self.backoff) - 1)])
            try:
                valid = self._ask(country, number)
            except _Retryable as exc:
                detail = str(exc)
                continue
            except _Final as exc:
                detail = str(exc)
                break
            except Exception as exc:  # protocol errors, odd payloads: never reach the caller
                detail = f"VIES answer could not be read: {type(exc).__name__}: {exc}"
                break
            status = ViesStatus.REGISTERED if valid else ViesStatus.NOT_REGISTERED
            return ViesResult(normalized, status, datetime.now(UTC))
        return ViesResult(normalized, ViesStatus.UNAVAILABLE, datetime.now(UTC), detail)

    def _ask(self, country: str, number: str) -> bool:
        request = urllib.request.Request(
            self.url,
            data=json.dumps({"countryCode": country, "vatNumber": number}).encode(),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "AutoInvoice/0.1",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read(_MAX_BODY_BYTES + 1)
        except urllib.error.HTTPError as exc:
            exc.close()  # releases the connection held by the error response
            if exc.code >= 500:
                raise _Retryable(f"VIES HTTP {exc.code}") from exc
            raise _Final(f"VIES HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise _Retryable(f"VIES not reachable: {exc}") from exc

        if len(body) > _MAX_BODY_BYTES:
            raise _Final("VIES answer too large")
        try:
            data = json.loads(body)
        except ValueError as exc:
            raise _Final("VIES answer is not JSON") from exc
        if not isinstance(data, dict):
            raise _Final("VIES answer has an unexpected shape")
        if data.get("actionSucceed") is False:
            wrappers = data.get("errorWrappers")
            wrappers = wrappers if isinstance(wrappers, list) else []
            codes = [w.get("error") for w in wrappers if isinstance(w, dict)]
            raise _Retryable(f"VIES error: {', '.join(map(str, codes)) or 'unknown'}")
        # The classic VIES interface reports outages as valid=false plus a userError code;
        # only VALID/INVALID are real answers, anything else means "no answer".
        user_error = data.get("userError")
        if user_error is not None and user_error not in ("VALID", "INVALID"):
            raise _Retryable(f"VIES error: {user_error}")
        valid = data.get("valid")
        if not isinstance(valid, bool):
            raise _Final("VIES answer has no 'valid' flag")
        return valid


class VatIdChecker(Protocol):
    """Anything that answers like ``ViesClient.check`` (the pipeline depends on this)."""

    def check(self, vat_id: str) -> ViesResult: ...


class ViesCache(Protocol):
    """Storage for definite VIES answers; ``InvoiceDatabase`` implements it."""

    def get_vies_check(self, vat_id: str) -> tuple[bool, datetime] | None: ...

    def save_vies_check(self, vat_id: str, registered: bool, checked_at: datetime) -> None: ...


class CachedViesChecker:
    """Asks VIES at most once per VAT ID and day, and backs off while VIES is down.

    * Definite answers (registered / not registered) are cached for ``max_age``.
    * "Unavailable" is never cached, but for ``cooldown`` after it every uncached ID
      gets "unavailable" at once: when VIES is down, a folder of 50 invoices must not
      wait 50 x (3 attempts x 10 s).
    """

    def __init__(
        self,
        client: VatIdChecker,
        cache: ViesCache,
        *,
        max_age: timedelta = timedelta(hours=24),
        cooldown: timedelta = timedelta(seconds=60),
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.client = client
        self.cache = cache
        self.max_age = max_age
        self.cooldown = cooldown
        self.now = now
        self._down_since: datetime | None = None

    def check(self, vat_id: str) -> ViesResult:
        country, number = split_vat_id(vat_id)
        key = country + number
        now = self.now()

        cached = self.cache.get_vies_check(key)
        if cached is not None and now - cached[1] < self.max_age:
            registered, checked_at = cached
            status = ViesStatus.REGISTERED if registered else ViesStatus.NOT_REGISTERED
            return ViesResult(key, status, checked_at)

        if self._down_since is not None and now - self._down_since < self.cooldown:
            return ViesResult(
                key, ViesStatus.UNAVAILABLE, now, "VIES was unavailable moments ago (cool-down)"
            )

        result = self.client.check(key)
        if result.status is ViesStatus.UNAVAILABLE:
            self._down_since = self.now()  # after the call: retries may take ~30 s
        else:
            self._down_since = None
            registered = result.status is ViesStatus.REGISTERED
            self.cache.save_vies_check(key, registered, result.checked_at)
        return result


def apply_vies(validation: ValidationResult, result: ViesResult) -> ValidationResult:
    """Add the issue for a VIES answer; a registered ID also clears "not verified offline"."""
    issues = list(validation.issues)
    if result.status is ViesStatus.REGISTERED:
        issues = [i for i in issues if i.code is not IssueCode.UNVERIFIED_VAT_ID]
    elif result.status is ViesStatus.NOT_REGISTERED:
        issues.append(
            ValidationIssue(
                IssueCode.VAT_ID_NOT_REGISTERED,
                Severity.ERROR,
                "supplier_vat_id",
                f"{result.vat_id} is not registered in the EU VIES database",
            )
        )
    else:
        issues.append(
            ValidationIssue(
                IssueCode.VAT_ID_NOT_CHECKED,
                Severity.WARNING,
                "supplier_vat_id",
                f"{result.vat_id} could not be checked in VIES ({result.detail or 'no answer'})",
            )
        )
    return ValidationResult(tuple(issues))
