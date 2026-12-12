"""AutoInvoice dashboard.

Run from the project root, with the virtual environment active:

    streamlit run src/autoinvoice/dashboard/app.py

The database path defaults to ``data/output/autoinvoice.db`` and can be changed
with the ``AUTOINVOICE_DB`` environment variable (not in the browser, on purpose).
The dashboard has no login: ``.streamlit/config.toml`` binds it to localhost only.
"""

import html
import os
from decimal import Decimal
from pathlib import Path

import pandas as pd
import streamlit as st

from autoinvoice.dashboard.charts import STATUS_LABELS, horizontal_bars, status_bar
from autoinvoice.dashboard.data import (
    compute_kpis,
    extracted_fields,
    filter_invoices,
    invoices_frame,
    issue_type_counts,
    issues_frame,
    markdown_text,
    render_preview,
    report_downloads,
    resolve_inbox,
)
from autoinvoice.formatting import format_amount_de
from autoinvoice.ingest import IngestAction, ingest_folder
from autoinvoice.pipeline import ProcessingStatus
from autoinvoice.reporting import Report, ReportEntry, build_report
from autoinvoice.storage import InvoiceDatabase
from autoinvoice.synthetic.demo import build_demo_set
from autoinvoice.validation.vies import CachedViesChecker, ViesClient

DB_ENV_VAR = "AUTOINVOICE_DB"
DEFAULT_DB = Path("data/output/autoinvoice.db")
DEFAULT_INBOX = Path("data/input")
DEMO_INBOX = Path("data/input/demo")

_STATUS_TINTS = {
    "valid": "#E6F6E9",
    "needs_review": "#FFF4D6",
    "invalid": "#FBE3E3",
    "failed": "#EDEDED",
}

# Small inline icons for the KPI cards (static markup, no user data).
_ICONS = {
    "issues": '<path d="M12 3 2 21h20L12 3Zm0 6v5m0 3v.01"/>',
    "attention": '<circle cx="12" cy="12" r="9"/><path d="M12 7v6m0 3v.01"/>',
    "duplicates": (
        '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M4 16V6a2 2 0 0 1 2-2h10"/>'
    ),
    "payable": '<path d="M17 6.5A7 7 0 1 0 17 17.5M4 10h9M4 14h9"/>',
}

_CSS = """
<style>
  .block-container { padding-top: 2.2rem; max-width: 1400px; }
  div[data-testid="stVerticalBlockBorderWrapper"]:has(> div > div[data-testid="stVerticalBlock"]) {
    background: #FFFFFF;
  }
  .ai-brand { display:flex; align-items:center; gap:.6rem; font-weight:700; font-size:1.35rem;
              color:#1F3A5F; margin:-.5rem 0 1rem 0; }
  .ai-brand-mark { width:2rem; height:2rem; border-radius:.55rem; background:#1F3A5F; color:#fff;
                   display:flex; align-items:center; justify-content:center; font-size:.95rem; }
  .ai-kpi { display:flex; gap:.9rem; align-items:center; }
  .ai-kpi-icon { width:2.7rem; height:2.7rem; border-radius:.7rem; display:flex;
                 align-items:center; justify-content:center; flex-shrink:0; }
  .ai-kpi-icon svg { width:1.35rem; height:1.35rem; fill:none; stroke-width:2;
                     stroke-linecap:round; stroke-linejoin:round; }
  .ai-kpi-value { font-size:1.6rem; font-weight:700; line-height:1.1; color:#191919; }
  .ai-kpi-label { font-weight:600; color:#191919; font-size:.92rem; }
  .ai-kpi-note { color:#666666; font-size:.8rem; }
  .ai-sev { border-radius:.6rem; padding:.55rem .8rem; }
  .ai-sev-label { font-size:.8rem; font-weight:600; }
  .ai-sev-value { font-size:1.35rem; font-weight:700; color:#191919; }
</style>
"""


