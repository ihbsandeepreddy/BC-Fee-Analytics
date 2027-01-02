"""Review log, run read-back and the Excel working papers."""

from __future__ import annotations

import json
import textwrap
from datetime import date

import openpyxl
import pytest

from bcfee import review
from bcfee.checks import run_checks
from bcfee.cli import main
from bcfee.intake import ingest_file
from bcfee.reporting import (
    by_fee,
    by_type,
    check_table,
    list_runs,
    load_run,
    sample_size,
    write_summary_pdf,
    write_working_papers,
)
from bcfee.schemas import Disposition
from bcfee.storage import Engagement
from bcfee.storage.parquet import LayerWriteError

from .conftest import PII_KEY, write_csv
from .test_checks_engine import _spec


@pytest.fixture
def ran(tmp_path):
    e = Engagement.create(tmp_path / "eng")
    f = write_csv(
        tmp_path / "Disbursement register.csv",
        ["Loan Account No,Loan Amount,Disb Date", "L1,100,01-07-2026", "L2,250,02-07-2026"],
    )
    ingest_file(e, f, date(2027, 3, 31), pii_key=PII_KEY)
    root = tmp_path / "checks"
    _spec(
        root, "T-01", fee_tests=["F1 MFI & BMS AUM fee"], risk="Fee on loans not given",
        source_row=5, group_code="T",
    ).write_text(
        textwrap.dedent(
            """\
            -- requires: disbursements
            -- severity High = actual > 200
            SELECT lan AS entity_id, disbursement_amount AS actual,
                   disbursement_amount AS amount_at_risk, 'above limit' AS reason,
                   'x' || lan AS note
            FROM silver_disbursements
            """
        )
    )  # fmt: skip
    _spec(root, "T-02", reports=("Complaints registers",), fee_tests=["All fees"],
          source_row=6).write_text("SELECT lan AS entity_id FROM silver_complaints\n")  # fmt: skip
    s = run_checks(e, sheets=("a4a",), catalog_root=root)
    return e, s, root


def test_run_manifest_and_listing(ran):
    e, s, _ = ran
    m = json.loads((s.results_dir / "run.json").read_text())
    assert m["run_id"] == s.run_id and m["period_end"] == "2027-03-31"
    assert [ld["report"] for ld in m["loads"]] == ["disbursements"]
    assert len(m["loads"][0]["sha256"]) == 64
    assert [r["run_id"] for r in list_runs(e)] == [s.run_id]


def test_dispositions_latest_wins_and_review_status(ran, monkeypatch):
    e, s, root = ran
    monkeypatch.setenv("BCFEE_CHECKS_DIR", str(root))
    run = load_run(e)
    assert set(run.exceptions.column("status").to_pylist()) == {"Open"}
    review.record(e, [("T-01", "L1")], Disposition.FOLLOW_UP, "AB", "ask client", s.run_id)
    review.record(e, [("T-01", "L1"), ("T-01", "L2")], Disposition.EXPLAINED, "AB", "agreed")
    with pytest.raises(ValueError):
        review.record(e, [("T-01", "L1")], "Not a status", "AB")
    with pytest.raises(ValueError):
        review.record(e, [("T-01", "L1")], Disposition.EXPLAINED, " ")
    latest = {r["entity_id"]: r["status"] for r in review.latest(e).to_pylist()}
    assert latest == {"L1": Disposition.EXPLAINED.value, "L2": Disposition.EXPLAINED.value}
    rows = {r["ref"]: r for r in check_table(load_run(e))}
    assert rows["T-01"]["status"] == "Reviewed" and rows["T-01"]["open"] == 0
    assert rows["T-01"]["high"] == 1 and rows["T-01"]["medium"] == 1
    assert rows["T-02"]["status"] == "Not run, data not received"


def _find(rows, first):
    return next(i for i, r in enumerate(rows) if r and r[0] == first)


