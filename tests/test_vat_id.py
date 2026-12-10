"""Tests for German VAT ID (USt-IdNr.) checks."""

import random

import pytest

from autoinvoice.validation.vat_id import (
    german_vat_check_digit,
    is_valid_german_vat_id,
    normalize_vat_id,
)

# Reference values from the python-stdnum documentation for German VAT numbers.
KNOWN_VALID = "DE136695976"
KNOWN_INVALID_CHECKSUM = "DE136695978"


def test_known_valid_id() -> None:
    assert is_valid_german_vat_id(KNOWN_VALID)


def test_known_invalid_checksum() -> None:
    assert not is_valid_german_vat_id(KNOWN_INVALID_CHECKSUM)


@pytest.mark.parametrize(
    "raw", ["DE 136 695 976", "de136695976", "DE-136.695.976", " DE136695976 "]
)
def test_normalize_vat_id(raw: str) -> None:
    assert normalize_vat_id(raw) == KNOWN_VALID


@pytest.mark.parametrize(
    "vat_id",
    [
        "DE13669597",  # 8 digits
        "DE1366959760",  # 10 digits
        "AT136695976",  # not German
        "DE036695976",  # German VAT IDs never start with 0
        "DEABCDEFGHI",
        "",
    ],
)
def test_invalid_format(vat_id: str) -> None:
    assert not is_valid_german_vat_id(vat_id)


def test_check_digit_detects_every_single_digit_typo() -> None:
    # The point of MOD 11,10: changing any one digit invalidates the number.
    digits = KNOWN_VALID[2:]
    for position in range(9):
        for replacement in "0123456789":
            if replacement == digits[position] or (position == 0 and replacement == "0"):
                continue
            typo = "DE" + digits[:position] + replacement + digits[position + 1 :]
            assert not is_valid_german_vat_id(typo), typo


def test_generated_check_digit_makes_valid_ids() -> None:
    rng = random.Random(1)
    for _ in range(100):
        body = str(rng.randint(1, 9)) + "".join(str(rng.randint(0, 9)) for _ in range(7))
        assert is_valid_german_vat_id(f"DE{body}{german_vat_check_digit(body)}")