def main() -> None:
    st.set_page_config(page_title="AutoInvoice", page_icon=":material/receipt_long:", layout="wide")
    st.markdown(_CSS, unsafe_allow_html=True)

    db_path = _sidebar()
    report = _load_report(db_path)

    _header(report)
    if report is None or not report.entries:
        st.info(
            "No invoices in the database yet. Use **Process folder** or **Create demo inbox** "
            "in the sidebar to get started.",
            icon=":material/inbox:",
        )
        return

    _kpi_row(report)
    frame = invoices_frame(report)
    left, right = st.columns([2.1, 1], gap="medium")
    with left:
        selected_id = _invoice_table(frame)
    with right:
        _validation_summary(report)

    entries = {entry.document.id: entry for entry in report.entries}
    if selected_id is not None:
        _invoice_details(entries[selected_id])


# --- sidebar ---------------------------------------------------------------------------


def _sidebar() -> Path:
    with st.sidebar:
        st.markdown(
            '<div class="ai-brand"><div class="ai-brand-mark">AI</div>AutoInvoice</div>',
            unsafe_allow_html=True,
        )
        st.caption("DATA SOURCE")
        # Set by whoever starts the server, never by the browser: a typed path could
        # create or alter SQLite files anywhere, or point to a network share.
        db_path = Path(os.environ.get(DB_ENV_VAR, str(DEFAULT_DB)))
        st.markdown(f"Database: `{db_path.name}`", help=f"{DB_ENV_VAR} environment variable")

        st.caption("WORKFLOW")
        inbox_text = st.text_input(
            "Inbox folder", value=str(DEFAULT_INBOX), help="A folder inside the data folder."
        )
        vies = st.toggle(
            "Check VAT IDs online (VIES)",
            value=False,
            help="Sends only the supplier VAT ID to the EU VIES service. Off by default; "
            "the synthetic demo IDs are not registered there.",
        )
        if st.button("Process folder", icon=":material/play_arrow:", width="stretch"):
            try:
                inbox = resolve_inbox(inbox_text)
            except ValueError as exc:
                st.sidebar.error(str(exc))
            else:
                _process(inbox, db_path, vies=vies)
        if st.button(
            "Create demo inbox",
            icon=":material/science:",
            width="stretch",
            help=f"Writes synthetic invoices with deliberate faults to {DEMO_INBOX} "
            "and processes them.",
        ):
            build_demo_set(DEMO_INBOX)
            _process(DEMO_INBOX, db_path, vies=vies)

        st.divider()
        st.caption("All invoices in this project are synthetic test documents.")
    return db_path


def _process(folder: Path, db_path: Path, *, vies: bool = False) -> None:
    if not folder.is_dir():
        st.sidebar.error(f"Folder not found: {markdown_text(folder)}")
        return
    with st.spinner(f"Processing {folder} ..."), InvoiceDatabase(db_path) as db:
        vat_checker = CachedViesChecker(ViesClient(), db) if vies else None
        outcomes = ingest_folder(folder, db, vat_checker=vat_checker)
    counts = {action: sum(o.action is action for o in outcomes) for action in IngestAction}
    st.sidebar.success(
        f"{len(outcomes)} files: {counts[IngestAction.STORED]} new, "
        f"{_plural(counts[IngestAction.DUPLICATE], 'duplicate')}, "
        f"{counts[IngestAction.SKIPPED]} skipped"
    )


def _load_report(db_path: Path) -> Report | None:
    if not db_path.is_file():  # viewing must never create an empty database
        return None
    with InvoiceDatabase(db_path) as db:
        return build_report(db)


# --- header and KPIs -------------------------------------------------------------------


def _header(report: Report | None) -> None:
    title, actions = st.columns([3, 1.4], vertical_alignment="bottom")
    with title:
        st.title("Invoice Validation", anchor=False)
        st.caption("Review and resolve issues before export")
    if report is None or not report.entries:
        return
    files = report_downloads(report)
    with actions:
        csv_col, xlsx_col = st.columns(2)
        csv_col.download_button(
            "CSV",
            files["invoices.csv"],
            file_name="invoices.csv",
            mime="text/csv",
            icon=":material/download:",
            width="stretch",
        )
        xlsx_col.download_button(
            "Excel report",
            files["invoice_report.xlsx"],
            file_name="invoice_report.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            icon=":material/table_view:",
            type="primary",
            width="stretch",
        )


