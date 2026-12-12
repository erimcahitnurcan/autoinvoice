"""End-to-end tests of the Streamlit app with Streamlit's AppTest (no browser needed)."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from autoinvoice.storage import InvoiceDatabase
from tests.pdf_factory import text_invoice_pdf

APP = Path(__file__).parents[1] / "src" / "autoinvoice" / "dashboard" / "app.py"


def _run(monkeypatch: pytest.MonkeyPatch, db_path: Path) -> AppTest:
    monkeypatch.setenv("AUTOINVOICE_DB", str(db_path))
    app = AppTest.from_file(str(APP), default_timeout=60)
    app.run()
    assert not app.exception, app.exception
    return app


def _markdown(app: AppTest) -> str:
    return "\n".join(element.value for element in app.markdown)


def test_missing_database_shows_empty_state_and_creates_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db_path = tmp_path / "missing.db"

    app = _run(monkeypatch, db_path)

    assert "No invoices in the database yet" in app.info[0].value
    assert not db_path.exists()


def test_dashboard_shows_kpis_table_and_details(
    monkeypatch: pytest.MonkeyPatch, populated_db: InvoiceDatabase
) -> None:
    app = _run(monkeypatch, populated_db.path)

    text = _markdown(app)
    assert "Issues found" in text
    assert "452,00 €" in text  # payable gross
    assert len(app.dataframe) >= 2  # invoice table + issues/extracted data of the selection
    assert [tab.label for tab in app.tabs] == [
        "Detected issues (0)",
        "Extracted data",
        "Document preview",
    ]
    assert app.subheader[-1].value == "RE-2026-00500 · a.pdf"  # first row is selected


def test_status_filter_limits_the_table(
    monkeypatch: pytest.MonkeyPatch, populated_db: InvoiceDatabase
) -> None:
    app = _run(monkeypatch, populated_db.path)

    app.multiselect[0].set_value(["invalid"]).run()

    assert not app.exception
    assert app.subheader[-1].value == "RE-2026-00700 · d.pdf"
    assert app.tabs[0].label == "Detected issues (1)"
    assert any("1 of 6 documents" in caption.value for caption in app.caption)


def test_process_folder_button_ingests_the_inbox(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    text_invoice_pdf(inbox / "a.pdf")
    text_invoice_pdf(inbox / "b.pdf", extra_line="Kopie")
    db_path = tmp_path / "new.db"
    app = _run(monkeypatch, db_path)

    app.sidebar.text_input[1].set_value(str(inbox))
    app.sidebar.button[0].click().run()

    assert not app.exception
    assert "2 files: 1 new, 1 duplicate, 0 skipped" in app.sidebar.success[0].value
    with InvoiceDatabase(db_path) as db:
        assert len(db.list_documents()) == 2


def test_process_folder_reports_a_missing_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    app = _run(monkeypatch, tmp_path / "new.db")

    app.sidebar.text_input[1].set_value(str(tmp_path / "nope"))
    app.sidebar.button[0].click().run()

    assert "Folder not found" in app.sidebar.error[0].value
    assert not (tmp_path / "new.db").exists()
