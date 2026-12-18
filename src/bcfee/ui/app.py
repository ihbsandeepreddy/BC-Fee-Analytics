"""Lekhāparīkṣā · BC Fee Analytics: the whole BC fee audit workflow in the browser.

Start with ``python -m bcfee ui`` (or ``start-bcfee.bat`` on Windows). Pages:

* **Start** - choose or create an engagement, set its period and threshold, try a
  synthetic book, see where files go.
* **Load data** - upload the 11 reports, the fee ledger and control totals (or pick a
  folder) with the period-end date and PII key.
* **Column mapping** - confirm or correct how client headers map to the standard names.
* **Data readiness** - what was received, rejected rows, missing columns.
* **Run tests** - run the A4A analytics and A4B fraud programs with a progress bar.
* **Engagement home** - headline figures, BC fee booked vs recomputed, open items.
* **Exception explorer** - filter by test, branch, agent or employee, record dispositions,
  open a LAN.
* **BC fee & portfolio** - fee recomputed vs booked by stream, Standard AUM, 90+ DPD,
  F2 collections and the F9 complaint rate.
* **Outputs** - export the Excel working papers and the PDF summary, and download them.

Everything stays in the engagement folder on this computer.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

from bcfee import review, settings, workflow
from bcfee.checks import run_checks
from bcfee.dictionary import load_dictionary
from bcfee.reporting import (
    by_fee,
    check_table,
    list_runs,
    load_run,
    write_summary_pdf,
    write_working_papers,
)
from bcfee.reporting import portfolio as pf
from bcfee.schemas import Disposition
from bcfee.storage import Engagement, Manifest
from bcfee.ui import charts

st.set_page_config(page_title="Lekhāparīkṣā · BC Fee Analytics", layout="wide")
st.logo(str(Path(__file__).with_name("logo.svg")), size="large")


def _arg(name: str, env: str) -> str:
    args = sys.argv[1:]
    if name in args and args.index(name) + 1 < len(args):
        return args[args.index(name) + 1]
    return os.environ.get(env, "")


# --------------------------------------------------------------------------- state


def _review_stamp(root: str) -> float:
    d = review.dispositions_dir(Engagement(Path(root)))
    return max((p.stat().st_mtime for p in d.glob("*.parquet")), default=0.0)


@st.cache_data(show_spinner=False)
def _runs(root: str, _stamp: float) -> list[dict]:
    return list_runs(root)


@st.cache_data(show_spinner="Loading run...")
def _run(root: str, run_id: str, _review: float):
    run = load_run(root, run_id)
    con = pf.connect(root, refresh=False)
    try:
        exc = pf.exceptions_frame(con, run.exceptions)
    finally:
        con.close()
    return run, pd.DataFrame(check_table(run)), exc


@st.cache_resource(show_spinner="Opening the engagement catalog...")
def _con(root: str, _stamp: float):
    return pf.connect(root, refresh=True)


def _results_stamp(root: str) -> float:
    d = Path(root) / "results"
    return max((p.stat().st_mtime for p in d.glob("run_id=*")), default=0.0)


def _money(v) -> str:
    if v is None or pd.isna(v):
        return "-"
    return f"₹ {float(v) / 1e7:,.2f} cr"


def _with_table(chart, df: pd.DataFrame, label: str = "Show data") -> None:
    st.altair_chart(chart, width="stretch")
    with st.expander(label):
        st.dataframe(df, hide_index=True, width="stretch")


# --------------------------------------------------------------------------- sidebar

_arg_eng = _arg("--engagement", "BCFEE_ENGAGEMENT")
if "workspace" not in st.session_state:
    st.session_state.workspace = (
        str(Path(_arg_eng).resolve().parent)
        if _arg_eng
        else (_arg("--workspace", "BCFEE_HOME") or str(workflow.default_workspace()))
    )
    st.session_state.engagement = Path(_arg_eng).resolve().name if _arg_eng else None

st.sidebar.text_input(
    "Workspace folder", key="workspace", help="Engagement folders live here, one per review."
)
_engs = [p.name for p in workflow.list_engagements(st.session_state.workspace)]
if st.session_state.get("engagement") not in _engs:
    st.session_state.engagement = _engs[0] if _engs else None
if _engs:
    st.sidebar.selectbox("Engagement", _engs, key="engagement")
else:
    st.sidebar.info("No engagements yet: create one on **Start**.")

E: Engagement | None = None
root: str | None = None
if st.session_state.get("engagement"):
    E = Engagement.create(
        Path(st.session_state.workspace).expanduser() / st.session_state.engagement
    )
    root = str(E.root)

st.sidebar.text_input(
    "PII key (this engagement)",
    type="password",
    key="pii_text",
    help="Used to tokenise PAN, Aadhaar, names, phones and account numbers. Use the same "
    "key for every load of an engagement. It is kept only for this browser session.",
)
PII_KEY: bytes | None = (
    workflow.key_bytes(st.session_state.pii_text) if st.session_state.get("pii_text") else None
)
if E is not None:
    _ks = workflow.key_status(E, PII_KEY)
    st.sidebar.caption(
        {
            "none": "No PII key entered: files with PII columns cannot be loaded.",
            "new": "Key will be remembered (as a check value) at the first load.",
            "match": ":green[Key matches this engagement.]",
            "mismatch": ":red[This is not the key this engagement was loaded with.]",
        }[_ks]
    )

runs: list[dict] = []
run_id = None
if root and (Path(root) / "manifest.json").exists():
    runs = _runs(root, _results_stamp(root))
if runs:
    labels = {
        r["run_id"]: f"{r['created_at']} · {r.get('period_end') or ''} · {r['checks']} tests"
        for r in runs
    }
    run_id = st.sidebar.selectbox("Test run", list(labels), format_func=labels.get)


def _need_engagement() -> bool:
    if E is None:
        st.info("Choose an engagement in the sidebar, or create one on **Start**.")
        return False
    return True


def _need_run() -> bool:
    if not _need_engagement():
        return False
    if run_id is None:
        st.warning("No test run yet. Load data, then open **Run tests**.")
        return False
    return True


# --------------------------------------------------------------------------- setup pages


def start() -> None:
    st.title("Start")
    st.markdown(
        "**Workflow:** 1. create an engagement · 2. enter the PII key (sidebar) · "
        "3. **Load data** · 4. confirm **Column mapping** if asked · 5. **Run tests** · "
        "6. review in **Exception explorer** · 7. download from **Outputs**."
    )
    a, b = st.columns(2)
    with a, st.form("new_engagement", clear_on_submit=True):
        st.subheader("New engagement")
        name = st.text_input("Name", placeholder="bfil-bc-fee-fy27")
        if st.form_submit_button("Create", type="primary"):
            try:
                e = workflow.create_engagement(st.session_state.workspace, name)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state.engagement = e.root.name
                st.rerun()
    with b, st.form("demo"):
        st.subheader("Try with a synthetic book")
        st.caption(
            "Generates a made-up BC book (11 reports, fee ledger, control totals) with planted "
            "exceptions, no client data, loads it and runs the 78 A4A and A4B tests. Takes "
            "under a minute."
        )
        dname = st.text_input("Engagement name", value="demo")
        loans = st.number_input("Loans", min_value=1000, max_value=20000, value=2000, step=500)
        if st.form_submit_button("Create demo engagement"):
            try:
                with st.status("Building the demo...", expanded=True) as box:
                    e, s = workflow.run_demo(
                        st.session_state.workspace, dname, int(loans), progress=box.write
                    )
                    box.update(label=f"Demo ready: {s.by_status()}", state="complete")
            except Exception as exc:  # noqa: BLE001 - shown to the user
                st.error(f"Demo failed: {exc}")
            else:
                st.session_state.engagement = e.root.name
                st.cache_data.clear()
                st.rerun()
    if E is None:
        return
    _settings_form()
    st.subheader(f"Where files go for **{E.root.name}**")
    st.dataframe(
        pd.DataFrame(
            [
                ("Engagement folder", E.root, "everything for this review"),
                ("Client files as received", E.root / "landing", "copied here on load"),
                ("Raw tables", E.root / "bronze", "as read from the files"),
                ("Standardised tables", E.root / "silver", "standard names, typed, PII tokenised"),
                ("Header mappings", E.mappings_dir, "edited on Column mapping"),
                ("Test results", E.root / "results", "one folder per run"),
                ("Exports (Excel, PDF)", E.root / "exports", "download them on Outputs"),
            ],
            columns=["What", "Folder", "Note"],
        ).astype(str),
        hide_index=True,
        width="stretch",
    )


def _settings_form() -> None:
    """Engagement settings used by every run: client, FY, threshold and sign-off names."""
    cur = settings.read(E)
    with st.form("settings"):
        st.subheader(f"Engagement settings for **{E.root.name}**")
        c = st.columns([3, 2, 2, 2])
        client = c[0].text_input("Client", value=cur["client"])
        fy_start = c[1].date_input("FY start", value=cur["fy_start"])
        fy_end = c[2].date_input("FY end", value=cur["fy_end"])
        thr = c[3].number_input(
            "Threshold (₹)", min_value=0, value=int(cur["threshold"]), step=5000,
            help="Fee differences at or below this are not reported. Proposed at 50% of "
            "performance materiality; agree it with the partner before relying on results.",
        )  # fmt: skip
        c = st.columns([2, 2, 4])
        prep = c[0].text_input("Prepared by", value=cur["prepared_by"])
        rev = c[1].text_input("Reviewed by", value=cur["reviewed_by"])
        hol = c[2].text_input(
            "Bank holidays (YYYY-MM-DD, comma separated)",
            value=", ".join(str(d) for d in cur["holidays"]),
        )
        if st.form_submit_button("Save settings"):
            try:
                days = [pd.Timestamp(x.strip()).date() for x in hol.split(",") if x.strip()]
            except ValueError:
                st.error("Holidays must be dates as YYYY-MM-DD.")
            else:
                settings.write(E, {"client": client, "fy_start": fy_start, "fy_end": fy_end,
                                   "threshold": thr, "prepared_by": prep, "reviewed_by": rev,
                                   "holidays": days})  # fmt: skip
                st.success("Saved. The next run uses these settings.")


def _report_names() -> list[str]:
    return [r.name for r in load_dictionary().reports]


def _outcomes(outs: list[workflow.LoadOutcome]) -> None:
    ok = [o for o in outs if o.ok]
    if ok:
        st.success(f"{len(ok)} of {len(outs)} file(s) loaded.")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "file": o.file,
                        "report": o.record.report,
                        "as on": o.record.as_on_date,
                        "status": o.record.status,
                        "rows": o.record.rows_silver,
                        "rejected": o.record.rows_rejected,
                        "warnings": "; ".join(o.record.warnings),
                    }
                    for o in ok
                ]
            ),
            hide_index=True,
            width="stretch",
        )
        if any(o.record.status == "needs_mapping" for o in ok):
            st.warning("Some files need their key columns mapped: open **Column mapping**.")
    for o in outs:
        if not o.ok:
            hint = f" Best matches: {', '.join(o.candidates)}." if o.candidates else ""
            st.error(f"**{o.file}**: {o.error}{hint} Pick the report below and load it again.")


def _load_form(key: str):
    c = st.columns([1, 2, 1, 1])
    tape = c[0].date_input(
        "Data as on (period end)", value=None, key=f"{key}_tape",
        help="The date the file is drawn up to, e.g. 31 March 2027 for the FY files.",
    )  # fmt: skip
    rep = c[1].selectbox("Report", ["Detect automatically", *_report_names()], key=f"{key}_report")
    sheet = c[2].text_input("Sheet (Excel, optional)", key=f"{key}_sheet")
    hdr = c[3].number_input("Header row (optional)", 0, 1000, 0, key=f"{key}_hdr")
    force = st.checkbox("Reload even if this exact file was loaded before", key=f"{key}_force")
    opts = {
        "report": None if rep == "Detect automatically" else rep,
        "sheet": sheet or None,
        "header_row": int(hdr) or None,
        "pii_key": PII_KEY,
        "force": force,
    }
    return tape, opts


def _ready_to_load(tape) -> bool:
    if tape is None:
        st.error("Enter the date these files are drawn up to (period end).")
        return False
    if PII_KEY and not workflow.check_pii_key(E, PII_KEY):
        st.error("The PII key does not match this engagement. Check the key in the sidebar.")
        return False
    return True


def load_data() -> None:
    st.title("Load data")
    if not _need_engagement():
        return
    st.caption(
        "CSV, TXT, TSV or XLSX (save .xls as .xlsx). Load one period-end date at a time; the "
        "report and header row are detected and headers are mapped to the standard names."
    )
    up, folder = st.tabs(["Upload files", "Files in a folder on this computer"])
    with up:
        files = st.file_uploader(
            "Client files",
            type=[s.lstrip(".") for s in sorted(workflow.SUPPORTED_SUFFIXES)],
            accept_multiple_files=True,
        )
        tape, opts = _load_form("up")
        if st.button("Load uploaded files", type="primary", disabled=not files):
            if _ready_to_load(tape):
                with st.spinner(f"Loading {len(files)} file(s)..."):
                    outs = workflow.ingest_uploads(
                        E, [(f.name, f.getvalue()) for f in files], tape, **opts
                    )
                st.cache_data.clear()
                st.cache_resource.clear()
                _outcomes(outs)
    with folder:
        path = st.text_input("Folder path", placeholder=r"C:\Users\me\Client files\Dec-2026")
        found = workflow.folder_files(path) if path else []
        if path and not found:
            st.warning("No CSV, TXT, TSV or XLSX files directly in that folder.")
        picked = st.multiselect("Files", [p.name for p in found], default=[p.name for p in found])
        tape2, opts2 = _load_form("dir")
        if st.button("Load selected files", type="primary", disabled=not picked):
            if _ready_to_load(tape2):
                paths = [p for p in found if p.name in picked]
                bar = st.progress(0.0)
                outs = []
                for i, p in enumerate(paths, start=1):
                    bar.progress(i / len(paths), text=f"Loading {p.name}")
                    outs += workflow.ingest_paths(E, [p], tape2, **opts2)
                st.cache_data.clear()
                st.cache_resource.clear()
                _outcomes(outs)
    st.subheader("Loaded so far")
    _loads_table()


def _loads_table() -> None:
    loads = Manifest.read(E).current_loads() if E else []
    if not loads:
        st.info("Nothing loaded yet.")
        return
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "report": r.report,
                    "as on": r.as_on_date,
                    "file": r.source_name,
                    "status": r.status,
                    "rows": r.rows_silver,
                    "rejected": r.rows_rejected,
                    "duplicate keys": r.duplicate_keys,
                    "missing required": ", ".join(r.missing_required),
                    "warnings": "; ".join(r.warnings),
                    "loaded at": r.loaded_at,
                }
                for r in sorted(loads, key=lambda x: (x.report, x.as_on_date))
            ]
        ),
        hide_index=True,
        width="stretch",
    )


_IGNORE = "(ignore this column)"
_METHOD_NOTE = {
    "exact": "matched",
    "confirmed": "confirmed",
    "ignored": "ignored",
    "fuzzy": "suggestion: please confirm",
    "conflict": "two headers for one column: pick one",
    "other_report": "belongs to another report",
    "unmapped": "no match",
}


def mapping() -> None:
    st.title("Column mapping")
    if not _need_engagement():
        return
    loads = Manifest.read(E).current_loads()
    if not loads:
        st.info("Load data first.")
        return
    d = load_dictionary()
    by_report: dict[str, list] = {}
    for r in loads:
        by_report.setdefault(r.report, []).append(r)

    def _label(slug: str) -> str:
        recs = by_report[slug]
        attention = sum(m.method in ("fuzzy", "conflict", "unmapped") for m in recs[-1].mapping)
        flag = " · needs mapping" if any(x.status == "needs_mapping" for x in recs) else ""
        return f"{d.report(slug).name} ({attention} to review{flag})"

    def _todo(slug: str) -> tuple:
        recs = by_report[slug]
        n = sum(m.method in ("fuzzy", "conflict", "unmapped") for m in recs[-1].mapping)
        return (not any(x.status == "needs_mapping" for x in recs), -n, slug)

    slugs = sorted(by_report, key=_todo)
    slug = st.selectbox("Report", slugs, format_func=_label)
    spec = d.report(slug)
    rec = sorted(by_report[slug], key=lambda x: x.loaded_at)[-1]
    st.caption(
        f"Latest file: {rec.source_name} (as on {rec.as_on_date}). Choose the standard column "
        "for each client header; saving applies it to every loaded file of this report. "
        f"Key columns: {', '.join(spec.key_columns)}."
    )
    options = ["", _IGNORE] + [c.name for c in spec.columns]
    rows = [
        {
            "client header": m.source,
            "status": _METHOD_NOTE.get(m.method, m.method),
            "use as": (
                m.standard
                if m.method in ("exact", "confirmed", "fuzzy") and m.standard
                else (_IGNORE if m.method == "ignored" else "")
            ),
            "_orig": m.standard if m.method in ("exact", "confirmed") else None,
            "_method": m.method,
        }
        for m in rec.mapping
    ]
    df = pd.DataFrame(rows)
    done = df._method.isin(["exact", "confirmed", "ignored"])
    n_review = int((~done).sum())
    mapped = {m.standard for m in rec.mapping if m.method in ("exact", "confirmed") and m.standard}
    not_in_file = [c.name for c in spec.columns if c.name not in mapped]
    c = st.columns(4)
    c[0].metric("Headers in the file", len(df))
    c[1].metric("Mapped to standard", len(mapped))
    c[2].metric("To review", n_review)
    c[3].metric("Standard columns not in the file", len(not_in_file))
    if n_review == 0:
        st.success("Every header of this report is mapped. You can still change any of them below.")
    only = st.toggle("Show only headers to review", value=n_review > 0, key=f"only_{slug}")
    view = df[~done] if only else df
    edited = st.data_editor(
        view[["client header", "status", "use as"]],
        hide_index=True,
        width="stretch",
        disabled=["client header", "status"],
        column_config={
            "use as": st.column_config.SelectboxColumn("Use as (standard column)", options=options)
        },
        key=f"map_{slug}",
    )
    if rec.missing_required:
        st.warning(f"Required columns not found: {', '.join(rec.missing_required)}")
    if not_in_file:
        with st.expander(f"Standard columns of {spec.name} not in this file ({len(not_in_file)})"):
            st.write(", ".join(not_in_file))
    if st.button("Save mapping and rebuild", type="primary"):
        updates: dict[str, str | None] = {}
        for i, row in edited.iterrows():
            orig = view.loc[i]
            choice = row["use as"] or ""
            if choice == _IGNORE:
                if orig._method != "ignored":
                    updates[row["client header"]] = None
            elif choice and (choice != orig._orig or orig._method not in ("exact", "confirmed")):
                updates[row["client header"]] = choice
        if not updates:
            st.info("No changes to save.")
            return
        try:
            with st.spinner("Rebuilding the standardised tables..."):
                recs = workflow.confirm_mappings(E, slug, updates, pii_key=PII_KEY)
        except Exception as exc:  # noqa: BLE001 - shown to the user
            st.error(str(exc))
        else:
            st.cache_data.clear()
            st.cache_resource.clear()
            st.success(
                f"Saved {len(updates)} mapping(s); rebuilt {len(recs)} load(s): "
                + ", ".join(f"{r.as_on_date} {r.status}" for r in recs)
            )


# --------------------------------------------------------------------------- analytics pages


def home() -> None:
    st.title("Engagement home")
    if not _need_run():
        return
    run, checks, exc = _run(root, run_id, _review_stamp(root))
    m = run.manifest
    st.caption(
        f"Period {m.get('period_start')} to {m.get('period_end')} · data as on "
        f"{m.get('as_on_date')} · code {m.get('code_version')}"
    )
    ran = checks[checks.run_status.isin(["Run, no exceptions", "Run, exceptions to review"])]
    c = st.columns(5)
    c[0].metric("Tests run", f"{len(ran)} of {len(checks)}")
    c[1].metric("Exceptions", f"{len(exc):,}")
    c[2].metric("High severity", f"{(exc.severity == 'High').sum():,}")
    c[3].metric("Open", f"{(exc.status == Disposition.OPEN.value).sum():,}")
    c[4].metric(
        "Amount at risk (sum)", _money(exc.amount_at_risk.astype(float).sum() if len(exc) else 0)
    )

    fees = pd.DataFrame(by_fee(run, _con(root, _results_stamp(root))))
    if len(fees) and fees.booked.notna().any():
        st.subheader("BC fee: booked vs recomputed under the fee grid")
        st.dataframe(
            fees[["fee_code", "stream", "booked", "recomputed", "difference", "tests",
                  "exceptions", "open"]],
            hide_index=True,
            width="stretch",
            column_config={
                "fee_code": "Fee",
                "booked": st.column_config.NumberColumn("Booked (₹)", format="localized"),
                "recomputed": st.column_config.NumberColumn("Recomputed (₹)", format="localized"),
                "difference": st.column_config.NumberColumn(
                    "Difference (₹)", format="localized", help="Booked minus recomputed"
                ),
            },
        )  # fmt: skip
    left, right = st.columns(2)
    status = checks.groupby("status").size().reset_index(name="tests")
    with left:
        _with_table(
            charts.ranked_bars(status, "status", "tests", "Tests by status", "Tests"), status
        )
    open_ = exc[exc.status == Disposition.OPEN.value]
    grp = (
        open_.merge(checks[["ref", "group"]], left_on="check_ref", right_on="ref")
        .groupby("group")
        .size()
        .reset_index(name="open")
    )
    with right:
        if len(grp):
            _with_table(
                charts.ranked_bars(grp, "group", "open", "Open exceptions by type", "Exceptions"),
                grp,
            )
        else:
            st.success("No open exceptions.")
    st.subheader("Tests with the most open exceptions")
    top = checks[checks.open > 0].sort_values(["high", "open"], ascending=False).head(15)
    st.dataframe(
        top[
            [
                "ref",
                "title",
                "status",
                "exceptions",
                "high",
                "medium",
                "low",
                "open",
                "amount_at_risk",
            ]
        ],
        hide_index=True,
        width="stretch",
    )


def readiness() -> None:
    st.title("Data readiness")
    if not _need_engagement():
        return
    st.caption(
        "Each report of the data request (plus the fee ledger and control totals): received, "
        "files, rows, rejected rows and missing required columns."
    )
    df = pf.readiness(E)
    c = st.columns(4)
    c[0].metric("Reports received", f"{int(df.received.sum())} of {len(df)}")
    c[1].metric("Rows loaded", f"{int(df.rows.sum()):,}")
    c[2].metric("Rows rejected", f"{int(df.rejected.sum()):,}")
    c[3].metric("Reports with missing required columns", int((df.missing_required != "").sum()))
    show = st.segmented_control(
        "Show", ["All", "Not received", "Issues"], default="All", label_visibility="collapsed"
    )
    if show == "Not received":
        df = df[~df.received]
    elif show == "Issues":
        df = df[(df.rejected > 0) | (df.missing_required != "") | (df.warnings > 0)]
    st.dataframe(df, hide_index=True, width="stretch")
    st.subheader("Loaded files")
    _loads_table()


def check_runs() -> None:
    st.title("Run tests")
    if not _need_engagement():
        return
    with st.form("run"):
        c = st.columns([2, 2, 2, 1])
        sheets = c[0].multiselect(
            "Programs", ["a4a", "a4b"], default=["a4a", "a4b"],
            format_func={"a4a": "A4A analytics", "a4b": "A4B fraud"}.get,
        )  # fmt: skip
        ps = c[1].date_input("Period start (blank = first month)", value=None)
        pe = c[2].date_input("Period end (blank = latest month)", value=None)
        go = c[3].form_submit_button("Run tests", type="primary")
    if go:
        bar = st.progress(0.0, text="Starting...")

        def _tick(done: int, total: int, ref: str) -> None:
            bar.progress(done / max(total, 1), text=f"{done} of {total} tests · running {ref}")

        s = run_checks(
            E,
            sheets=tuple(sheets) or ("a4a", "a4b"),
            period_start=ps,
            period_end=pe,
            progress=_tick,
        )
        bar.progress(1.0, text="Done")
        st.success(f"Run {s.run_id}: {s.by_status()}")
        st.cache_data.clear()
        st.rerun()
    if not _need_run():
        return
    run, checks, _ = _run(root, run_id, _review_stamp(root))
    st.caption("Export the Excel working papers and the PDF summary on **Outputs**.")
    c = st.columns(3)
    groups = c[0].multiselect("Type of Analytics", list(dict.fromkeys(checks.group)))
    statuses = c[1].multiselect("Status", sorted(checks.status.unique()))
    text = c[2].text_input("Search code or subheader")
    df = checks
    if groups:
        df = df[df.group.isin(groups)]
    if statuses:
        df = df[df.status.isin(statuses)]
    if text:
        t = text.lower()
        df = df[df.ref.str.lower().str.contains(t) | df.title.str.lower().str.contains(t)]
    st.dataframe(
        df[
            [
                "ref",
                "title",
                "fee_tests",
                "status",
                "population",
                "exceptions",
                "sample_size",
                "high",
                "medium",
                "low",
                "open",
                "amount_at_risk",
                "conclusion",
                "parameters",
                "runtime_seconds",
                "message",
            ]
        ],
        hide_index=True,
        width="stretch",
        column_config={
            "ref": "Code",
            "title": "Subheader",
            "fee_tests": "BC fee test",
            "population": "Total population",
            "exceptions": "Exception count",
            "sample_size": "Sample size",
            "conclusion": "Team conclusion (draft)",
            "amount_at_risk": st.column_config.NumberColumn("Amount at risk", format="localized"),
            "runtime_seconds": st.column_config.NumberColumn("Seconds", format="%.2f"),
        },
    )


def explorer() -> None:
    st.title("Exception explorer")
    if not _need_run():
        return
    run, checks, exc = _run(root, run_id, _review_stamp(root))
    if exc.empty:
        st.success("This run has no exceptions.")
        return
    c = st.columns(4)
    refs = c[0].multiselect("Test", sorted(exc.check_ref.unique()))
    sev = c[1].multiselect("Severity", ["High", "Medium", "Low"])
    disp = c[2].multiselect("Disposition", [d.value for d in Disposition])
    text = c[3].text_input("Entity or LAN contains")
    c = st.columns(4)
    prod = c[0].multiselect("Product", sorted(exc["product"].dropna().unique()))
    br = c[1].multiselect("Branch", sorted(exc["branch"].dropna().unique()))
    ag = c[2].multiselect("Agent", sorted(exc["agent"].dropna().unique()))
    emp = c[3].multiselect("Employee", sorted(exc["employee"].dropna().unique()))
    df = exc
    for col, vals in (
        ("check_ref", refs),
        ("severity", sev),
        ("status", disp),
        ("product", prod),
        ("branch", br),
        ("agent", ag),
        ("employee", emp),
    ):
        if vals:
            df = df[df[col].isin(vals)]
    if text:
        t = text.upper()
        df = df[df.entity_id.str.upper().str.contains(t) | df.lan.fillna("").str.contains(t)]
    df = df.reset_index(drop=True)
    st.caption(f"{len(df):,} exceptions. Select rows to record a disposition.")
    cols = [
        "check_ref",
        "entity_type",
        "entity_id",
        "severity",
        "amount_at_risk",
        "expected",
        "actual",
        "difference",
        "as_on_date",
        "lan",
        "product",
        "branch",
        "agent",
        "employee",
        "status",
        "reviewer",
        "comment",
        "details",
    ]
    ev = st.dataframe(
        df[cols],
        hide_index=True,
        width="stretch",
        on_select="rerun",
        selection_mode="multi-row",
        key="exc_table",
        column_config={
            "check_ref": "Test",
            "entity_id": "Entity",
            "amount_at_risk": st.column_config.NumberColumn("Amount at risk", format="localized"),
            "difference": st.column_config.NumberColumn("Difference", format="localized"),
            "as_on_date": st.column_config.DateColumn("As on", format="YYYY-MM-DD"),
            "status": "Disposition",
        },
    )
    picked = df.iloc[ev.selection.rows] if ev.selection.rows else df.iloc[0:0]
    with st.form("disposition", clear_on_submit=True):
        st.markdown(f"**Disposition for {len(picked)} selected exception(s)**")
        c = st.columns([2, 1, 3])
        status = c[0].selectbox(
            "Disposition",
            [d.value for d in Disposition if d != Disposition.OPEN] + [Disposition.OPEN.value],
        )
        who = c[1].text_input("Reviewer initials")
        note = c[2].text_input("Comment")
        if st.form_submit_button("Save", type="primary"):
            if picked.empty:
                st.error("Select at least one exception first.")
            elif not who.strip():
                st.error("Reviewer initials are required.")
            else:
                review.record(
                    E,
                    zip(picked.check_ref, picked.entity_id, strict=True),
                    status,
                    who,
                    note or None,
                    run_id,
                )
                st.cache_data.clear()
                st.rerun()

    st.divider()
    st.subheader("Open a LAN")
    default = picked.lan.dropna().iloc[0] if len(picked.lan.dropna()) else ""
    lan = st.text_input("LAN", value=default)
    if lan:
        con = _con(root, _results_stamp(root))
        prof = pf.loan_profile(con, lan)
        if not prof:
            st.warning(f"{lan} is not in the disbursement register or the portfolio file.")
            return
        st.json({k: (str(v) if v is not None else None) for k, v in prof.items()}, expanded=False)
        hist = pf.loan_history(con, lan)
        if len(hist):
            a, b = st.columns(2)
            with a:
                _with_table(
                    charts.history_chart(hist, "closing_pos", "Principal outstanding (₹)"),
                    hist,
                )
            with b:
                st.altair_chart(
                    charts.history_chart(hist, "dpd", "Days past due", ",.0f"), width="stretch"
                )
        rec = pf.loan_receipts(con, lan)
        if len(rec):
            st.markdown("**Receipts**")
            st.dataframe(rec, hide_index=True, width="stretch")
        st.markdown("**All exceptions on this LAN in the run**")
        st.dataframe(exc[exc.lan == lan][cols], hide_index=True, width="stretch")


def portfolio() -> None:
    st.title("BC fee & portfolio")
    if not _need_engagement():
        return
    con = _con(root, _results_stamp(root))
    fees = pf.fee_comparison(con)
    if fees.empty:
        st.warning("No portfolio file loaded yet.")
        return
    booked = fees[fees.booked.notna()]
    if len(booked):
        summ = pf.fee_summary(con)
        c = st.columns(4)
        c[0].metric("Booked (₹)", _money(summ.booked.sum()))
        c[1].metric("Recomputed (₹)", _money(summ.recomputed.sum()))
        c[2].metric("Difference (₹)", _money(summ.difference.sum()), help="Booked minus recomputed")
        c[3].metric("Streams with a difference", int((summ.difference.abs() >= 1).sum()))
        a, b = st.columns([3, 2])
        with a:
            names = dict(zip(summ.fee_code, summ.stream, strict=True))
            code = st.segmented_control(
                "Stream", list(names), default=list(names)[0], format_func=lambda c: c,
                help="F1 to F9 as in the fee grid",
            )  # fmt: skip
            one = booked[booked.fee_code == (code or list(names)[0])]
            _with_table(charts.fee_chart(one, f"{names.get(code, code)}: booked vs recomputed"),
                        one.drop(columns=["stream"]))  # fmt: skip
        with b:
            d = summ.assign(abs_difference=summ.difference.abs())[["stream", "abs_difference"]]
            _with_table(
                charts.ranked_bars(d, "stream", "abs_difference",
                                   "Absolute difference by stream", "₹"),
                summ,
            )  # fmt: skip
    else:
        st.info("No fee ledger loaded: the recomputed fee is shown without a comparison.")
        st.dataframe(fees, hide_index=True, width="stretch")
    aum = pf.aum_trend(con)
    scale = charts.product_scale(list(aum["product"].unique()))
    a, b = st.columns(2)
    with a:
        _with_table(charts.aum_chart(aum, scale), aum)
    with b:
        npa = pf.npa_trend(con)
        _with_table(charts.npa_chart(npa, scale), npa)
    a, b = st.columns(2)
    with a:
        dpd = pf.dpd_mix(con)
        _with_table(charts.overdue_chart(dpd), dpd.drop(columns="order"))
    with b:
        col = pf.collections_90(con)
        if len(col):
            _with_table(charts.collections_chart(col), col)
    comp = pf.complaint_rate(con)
    if len(comp):
        _with_table(charts.complaint_chart(comp), comp)


def outputs() -> None:
    st.title("Outputs")
    if not _need_engagement():
        return
    st.caption(f"Files are saved in {E.root / 'exports'} and are never overwritten.")
    if run_id is not None:
        xl, pdf = st.columns(2)
        if xl.button("Export working papers (Excel)", type="primary"):
            with st.spinner("Writing the workbook..."):
                out = write_working_papers(E, run_id)
            xl.success(f"Saved {out.name}")
        if pdf.button("Export summary (PDF)", type="primary"):
            try:
                with st.spinner("Writing the PDF..."):
                    out = write_summary_pdf(E, run_id)
            except RuntimeError as exc:  # ReportLab not installed
                pdf.error(str(exc))
            else:
                pdf.success(f"Saved {out.name}")
    else:
        st.warning("No test run yet: run the tests first.")
    files = workflow.list_exports(E)
    if not files:
        st.info("No exports yet.")
        return
    st.subheader("Exported files")
    for i, f in enumerate(files):
        if f.is_dir():  # the workbook's CSV folder: open it from Explorer
            continue
        c = st.columns([4, 2, 1])
        c[0].markdown(f"**{f.name}**  \n:gray[{f.parent.name}]")
        c[1].caption(f"{f.stat().st_size / 1024:,.0f} KB")
        mime = (
            "application/pdf"
            if f.suffix.lower() == ".pdf"
            else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        c[2].download_button("Download", f.read_bytes(), file_name=f.name, mime=mime, key=f"dl{i}")


_PAGES = {
    "Setup": [
        (start, "Start", ":material/rocket_launch:"),
        (load_data, "Load data", ":material/upload_file:"),
        (mapping, "Column mapping", ":material/table_edit:"),
        (readiness, "Data readiness", ":material/fact_check:"),
    ],
    "Analytics": [
        (check_runs, "Run tests", ":material/play_circle:"),
        (home, "Engagement home", ":material/home:"),
        (explorer, "Exception explorer", ":material/search:"),
        (portfolio, "BC fee & portfolio", ":material/monitoring:"),
    ],
    "Outputs": [(outputs, "Outputs", ":material/download:")],
}
_start = os.environ.get("BCFEE_UI_PAGE", "start")  # page to open on (used by tests)
nav = st.navigation(
    {
        sec: [st.Page(fn, title=t, icon=i, default=fn.__name__ == _start) for fn, t, i in items]
        for sec, items in _PAGES.items()
    }
)
nav.run()
