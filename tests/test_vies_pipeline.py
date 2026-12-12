"""The optional VIES step in the pipeline: issues, eligibility and pass-through."""

from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from autoinvoice.pipeline import ProcessingStatus, process_document
from autoinvoice.validation import (
    IssueCode,
    Severity,
    ValidationIssue,
    ValidationResult,
    is_valid_german_vat_id,
)
from autoinvoice.validation.vies import ViesResult, ViesStatus, apply_vies, split_vat_id
from tests.pdf_factory import text_invoice_pdf

TODAY = date(2026, 12, 10)
CHECKED = datetime(2026, 12, 10, 8, 0, tzinfo=UTC)


class FakeChecker:
    def __init__(self, status: ViesStatus) -> None:
        self.status = status
        self.calls: list[str] = []

    def check(self, vat_id: str) -> ViesResult:
        self.calls.append(vat_id)
        country, number = split_vat_id(vat_id)
        return ViesResult(country + number, self.status, CHECKED, "test detail")


def _codes(processed) -> dict[IssueCode, Severity]:
    return {issue.code: issue.severity for issue in processed.validation.issues}


def test_registered_german_id_stays_valid(tmp_path: Path) -> None:
    checker = FakeChecker(ViesStatus.REGISTERED)

    processed = process_document(
        text_invoice_pdf(tmp_path / "a.pdf"), today=TODAY, vat_checker=checker
    )

    assert processed.status is ProcessingStatus.VALID
    assert processed.vies.status is ViesStatus.REGISTERED
    assert checker.calls == ["DE136695976"]


def test_not_registered_is_an_error(tmp_path: Path) -> None:
    processed = process_document(
        text_invoice_pdf(tmp_path / "a.pdf"),
        today=TODAY,
        vat_checker=FakeChecker(ViesStatus.NOT_REGISTERED),
    )

    assert processed.status is ProcessingStatus.INVALID
    assert _codes(processed)[IssueCode.VAT_ID_NOT_REGISTERED] is Severity.ERROR


def test_unavailable_is_a_warning(tmp_path: Path) -> None:
    processed = process_document(
        text_invoice_pdf(tmp_path / "a.pdf"),
        today=TODAY,
        vat_checker=FakeChecker(ViesStatus.UNAVAILABLE),
    )

    assert processed.status is ProcessingStatus.NEEDS_REVIEW
    assert _codes(processed)[IssueCode.VAT_ID_NOT_CHECKED] is Severity.WARNING
    assert "test detail" in processed.validation.warnings[0].message


def test_registered_foreign_id_drops_unverified_warning() -> None:
    unverified = ValidationIssue(
        IssueCode.UNVERIFIED_VAT_ID, Severity.WARNING, "supplier_vat_id", "foreign"
    )
    other = ValidationIssue(IssueCode.UNUSUAL_VAT_RATE, Severity.WARNING, "vat_rate", "x")
    registered = ViesResult("ATU12345678", ViesStatus.REGISTERED, CHECKED)

    result = apply_vies(ValidationResult((unverified, other)), registered)

    assert result.issues == (other,)


@pytest.mark.parametrize("status", [ViesStatus.NOT_REGISTERED, ViesStatus.UNAVAILABLE])
def test_unverified_warning_stays_unless_registered(status: ViesStatus) -> None:
    unverified = ValidationIssue(
        IssueCode.UNVERIFIED_VAT_ID, Severity.WARNING, "supplier_vat_id", "foreign"
    )

    result = apply_vies(ValidationResult((unverified,)), ViesResult("ATU1", status, CHECKED))

    assert unverified in result.issues
    assert len(result.issues) == 2


def test_offline_invalid_id_is_never_sent(tmp_path: Path) -> None:
    assert not is_valid_german_vat_id("DE123456789")
    checker = FakeChecker(ViesStatus.REGISTERED)

    processed = process_document(
        text_invoice_pdf(tmp_path / "a.pdf", vat_id="DE123456789"), today=TODAY, vat_checker=checker
    )

    assert checker.calls == []
    assert processed.vies is None
    assert IssueCode.INVALID_VAT_ID in _codes(processed)


def test_without_checker_nothing_changes(tmp_path: Path) -> None:
    processed = process_document(text_invoice_pdf(tmp_path / "a.pdf"), today=TODAY)

    assert processed.vies is None
    assert processed.status is ProcessingStatus.VALID


def test_failed_file_is_never_checked(tmp_path: Path) -> None:
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"garbage")
    checker = FakeChecker(ViesStatus.REGISTERED)

    processed = process_document(broken, today=TODAY, vat_checker=checker)

    assert processed.status is ProcessingStatus.FAILED
    assert checker.calls == []