def test_working_papers_workbook(ran, monkeypatch, tmp_path):
    """The analytics workbook in the Loans Analytics layout, with its CSV folder."""
    e, s, root = ran
    monkeypatch.setenv("BCFEE_CHECKS_DIR", str(root))
    review.record(e, [("T-01", "L2")], Disposition.MISSTATEMENT, "CD", "over limit")
    out = write_working_papers(e)
    assert out.parent == e.root / "exports" / f"run_id={s.run_id[:8]}"
    assert out.name.startswith("Analytics_Workbook_")
    wb = openpyxl.load_workbook(out, read_only=True)
    assert wb.sheetnames == [
        "How to use", "Summary", "MIS and Charts", "Month on month", "Basic Analytics",
            "Exception register",
            "Exception files",
        "BC fee schedule", "BC fee computation", "BC fee - each loan once",
        "Input reports", "High-risk samples",
        "High-risk customers", "Control totals",
        "Data profile",
        "Review and sign-off", "Configuration",
    ]  # fmt: skip
    rows = lambda name: list(wb[name].iter_rows(values_only=True))  # noqa: E731
    howto = rows("How to use")
    assert howto[0][0] == "How to use" and howto[4][1].startswith("AW-00")
    assert any(r and r[0] == "exception_register.csv" for r in howto)
    summ = rows("Summary")
    k = {
        r[0]: r[1]
        for r in summ
        if r
        and r[0]
        in ("Tests in scope", "Exceptions (records flagged, all tests)", "Open (not yet reviewed)")
    }
    assert k == {
        "Tests in scope": 2,
        "Exceptions (records flagged, all tests)": 2,
        "Open (not yet reviewed)": 1,
    }
    h = _find(summ, "Program · Type")
    assert summ[h + 1][:4] == ("Basic Analytics · T. Test", 2, 1, 1) and summ[h + 1][8] == "Open"
    f1 = next(r for r in summ if r and r[0] == "F1 MFI & BMS AUM fee")
    assert f1[1] == 1 and f1[3] == 2  # one test for F1 with two exceptions
    a4a = rows("Basic Analytics")
    head = a4a[_find(a4a, "Analytics Code")]
    assert head[:5] == ("Analytics Code", "Types of Analytics", "Intended for which BC Fee test",
                        "Risk", "Subheader")  # fmt: skip
    assert head[10:15] == ("Status", "Total population", "Exception Count", "Sample Size",
                           "Team Conclusion")  # fmt: skip
    t01 = next(r for r in a4a if r and r[0] == "T-01")
    assert t01[head.index("Status")] == "Run, exceptions to review"
    assert t01[head.index("Exception Count")] == 2 and t01[head.index("Open")] == 1
    assert t01[head.index("Sample Size")] == 2
    assert t01[head.index("Intended for which BC Fee test")] == "F1 MFI & BMS AUM fee"
    assert "Open file" in t01[head.index("Full list (CSV)")]
    t02 = next(r for r in a4a if r and r[0] == "T-02")
    assert t02[head.index("Team Conclusion")] == "Data not received; test not performed."
    reg = rows("Exception register")
    rh = reg[_find(reg, "S.No")]
    first = reg[_find(reg, "S.No") + 1]
    assert first[rh.index("Record key value")] == "L2" and first[rh.index("Severity")] == "High"
    assert first[rh.index("Disposition")] == "Misstatement"
    assert first[rh.index("What was found")].startswith("Above limit.")
    conf = rows("Configuration")
    assert any(r and r[0] == "Client" for r in conf)
    assert any(r and r[0] == "Threshold (₹)" for r in conf)
    ph = conf[_find(conf, "Program")]
    assert ph[:3] == ("Program", "Type of Analytics", "Analytics Code")
    assert "Value used in this run" in ph
    totals = rows("Control totals")
    assert any(len(r) > 4 and r[1] == "Disbursement register" and r[4] == 2 for r in totals)
    csv_dir = out.with_name(out.stem + "_csv")
    assert sorted(p.name for p in csv_dir.iterdir()) == [
        "1 By report", "exception_register.csv", "lan_wise_exceptions.csv",
    ]  # fmt: skip
    import csv as _csv

    with (csv_dir / "lan_wise_exceptions.csv").open(encoding="utf-8-sig") as fh:
        lanw = list(_csv.DictReader(fh))
    assert {r["LAN"] for r in lanw} == {"L1", "L2"} and "Risk score" in lanw[0]

    one = csv_dir / "1 By report" / "Disbursement register - tests on this report only.csv"
    with one.open(encoding="utf-8-sig") as fh:
        recs = list(_csv.DictReader(fh))
    assert len(recs) == 2 and {r["Test details"] for r in recs} == {"note: xL1", "note: xL2"}
    assert {r["LAN"] for r in recs} == {"L1", "L2"} and recs[0]["Source row"]
    with pytest.raises(LayerWriteError):
        write_working_papers(e, out=out)
    capped = write_working_papers(e, out=tmp_path / "capped.xlsx", max_rows=1)
    reg = list(
        openpyxl.load_workbook(capped, read_only=True)["Exception register"].iter_rows(
            values_only=True
        )
    )
    assert any(r and str(r[0]).startswith("Showing 1 of 2 rows") for r in reg)
    with (tmp_path / "capped_csv" / "exception_register.csv").open(encoding="utf-8-sig") as fh:
        assert len(fh.read().strip().splitlines()) == 3  # header + every row


def test_cli_export(ran, monkeypatch, capsys):
    e, _, root = ran
    monkeypatch.setenv("BCFEE_CHECKS_DIR", str(root))
    assert main(["export", str(e.root)]) == 0
    assert "Analytics_Workbook_" in capsys.readouterr().out


def test_sample_size_rule():
    assert [sample_size(n) for n in (None, 0, 1, 25, 26, 250, 251, 10_000)] == [
        None, 0, 1, 25, 25, 25, 40, 40,
    ]  # fmt: skip


