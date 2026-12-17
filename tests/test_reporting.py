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


def test_working_papers_workbook(ran, monkeypatch, tmp_path):
    e, s, root = ran
    monkeypatch.setenv("BCFEE_CHECKS_DIR", str(root))
    review.record(e, [("T-01", "L2")], Disposition.MISSTATEMENT, "CD", "over limit")
    out = write_working_papers(e)
    assert out.parent == e.root / "exports" / f"run_id={s.run_id}"
    wb = openpyxl.load_workbook(out, read_only=True)
    # no portfolio loaded: no fee recompute tab
    assert wb.sheetnames == ["Run", "Summary", "A4A", "Exception Log", "T-01"]
    summ = list(wb["Summary"].iter_rows(values_only=True))
    assert summ[4][:3] == ("Program", "Type of Analytics", "Tests")
    assert summ[5][:4] == ("A4A", "T. Test", 2, 1) and summ[5][9] == "Open"
    f1 = next(r for r in summ if r and r[0] == "F1")
    assert f1[2] == 1 and f1[4] == 2  # one test for F1 with two exceptions
    a4a = list(wb["A4A"].iter_rows(values_only=True))
    head = a4a[0]
    assert head[:5] == ("Analytics Code", "Types of Analytics", "Intended for which BC Fee test",
                        "Risk", "Subheader")  # fmt: skip
    assert head[10:15] == ("Status", "Total population", "Exception Count", "Sample Size",
                           "Team Conclusion")  # fmt: skip
    t01 = next(r for r in a4a if r[0] == "T-01")
    assert t01[head.index("Status")] == "Run, exceptions to review"
    assert t01[head.index("Exception Count")] == 2 and t01[head.index("Open")] == 1
    assert t01[head.index("Sample Size")] == 2
    assert t01[head.index("Intended for which BC Fee test")] == "F1 MFI & BMS AUM fee"
    t02 = next(r for r in a4a if r[0] == "T-02")
    assert t02[head.index("Team Conclusion")] == "Data not received; test not performed."
    log = list(wb["Exception Log"].iter_rows(values_only=True))
    assert log[1][2] == "L2" and log[1][log[0].index("Disposition")] == "Misstatement"
    tab = list(wb["T-01"].iter_rows(values_only=True))
    assert "note" in tab[1] and "reason" in tab[1]
    run_sheet = list(wb["Run"].iter_rows(values_only=True))
    assert any(r and r[0] == "disbursements" for r in run_sheet)
    with pytest.raises(LayerWriteError):
        write_working_papers(e, out=out)
    capped = write_working_papers(e, out=tmp_path / "capped.xlsx", max_rows=1)
    log = list(
        openpyxl.load_workbook(capped, read_only=True)["Exception Log"].iter_rows(values_only=True)
    )
    assert "First 1 of 2 rows" in log[1][0]


def test_cli_export(ran, monkeypatch, capsys):
    e, _, root = ran
    monkeypatch.setenv("BCFEE_CHECKS_DIR", str(root))
    assert main(["export", str(e.root)]) == 0
    assert "working_papers_" in capsys.readouterr().out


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
    assert out.parent == e.root / "exports" / f"run_id={s.run_id}"
    assert out.read_bytes()[:5] == b"%PDF-" and out.stat().st_size > 2000
    with pytest.raises(LayerWriteError):
        write_summary_pdf(e, out=out)
    assert main(["summary", str(e.root)]) == 0
    assert "summary_" in capsys.readouterr().out