def _kpi_row(report: Report) -> None:
    kpis = compute_kpis(report)
    invoices_with_issues = sum(1 for entry in report.entries if entry.issues)
    cards = [
        ("issues", "#FBE3E3", "#C62F30", kpis.issues, "Issues found",
         f"{_plural(kpis.errors, 'error')}, {_plural(kpis.warnings, 'warning')} "
         f"in {_plural(invoices_with_issues, 'invoice')}"),
        ("attention", "#FFF1D1", "#B07800", kpis.needs_attention, "Need attention",
         "invalid, needs review or failed"),
        ("duplicates", "#E4ECFA", "#1F5FBF", kpis.duplicates, "Duplicates",
         "linked to an earlier document"),
        ("payable", "#E3F4E6", "#11782A", f"{format_amount_de(kpis.payable_gross)} €",
         "Payable", f"{_plural(kpis.payable_count, 'invoice')} without errors"),
    ]  # fmt: skip
    with st.container(border=True):
        for column, (icon, tint, ink, value, label, note) in zip(
            st.columns(len(cards)), cards, strict=True
        ):
            column.markdown(
                f'<div class="ai-kpi">'
                f'<div class="ai-kpi-icon" style="background:{tint}">'
                f'<svg viewBox="0 0 24 24" stroke="{ink}">{_ICONS[icon]}</svg></div>'
                f'<div><div class="ai-kpi-value">{html.escape(str(value))}</div>'
                f'<div class="ai-kpi-label">{html.escape(label)}</div>'
                f'<div class="ai-kpi-note">{html.escape(note)}</div></div></div>',
                unsafe_allow_html=True,
            )


# --- invoices table --------------------------------------------------------------------


def _invoice_table(frame: pd.DataFrame) -> int | None:
    with st.container(border=True):
        st.subheader("Invoices", anchor=False)
        search, status, supplier, duplicates = st.columns([1.3, 1.3, 1.3, 0.9])
        text = search.text_input(
            "Search", placeholder="File, number or supplier", label_visibility="collapsed"
        )
        statuses = status.multiselect(
            "Status",
            options=[str(s) for s in ProcessingStatus],
            format_func=lambda s: STATUS_LABELS[ProcessingStatus(s)],
            placeholder="All statuses",
            label_visibility="collapsed",
        )
        suppliers = supplier.multiselect(
            "Supplier",
            options=sorted(frame["supplier"].dropna().unique()),
            placeholder="All suppliers",
            label_visibility="collapsed",
        )
        show_duplicates = duplicates.toggle("Duplicates", value=True)

        shown = filter_invoices(
            frame,
            statuses=statuses,
            suppliers=suppliers,
            include_duplicates=show_duplicates,
            search=text,
        ).reset_index(drop=True)
        if shown.empty:
            st.caption("No invoices match the filters.")
            return None

        text_columns = ["invoice_number", "supplier", "file", "duplicate_reason"]
        table = shown.assign(
            **{column: shown[column].fillna("") for column in text_columns},
            invoice_date=pd.to_datetime(shown["invoice_date"]),  # missing -> NaT, an empty cell
            status=shown["status"].map(_status_label),
            issues=[
                _issue_summary(row.errors, row.warnings, row.status) for row in shown.itertuples()
            ],
        )
        styled = (
            table.style.map(_status_style, subset=["status"])
            .format(na_rep="")
            .format({"gross": _gross_text, "duplicate_of": "#{}"}, na_rep="")
        )
        event = st.dataframe(
            styled,
            hide_index=True,
            width="stretch",
            height=min(38 + 35 * len(table), 420),
            on_select="rerun",
            selection_mode="single-row",
            column_order=(
                "invoice_number",
                "invoice_date",
                "supplier",
                "gross",
                "status",
                "issues",
                "duplicate_of",
                "file",
            ),
            column_config={
                "invoice_number": st.column_config.TextColumn("Invoice"),
                "invoice_date": st.column_config.DateColumn("Date", format="DD.MM.YYYY"),
                "supplier": st.column_config.TextColumn("Supplier"),
                "gross": st.column_config.NumberColumn("Gross (EUR)"),
                "status": st.column_config.TextColumn("Status"),
                "issues": st.column_config.TextColumn("Issues"),
                "duplicate_of": st.column_config.TextColumn("Duplicate of"),
                "file": st.column_config.TextColumn("File"),
            },
            key="invoice_table",
        )
        st.caption(f"{len(shown)} of {len(frame)} documents · select a row for details")

    rows = event.selection.rows
    return int(shown.loc[rows[0] if rows else 0, "id"])


