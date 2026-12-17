"""Command line: ``bcfee <command>``.

    bcfee dictionary build --workbook <xlsx> [--out <yaml>]
    bcfee dictionary show [<report>]
    bcfee init <engagement>
    bcfee ingest <engagement> <file>... --as-on-date YYYY-MM-DD [--report <name>]
                 [--sheet <name>] [--header-row N] [--force]
    bcfee standardise <engagement> <load_id>
    bcfee status <engagement>
    bcfee check list [--sheet a4a|a4b]
    bcfee check run <engagement> [--refs ATC-01,FBF-05] [--sheet a4a|a4b]
                    [--period-start YYYY-MM-DD] [--period-end YYYY-MM-DD]
    bcfee export <engagement> [--run-id ID] [--out <xlsx>] [--max-rows N]
    bcfee demo <engagement> [--loans 1000] [--seed 2027]   (synthetic book, no client data)
    bcfee summary <engagement> [--run-id ID] [--out <pdf>]   (needs: pip install -e ".[pdf]")
    bcfee ui [<engagement>] [--workspace <dir>] [--port 8501]   (needs: pip install -e ".[ui]")
    bcfee desktop [--workspace <dir>] [--port 8512] [--no-browser]   (React desktop app;
                  build it once with npm in desktop/, see desktop/README.md)

Every command also runs as ``python -m bcfee ...`` (where bcfee.exe is blocked).
The PII key for tokenisation is read from the ``BCFEE_PII_KEY`` environment variable.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from bcfee.dictionary import DEFAULT_PATH, load_dictionary
from bcfee.dictionary.builder import read_workbook, write_yaml
from bcfee.intake import ingest_file, pii_key_from_env, restandardise
from bcfee.storage import Engagement, Manifest


def _cmd_dictionary_build(a: argparse.Namespace) -> int:
    d = read_workbook(a.workbook, a.fraud)
    out = write_yaml(d, a.out)
    cols = sum(len(r.columns) for r in d.reports)
    print(
        f"{out}: {len(d.reports)} reports, {cols} column rows, "
        f"{len(d.standard_columns)} standard columns"
    )
    return 0


def _cmd_dictionary_show(a: argparse.Namespace) -> int:
    d = load_dictionary()
    if not a.report:
        for r in d.reports:
            print(f"{r.slug:32} {len(r.columns):3} cols  key={','.join(r.key_columns)}")
        return 0
    r = d.report(a.report)
    print(f"{r.name} ({r.slug}): {r.purpose}")
    for c in r.columns:
        flags = c.required.value + (" PII" if c.pii else "")
        print(
            f"  {c.name:32} {c.data_type.value:8} {c.physical_type:14} {flags:8} "
            f"{', '.join(c.aliases)}"
        )
    return 0


def _cmd_catalog_build(a: argparse.Namespace) -> int:
    from bcfee.checks import checks_dir
    from bcfee.checks.program import build

    files = build([a.workbook] + ([a.fraud] if a.fraud else []), Path(a.out or checks_dir()))
    print(f"{len(files)} check specs written under {Path(a.out or checks_dir())}")
    return 0


def _cmd_init(a: argparse.Namespace) -> int:
    e = Engagement.create(a.engagement)
    print(f"engagement folder ready: {e.root}")
    return 0


def _print_load(rec) -> None:
    print(
        f"{rec.load_id}  {rec.report}  {rec.as_on_date}  {rec.status}  "
        f"bronze={rec.rows_bronze} silver={rec.rows_silver} rejected={rec.rows_rejected} "
        f"dup_keys={rec.duplicate_keys}"
    )
    for w in rec.warnings:
        print(f"    ! {w}")


def _cmd_ingest(a: argparse.Namespace) -> int:
    e = Engagement.create(a.engagement)
    key = pii_key_from_env()
    for f in a.files:
        rec = ingest_file(
            e,
            f,
            date.fromisoformat(a.as_on_date),
            report=a.report,
            sheet=a.sheet,
            header_row=a.header_row,
            pii_key=key,
            force=a.force,
        )
        print(f"{Path(f).name}:")
        _print_load(rec)
    return 0


def _cmd_standardise(a: argparse.Namespace) -> int:
    e = Engagement(Path(a.engagement).resolve())
    _print_load(restandardise(e, a.load_id, pii_key=pii_key_from_env()))
    return 0


def _cmd_status(a: argparse.Namespace) -> int:
    e = Engagement(Path(a.engagement).resolve())
    m = Manifest.read(e)
    loads = m.current_loads()
    if not loads:
        print("no loads yet")
    for rec in loads:
        _print_load(rec)
    received = {r.report for r in loads}
    missing = [r.slug for r in load_dictionary().reports if r.slug not in received]
    print(f"\n{len(received)} reports received, {len(missing)} not received")
    return 0


def _sheets(a: argparse.Namespace) -> tuple[str, ...]:
    return tuple(a.sheet) if a.sheet else ("a4a", "a4b")


def _cmd_check_list(a: argparse.Namespace) -> int:
    from bcfee.checks import load_catalog

    for ref, s in load_catalog(sheets=_sheets(a)).items():
        print(f"{ref:8} {s.impl_status:12} {s.impl_kind:7} {s.title}")
    return 0


def _cmd_check_run(a: argparse.Namespace) -> int:
    from bcfee.checks import run_checks

    refs = [r.strip() for r in a.refs.split(",") if r.strip()] if a.refs else None
    s = run_checks(
        a.engagement,
        refs,
        sheets=_sheets(a),
        period_start=date.fromisoformat(a.period_start) if a.period_start else None,
        period_end=date.fromisoformat(a.period_end) if a.period_end else None,
    )
    for ref, r in s.results.items():
        line = f"{ref:8} {r.status.value:30} {r.exception_count:6}"
        if r.message:
            line += "  " + r.message.splitlines()[0][:120]
        print(line)
    counts = ", ".join(f"{k}: {v}" for k, v in s.by_status().items())
    print(f"\nrun {s.run_id}: {counts}\nresults: {s.results_dir}")
    return 1 if any(r.status.value == "Run failed" for r in s.results.values()) else 0


def _cmd_export(a: argparse.Namespace) -> int:
    from bcfee.reporting import write_working_papers

    out = write_working_papers(
        a.engagement, a.run_id, Path(a.out) if a.out else None, max_rows=a.max_rows
    )
    print(f"analytics workbook: {out}")
    return 0


def _cmd_summary(a: argparse.Namespace) -> int:
    from bcfee.reporting import write_summary_pdf

    out = write_summary_pdf(a.engagement, a.run_id, Path(a.out) if a.out else None)
    print(f"summary: {out}")
    return 0


def _cmd_demo(a: argparse.Namespace) -> int:
    """Generate a synthetic BC fee data set, load it, run every test and export the papers."""
    from bcfee.reporting import write_working_papers
    from bcfee.workflow import run_demo

    target = Path(a.engagement).expanduser().resolve()
    e, s = run_demo(target.parent, target.name, a.loans, a.seed, progress=print)
    print(f"run {s.run_id}: {s.by_status()}")
    print(f"analytics workbook: {write_working_papers(e, s.run_id)}")
    try:
        from bcfee.reporting import write_summary_pdf

        print(f"summary: {write_summary_pdf(e, s.run_id)}")
    except RuntimeError as exc:
        print(f"PDF skipped: {exc}")
    print(f"planted answers: {e.root.parent / (e.root.name + '-synthetic-book') / 'truth'}")
    print(f"next: python -m bcfee ui {e.root}")
    return 0


def _cmd_ui(a: argparse.Namespace) -> int:
    import subprocess

    app = Path(__file__).resolve().parent / "ui" / "app.py"
    cmd = [
        sys.executable, "-m", "streamlit", "run", str(app),
        "--server.port", str(a.port), "--server.address", "localhost",
        "--server.maxUploadSize", "4096", "--client.toolbarMode", "minimal",
        "--browser.gatherUsageStats", "false",
        "--",
    ]  # fmt: skip
    if a.engagement:
        cmd += ["--engagement", str(Path(a.engagement).resolve())]
    if a.workspace:
        cmd += ["--workspace", str(Path(a.workspace).expanduser().resolve())]
    return subprocess.call(cmd)


def _cmd_desktop(a: argparse.Namespace) -> int:
    import threading
    import webbrowser

    from bcfee import window
    from bcfee.api import app_url, running_app, serve
    from bcfee.workflow import default_workspace

    stop = threading.Event() if a.window else None

    def ready(url: str) -> None:
        # ASCII only: Windows consoles may not print the app's name. Under pythonw
        # (the one-click shortcut) there is no console and print does nothing.
        print(f"BC Fee Analytics desktop running at {url}  (Ctrl+C to stop)", flush=True)
        if a.window:
            if not window.open_app_window(url, on_close=stop.set if stop else None):
                webbrowser.open(url)  # no Edge or Chrome: an ordinary browser tab
        elif not a.no_browser:
            webbrowser.open(url)

    try:
        # The app window has no Stop button: the engine ends when the window is closed,
        # or when no page has called it for 10 minutes and nothing is running (an open
        # window calls every 30 s; a minimised one may be slowed to once a minute).
        serve(
            a.workspace, a.port, token=a.token, ready=ready,
            idle_exit=600 if a.window else None, stop=stop,
        )  # fmt: skip
    except OSError as exc:
        # Started twice (a second double-click): show the app that is already running.
        wanted = Path(a.workspace or default_workspace()).expanduser().resolve()
        running = running_app(a.port)
        if running is not None and Path(running[0]).resolve() == wanted:
            ready(app_url(a.port, running[1]))
            return 0
        msg = (
            f"Could not start on 127.0.0.1:{a.port}: {exc}\n"
            f"Another program uses that port. Try: --port {a.port + 1}"
        )
        window.message(msg) if a.window else print(msg)
        return 2
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="bcfee", description="Lekhāparīkṣā · BC Fee Analytics")
    sub = p.add_subparsers(dest="cmd", required=True)

    dct = sub.add_parser(
        "dictionary", help="report list/standard column dictionary"
    ).add_subparsers(dest="sub", required=True)
    b = dct.add_parser("build", help="rebuild dictionary.yaml from the workbook")
    b.add_argument("--workbook", required=True, help="A4A analytics program (or column names)")
    b.add_argument("--fraud", help="A4B fraud program, for its Columns Used")
    b.add_argument("--out", default=str(DEFAULT_PATH))
    b.set_defaults(fn=_cmd_dictionary_build)
    s = dct.add_parser("show", help="list reports, or one report's columns")
    s.add_argument("report", nargs="?")
    s.set_defaults(fn=_cmd_dictionary_show)

    cat = sub.add_parser("catalog", help="check catalog from the A4A / A4B programs")
    cb = cat.add_subparsers(dest="sub", required=True).add_parser(
        "build", help="write checks/a4a and checks/a4b specs from the program workbooks"
    )
    cb.add_argument("--workbook", required=True, help="A4A analytics program")
    cb.add_argument("--fraud", help="A4B fraud program")
    cb.add_argument("--out", help="checks folder (default: the repository's checks/)")
    cb.set_defaults(fn=_cmd_catalog_build)

    i = sub.add_parser("init", help="create an engagement folder")
    i.add_argument("engagement")
    i.set_defaults(fn=_cmd_init)

    g = sub.add_parser("ingest", help="load client files into Landing, Bronze and Silver")
    g.add_argument("engagement")
    g.add_argument("files", nargs="+")
    g.add_argument(
        "--as-on-date", required=True, help="period end the file covers (month end), YYYY-MM-DD"
    )
    g.add_argument("--report", help="report name or slug (else detected)")
    g.add_argument("--sheet")
    g.add_argument("--header-row", type=int)
    g.add_argument("--force", action="store_true", help="reload even if already loaded")
    g.set_defaults(fn=_cmd_ingest)

    r = sub.add_parser("standardise", help="rebuild Silver for a load after mapping edits")
    r.add_argument("engagement")
    r.add_argument("load_id")
    r.set_defaults(fn=_cmd_standardise)

    st = sub.add_parser("status", help="show current loads")
    st.add_argument("engagement")
    st.set_defaults(fn=_cmd_status)

    chk = sub.add_parser("check", help="BC fee tests (A4A analytics, A4B fraud)").add_subparsers(
        dest="sub", required=True
    )
    cl = chk.add_parser("list", help="list the check catalog")
    cl.add_argument("--sheet", action="append", choices=["a4a", "a4b"])
    cl.set_defaults(fn=_cmd_check_list)
    cr = chk.add_parser("run", help="run checks and write a Results run")
    cr.add_argument("engagement")
    cr.add_argument("--refs", help="comma-separated check refs (default: all)")
    cr.add_argument("--sheet", action="append", choices=["a4a", "a4b"])
    cr.add_argument("--period-start")
    cr.add_argument("--period-end")
    cr.set_defaults(fn=_cmd_check_run)

    ex = sub.add_parser(
        "export", help="write the analytics workbook (and exception CSVs) for a run"
    )
    ex.add_argument("engagement")
    ex.add_argument("--run-id", help="default: the newest run")
    ex.add_argument("--out", help="output .xlsx (default: exports/run_id=<id>/)")
    ex.add_argument("--max-rows", type=int, default=50_000, help="rows per tab")
    ex.set_defaults(fn=_cmd_export)

    dm = sub.add_parser("demo", help="try everything on a synthetic book (no client data)")
    dm.add_argument("engagement")
    dm.add_argument("--loans", type=int, default=2000, help="loans in the synthetic book")
    dm.add_argument("--seed", type=int, default=2027)
    dm.set_defaults(fn=_cmd_demo)

    sm = sub.add_parser("summary", help="write the PDF run summary")
    sm.add_argument("engagement")
    sm.add_argument("--run-id", help="default: the newest run")
    sm.add_argument("--out", help="output .pdf (default: exports/run_id=<id>/)")
    sm.set_defaults(fn=_cmd_summary)

    u = sub.add_parser("ui", help="open the dashboards (Streamlit, local only)")
    u.add_argument("engagement", nargs="?", help="open this engagement (optional)")
    u.add_argument(
        "--workspace", help="folder of engagements (default: ~/Lekha/bc-fee-engagements)"
    )
    u.add_argument("--port", type=int, default=8501)
    u.set_defaults(fn=_cmd_ui)

    dk = sub.add_parser("desktop", help="open the React desktop app (local engine + browser)")
    dk.add_argument(
        "--workspace", help="folder of engagements (default: ~/Lekha/bc-fee-engagements)"
    )
    dk.add_argument("--port", type=int, default=8512, help="0 picks a free port")
    dk.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    dk.add_argument(
        "--window",
        action="store_true",
        help="open in an app window (Edge or Chrome) and stop when it is closed",
    )
    dk.add_argument("--token", help=argparse.SUPPRESS)  # fixed token for `npm run dev`
    dk.set_defaults(fn=_cmd_desktop)
    return p


def main(argv: list[str] | None = None) -> int:
    a = build_parser().parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