def test_summary_by_type_and_fee(ran, monkeypatch):
    e, s, root = ran
    monkeypatch.setenv("BCFEE_CHECKS_DIR", str(root))
    (t,) = by_type(load_run(e))
    assert (t["tests"], t["run"], t["no_data"], t["exceptions"], t["open"]) == (2, 1, 1, 2, 2)
    assert t["status"] == "Open" and t["not_run"] == "T-02"
    fees = {f["fee_code"]: f for f in by_fee(load_run(e))}
    assert list(fees) == [f"F{i}" for i in range(1, 10)]
    assert fees["F1"]["tests_list"] == "T-01"  # "All fees" tests are not counted per stream
    assert fees["F2"]["tests"] == 0 and fees["F2"]["status"] == "Open"
    assert fees["F1"]["recomputed"] is None  # no catalog connection given
    review.record(e, [("T-01", "L1"), ("T-01", "L2")], Disposition.EXPLAINED, "AB", "ok")
    (t,) = by_type(load_run(e))
    assert t["open"] == 0 and t["status"] == "Open"  # T-02 still not run
    assert {f["fee_code"]: f for f in by_fee(load_run(e))}["F1"]["status"] == "Done"


def test_summary_pdf(ran, monkeypatch, capsys):
    pytest.importorskip("reportlab")
    e, s, root = ran
    monkeypatch.setenv("BCFEE_CHECKS_DIR", str(root))
    out = write_summary_pdf(e)
    assert out.parent == e.root / "exports" / f"run_id={s.run_id[:8]}"
    assert out.read_bytes()[:5] == b"%PDF-" and out.stat().st_size > 2000
    with pytest.raises(LayerWriteError):
        write_summary_pdf(e, out=out)
    assert main(["summary", str(e.root)]) == 0
    assert "summary_" in capsys.readouterr().out


def test_the_data_profile_of_a_file_is_kept(ran):
    """The second export reads the profile made by the first, with the same figures."""
    from bcfee.reporting import insights, portfolio

    e = ran[0] if isinstance(ran, tuple) else ran
    con = portfolio.connect(e)
    try:
        first = insights.data_profile(e, con)
        kept = sorted((e.root / "cache").glob("profile-*.json"))
        assert kept and not list((e.root / "cache").glob("*.tmp"))
        made = [p.stat().st_mtime_ns for p in kept]
        again = insights.data_profile(e, con)
        assert [p.stat().st_mtime_ns for p in kept] == made
        kept[0].write_text("not json")  # a damaged one is made again
        third = insights.data_profile(e, con)
    finally:
        con.close()
    for other in (again, third):
        assert other.astype(str).values.tolist() == first.astype(str).values.tolist()


def test_a_table_made_at_once_is_the_one_made_cell_by_cell(tmp_path):
    """The fee computation's rows are written by DuckDB: same sheet and CSV as row by row."""
    import duckdb
    import pandas as pd
    from openpyxl import Workbook

    from bcfee.reporting import workbook as w

    cols = [w.Col("M", "m", "date"), w.Col("T", "t"), w.Col("N", "n", "int"),
            w.Col("A", "a", "amount"), w.Col("F", "f", "amount")]  # fmt: skip
    df = pd.DataFrame(
        {
            "m": pd.to_datetime([date(2026, 10, 31)] * 5),
            "t": ['a, "b" <c> & d ', None, "#N/A", "=1+1", "x\ny"],
            "n": [1, 2, 3, 4, 5],
            "a": [1.25, None, -3.0, 123456789.01, 0.1],
            "f": [1.0, 2.0, 3.0, 4.0, 5.0],
        }
    )
    formulas = {"f": "=ROUND(D{r}*2,2)"}
    ctx = w.Ctx("E", "P", "F", "", "r" * 9, "now", None, tmp_path, "x", 4)
    got = []
    for way in ("at once", "by cell"):
        wb = Workbook(write_only=True)
        w._STYLES.clear()
        s = w.Sheet(wb, "T", "R", "o", cols, ctx)
        out = w._CsvOut(tmp_path / f"{way}.csv", cols)
        if way == "at once":
            with duckdb.connect() as con:
                s.table(con, df, out, ctx.cap, formulas)
        else:
            for rec in df.to_dict("records"):
                rec = {k: w._clean(v) for k, v in rec.items()}
                out.write(rec)
                if out.rows <= ctx.cap:
                    s.values([rec[c.key] for c in cols], formulas=formulas)
        out.close()
        s.append([w._cell(s.ws, "after")])
        s.filter()
        wb.save(tmp_path / f"{way}.xlsx")
        ws = openpyxl.load_workbook(tmp_path / f"{way}.xlsx").active
        cells = [[(c.value, c.number_format, c.data_type) for c in r] for r in ws.iter_rows()]
        got.append((cells, ws.auto_filter.ref, (tmp_path / f"{way}.csv").read_bytes(), out.rows))
    assert got[0] == got[1]
    assert got[0][3] == 5 and got[0][0][-1][0][0] == "after"
