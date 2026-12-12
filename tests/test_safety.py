"""Tests for spreadsheet formula-injection protection."""

import pytest

from autoinvoice.reporting.safety import neutralize_formula


@pytest.mark.parametrize(
    "dangerous",
    [
        "=1+2.pdf",
        '=HYPERLINK("http://example.invalid","click")',
        "+49 30 123456",
        "-2+3",
        "@SUM(A1:A9)",
        "\t=1+2",
        "\r=1+2",
    ],
)
def test_values_starting_with_formula_characters_are_escaped(dangerous: str) -> None:
    assert neutralize_formula(dangerous) == "'" + dangerous


@pytest.mark.parametrize("safe", ["a.pdf", "Muster Handel GmbH", "RE-2026-00042", "", "1.215,05"])
def test_normal_values_are_unchanged(safe: str) -> None:
    assert neutralize_formula(safe) == safe