def _status_label(status: str) -> str:
    return STATUS_LABELS[ProcessingStatus(status)]


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def _issue_summary(errors: int, warnings: int, status: str) -> str:
    if status == ProcessingStatus.FAILED:
        return "not readable"
    parts = [_plural(n, word) for n, word in ((errors, "error"), (warnings, "warning")) if n]
    return ", ".join(parts)


def _gross_text(value: float) -> str:
    return format_amount_de(Decimal(str(value)))


def _status_style(label: str) -> str:
    status = next(str(s) for s, text in STATUS_LABELS.items() if text == label)
    return f"background-color: {_STATUS_TINTS[status]}; color: #191919"


# --- right column ----------------------------------------------------------------------


def _validation_summary(report: Report) -> None:
    kpis = compute_kpis(report)
    with st.container(border=True):
        st.subheader("Validation summary", anchor=False)
        st.plotly_chart(
            status_bar(report.summary.status_counts),
            width="stretch",
            config={"displayModeBar": False},
        )

        st.markdown("**Issues by severity**")
        errors, warnings = st.columns(2)
        for column, label, value, tint, ink in (
            (errors, "Errors", kpis.errors, "#FBE3E3", "#C62F30"),
            (warnings, "Warnings", kpis.warnings, "#FFF1D1", "#8A5F00"),
        ):
            column.markdown(
                f'<div class="ai-sev" style="background:{tint}">'
                f'<div class="ai-sev-label" style="color:{ink}">{label}</div>'
                f'<div class="ai-sev-value">{value}</div></div>',
                unsafe_allow_html=True,
            )

        st.markdown("**Top issue types**")
        issue_types = issue_type_counts(report)
        if issue_types:
            st.plotly_chart(
                horizontal_bars(issue_types),
                width="stretch",
                config={"displayModeBar": False},
            )
        else:
            st.caption("No issues found.")

        suppliers = report.summary.suppliers
        if suppliers:
            st.markdown("**Payable by supplier**")
            st.plotly_chart(
                horizontal_bars(
                    [(s.name, float(s.gross_total)) for s in suppliers],
                    limit=5,
                    value_suffix=" €",
                    decimals=2,
                ),
                width="stretch",
                config={"displayModeBar": False},
            )


# --- details ---------------------------------------------------------------------------


def _invoice_details(entry: ReportEntry) -> None:
    doc = entry.document
    with st.container(border=True):
        number = doc.fields.invoice_number or "Unreadable document"
        st.subheader(f"{markdown_text(number)} · {markdown_text(doc.file_name)}", anchor=False)
        if doc.is_duplicate:
            st.warning(
                f"Duplicate of document #{doc.duplicate_of} ({doc.duplicate_reason}). "
                "It is not counted as payable.",
                icon=":material/content_copy:",
            )
        if doc.error:
            st.error(markdown_text(doc.error), icon=":material/error:")

        issues_tab, data_tab, preview_tab = st.tabs(
            [f"Detected issues ({len(entry.issues)})", "Extracted data", "Document preview"]
        )
        with issues_tab:
            if doc.status is ProcessingStatus.FAILED:
                st.info(
                    "The document could not be read, so it was not validated.",
                    icon=":material/block:",
                )
            elif entry.issues:
                st.dataframe(
                    issues_frame(entry),
                    hide_index=True,
                    width="stretch",
                    column_config={"message": st.column_config.TextColumn(width="large")},
                )
            else:
                st.success("No validation issues.", icon=":material/check_circle:")
        with data_tab:
            st.dataframe(
                pd.DataFrame(extracted_fields(entry), columns=["Field", "Value"]),
                hide_index=True,
                width="stretch",
            )
        with preview_tab:
            preview = render_preview(doc.file_path)
            if Path(doc.file_path).suffix.lower() == ".xml":
                st.caption(
                    "E-invoice (XML): no page image – see Extracted data for the values "
                    "read from the XML."
                )
            elif preview is None:
                st.caption(f"No preview available for {markdown_text(doc.file_path)}.")
            else:
                st.image(preview, width=640)


main()
