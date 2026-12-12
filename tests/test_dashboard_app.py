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
    assert app.subheader[-1].value == r"RE\-2026\-00500 · a\.pdf"  # escaped Markdown


def test_status_filter_limits_the_table(
    monkeypatch: pytest.MonkeyPatch, populated_db: InvoiceDatabase
) -> None:
    app = _run(monkeypatch, populated_db.path)

    app.multiselect[0].set_value(["invalid"]).run()

    assert not app.exception
    assert app.subheader[-1].value == r"RE\-2026\-00700 · d\.pdf"
    assert app.tabs[0].label == "Detected issues (1)"
    assert any("1 of 6 documents" in caption.value for caption in app.caption)


def test_process_folder_button_ingests_the_inbox(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)  # the inbox must be inside <project>/data
    inbox = tmp_path / "data" / "inbox"
    inbox.mkdir(parents=True)
    text_invoice_pdf(inbox / "a.pdf")
    text_invoice_pdf(inbox / "b.pdf", extra_line="Kopie")
    db_path = tmp_path / "new.db"
    app = _run(monkeypatch, db_path)

    app.sidebar.text_input[0].set_value("data/inbox")
    app.sidebar.button[0].click().run()

    assert not app.exception
    assert "2 files: 1 new, 1 duplicate, 0 skipped" in app.sidebar.success[0].value
    with InvoiceDatabase(db_path) as db:
        assert len(db.list_documents()) == 2


def test_process_folder_reports_a_missing_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    app = _run(monkeypatch, tmp_path / "new.db")

    app.sidebar.text_input[0].set_value("data/nope")
    app.sidebar.button[0].click().run()

    assert "Folder not found" in app.sidebar.error[0].value
    assert not (tmp_path / "new.db").exists()


def test_streamlit_listens_on_localhost_only() -> None:
    # Security: the dashboard has no login, so it must not be reachable from the network,
    # and a fixed Host allow-list blocks DNS rebinding from websites in the browser.
    import tomllib

    config = tomllib.loads((APP.parents[3] / ".streamlit" / "config.toml").read_text("utf-8"))

    assert config["server"]["address"] == "localhost"
    assert set(config["server"]["allowedHosts"]) == {"localhost", "127.0.0.1"}


def test_database_path_is_not_editable_in_the_browser(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    app = _run(monkeypatch, tmp_path / "missing.db")

    assert [field.label for field in app.text_input] == ["Inbox folder"]


def test_processing_a_folder_outside_data_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db_path = tmp_path / "x.db"
    app = _run(monkeypatch, db_path)

    app.text_input[0].set_value(r"\\attacker\share").run()
    app.button[0].click().run()

    assert "inside the data folder" in app.sidebar.error[0].value
    assert not db_path.exists()


def test_vies_toggle_is_off_by_default(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    app = _run(monkeypatch, tmp_path / "missing.db")

    [toggle] = [t for t in app.toggle if t.label == "Check VAT IDs online (VIES)"]
    assert toggle.value is False


def test_xml_document_shows_e_invoice_note(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from autoinvoice.ingest import ingest_file
    from autoinvoice.synthetic.einvoice import render_ubl_xml
    from autoinvoice.synthetic.generator import generate_invoices

    [invoice] = generate_invoices(1, seed=3)
    xml = tmp_path / "a.xml"
    xml.write_bytes(render_ubl_xml(invoice))
    with InvoiceDatabase(tmp_path / "x.db") as db:
        ingest_file(xml, db)

    app = _run(monkeypatch, tmp_path / "x.db")

    captions = [caption.value for caption in app.caption]
    assert any("E-invoice (XML): no page image" in c for c in captions)
