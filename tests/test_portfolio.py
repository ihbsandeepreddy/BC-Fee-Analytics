"""Portfolio and fee queries, and the analytics workbook, on the synthetic demo book."""

from __future__ import annotations

import csv
from datetime import date

import openpyxl
import pandas as pd
import pytest

from bcfee.reporting import load_run, write_working_papers
from bcfee.reporting import portfolio as pf


@pytest.fixture(scope="module")
def book(tmp_path_factory):
    """The demo engagement: a synthetic BC book of 1,000 loans run through all 155 tests."""
    from bcfee import workflow

    e, s = workflow.run_demo(tmp_path_factory.mktemp("ws"), "demo", loans=1000, seed=12)
    return e, s


def test_portfolio_queries(book):
    e, _ = book
    con = pf.connect(e)
    months = pf.months(con)
    assert months[0] == date(2026, 3, 31) and months[-1] == date(2027, 3, 31)
    aum = pf.aum_trend(con)
    # XYZ is the planted product code that DCI-03 reports
    assert set(aum["product"]) == {"MFI", "BMS", "BSS", "OTHER", "XYZ"}
    assert (aum.avg_std_aum > 0).all()
    dpd = pf.dpd_mix(con)
    mar = dpd[dpd.month == pd.Timestamp("2027-03-31")]
    assert "Current" in set(mar.bucket) and abs(mar.share_pct.sum() - 100) < 1e-9
    npa = pf.npa_trend(con)
    assert npa.npa_pct.between(0, 100).all()
    fees = pf.fee_comparison(con)
    assert set(fees.fee_code) == {f"F{i}" for i in range(1, 10)}
    summ = pf.fee_summary(con).set_index("fee_code")
    # the planted ledger over-books F1 by 80,000 (Sep) and F2 by 30,000 (Nov)
    assert round(summ.loc["F1", "difference"]) == 80000
    assert round(summ.loc["F2", "difference"]) == 30000
    assert round(summ.loc["F3", "difference"]) == 0
    col = pf.collections_90(con)
    assert {"BFIL", "BANK_AGENCY"} <= set(col.collected_by)
    comp = pf.complaint_rate(con)
    assert len(comp) >= 3 and (comp.customers > 0).all()
    lan = pf.loan_dimensions(con).lan.iloc[0]
    assert pf.loan_profile(con, lan)["lan"] == lan
    assert len(pf.loan_history(con, lan)) >= 1
    assert "receipt_id" in pf.loan_receipts(con, lan).columns
    rd = pf.readiness(e).set_index("slug")
    assert rd.received.all() and rd.loc["portfolio", "tapes"] == 1
    exc = pf.exceptions_frame(con, load_run(e).exceptions)
    assert {"product", "branch", "agent", "employee"} <= set(exc.columns)
    assert exc.branch.notna().any() and exc.agent.notna().any() and exc.employee.notna().any()
    con.close()


def test_workbook_on_the_demo_book(book):
    """Every sheet, chart and CSV list of the analytics workbook on a full run."""
    e, s = book
    out = write_working_papers(e, s.run_id)
    wb = openpyxl.load_workbook(out)
    assert wb.sheetnames[:6] == [
        "How to use", "Summary", "MIS and Charts", "Month on month", "Basic Analytics",
        "Fraud Risk Analytics",
    ]  # fmt: skip
    assert len(wb["MIS and Charts"]._charts) >= 14
    assert len(wb["Summary"]._charts) == 2
    a4a = [r for r in wb["Basic Analytics"].iter_rows(values_only=True) if r and r[0]]
    a4b = [r for r in wb["Fraud Risk Analytics"].iter_rows(values_only=True) if r and r[0]]
    codes = [r[0] for r in a4a + a4b if "-" in str(r[0]) and str(r[0])[:3].isalpha()]
    assert len(codes) == 155
    csv_dir = out.with_name(out.stem + "_csv")
    with (csv_dir / "exception_register.csv").open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == len(load_run(e, s.run_id).exceptions)
    assert "lan_wise_exceptions.csv" in {p.name for p in csv_dir.iterdir()}
    # Exception files: one-report tests by report, duplicates and reconciliations split.
    dups = sorted(p.name for p in (csv_dir / "3 Duplicates").iterdir())
    assert dups and all(n.startswith("DCI-02 Duplicates - ") for n in dups)
    recos = sorted(p.name for p in (csv_dir / "4 Reconciliations").iterdir())
    assert recos and all(n.startswith("CRC-01.") for n in recos)
    by_rep = list((csv_dir / "1 By report").iterdir())
    assert by_rep
    for f in by_rep + list((csv_dir / "2 By test").iterdir()):
        with f.open(encoding="utf-8-sig") as fh:
            head = next(csv.reader(fh))
        assert head[0] == "Analytics Code" and "Customer name" in head, f.name
        assert not [h for h in head if h.endswith("_1")], f.name  # no clashing columns
    with sorted(by_rep)[0].open(encoding="utf-8-sig") as fh:
        first = next(csv.DictReader(fh))
    assert first["Source row"] and first["Customer ID"]
    totals = [r for r in wb["Control totals"].iter_rows(values_only=True) if r and r[0] == "1"]
    assert totals and totals[-1][6] is not None  # agreed to the CT file
    fees = [r for r in wb["BC fee schedule"].iter_rows(values_only=True) if r and r[0] == "F1"]
    assert round(fees[0][9]) == 80000  # the planted F1 over-booking
    samp = list(wb["High-risk samples"].iter_rows(values_only=True))
    sh = samp[[i for i, r in enumerate(samp) if r and r[0] == "S.No"][0]]
    picked = [r for r in samp if r and isinstance(r[0], int)]
    assert len(picked) >= 25 and sh[1] == "Basis of selection"
    codes = {c.strip() for r in picked for c in str(r[sh.index("Analytics Codes")]).split(",")}
    from bcfee.reporting import insights

    con = pf.connect(e)
    insights.install_profiles(con)
    insights.install_exceptions(con, load_run(e, s.run_id).exceptions)
    q = "SELECT DISTINCT check_ref FROM _x WHERE lan_key IS NOT NULL"
    flagged = {r[0] for r in con.execute(q).fetchall()}
    con.close()
    assert {f for f in flagged if not f.startswith(("DCI-", "CRC-"))} <= codes
    assert any(str(r[1]).startswith("Covers") for r in picked) and codes
    cust = [
        r
        for r in wb["High-risk customers"].iter_rows(values_only=True)
        if r and isinstance(r[0], int)
    ]
    assert len(cust) >= 25
    assert wb["Summary"].protection.sheet  # locked with the settings password
    comp = wb["BC fee computation"]
    head = [r for r in comp.iter_rows(values_only=True) if r and r[0] == "Month"][0]
    assert head[8] == "Average Standard AUM (ANR)" and head[18] == "Total BC fee"
    body = [r for r in comp.iter_rows(values_only=False) if r[0].value and r[1].value in ("MFI",)]
    assert body and str(body[0][8].value).startswith("=ROUND(AVERAGE(")
    with (csv_dir / "bc_fee_computation.csv").open(encoding="utf-8-sig") as fh:
        tr = list(csv.DictReader(fh))
    every = pf.fee_by_tranche(pf.connect(e))
    in_period = every[every["month"].astype(str) >= "2026-04-01"]
    assert len(tr) == len(in_period) and min(r["Month"] for r in tr) >= "2026-04-01"
