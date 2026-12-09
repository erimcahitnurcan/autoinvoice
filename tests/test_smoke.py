"""Smoke tests verifying the project setup."""

import autoinvoice


def test_package_is_importable() -> None:
    assert autoinvoice.__name__ == "autoinvoice"


def test_package_has_version() -> None:
    assert autoinvoice.__version__ == "0.1.0"
