"""German VAT ID (Umsatzsteuer-Identifikationsnummer, "USt-IdNr.") checks.

Format: ``DE`` followed by 9 digits, the first digit is never 0. The 9th digit is a
check digit computed with ISO 7064 MOD 11,10 over the first 8 digits, so any single
mistyped or misread digit makes the number invalid.

This is an offline plausibility check. It does not prove that the number is
registered; that would need the EU VIES service.
"""

import re

_GERMAN_VAT_RE = re.compile(r"^DE[1-9]\d{8}$")
_SEPARATORS_RE = re.compile(r"[\s.\-/]")


def normalize_vat_id(raw: str) -> str:
    """Upper-case and remove spaces, dots, dashes and slashes: ``"de 136.695 976"``."""
    return _SEPARATORS_RE.sub("", raw).upper()


def german_vat_check_digit(first_eight_digits: str) -> int:
    """Return the ISO 7064 MOD 11,10 check digit for 8 digits."""
    if len(first_eight_digits) != 8 or not first_eight_digits.isdigit():
        raise ValueError(f"expected 8 digits, got {first_eight_digits!r}")

    product = 10
    for digit in first_eight_digits:
        total = (int(digit) + product) % 10 or 10
        product = (2 * total) % 11
    check = 11 - product
    return 0 if check == 10 else check


def is_valid_german_vat_id(raw: str) -> bool:
    """True if ``raw`` has the German format and a correct check digit."""
    vat_id = normalize_vat_id(raw)
    if not _GERMAN_VAT_RE.match(vat_id):
        return False
    digits = vat_id[2:]
    return german_vat_check_digit(digits[:8]) == int(digits[8])
