"""Tests the Portfolio file answers without the disbursement register (synthetic values)."""

import csv

import pytest
from openpyxl import load_workbook

from bcfee.api import Service
from bcfee.checks import run_checks
from bcfee.intake.pipeline import ingest_file
from bcfee.reporting.portfolio import connect
from bcfee.reporting.results import check_table, load_run
from bcfee.schemas import CheckStatus
from tests.test_month_on_month import MONTHS, _row


@pytest.fixture(scope="module")
def eng(tmp_path_factory):
    """Six branches with 40 loans each of one month. In five the 90+ loans rise from 2 to 4;
    in B0 they fall from 8 to 2. Branch B9 does the same as B0 but lent in another month."""
    tmp = tmp_path_factory.mktemp("vintage")
    s = Service(tmp / "ws")
    s.create("eng")
    e = s.eng("eng")
    one = None
    for i in (1, 2):
        rows = []
        for b in ("B0", "B1", "B2", "B3", "B4", "B5", "B9"):
            bad = {1: 8, 2: 2}[i] if b in ("B0", "B9") else 2 * i
            own = {"BranchID": b, "Type_New": "Advances", "BussinessVertical": "SMPT",
                   "DisbursalDate": "2025-11-10 00:00:00"}  # fmt: skip
            if b == "B9":
                own["DisbursalDate"] = "2025-12-10 00:00:00"
            rows += [_row(i, f"{b}-{n}", DPD="120" if n < bad else "0", **own) for n in range(40)]
        f = tmp / f"P{i}.csv"
        with f.open("w", newline="") as fh:
            w = csv.DictWriter(fh, list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        ingest_file(e, f, MONTHS[i], report="portfolio")
        s.save_categories("eng", {"maps": {"portfolio.product_type": {"SMPT": "MFI"}}})
        one = one or run_checks(e, ["NPA-04"])
    return s, e, one


def test_vintage_runs_on_the_portfolio_file_alone(eng):
    s, e, one = eng
    assert one.results["NPA-04"].status is CheckStatus.NOT_RUN  # one month: nothing to compare
    assert "2 months; 1 loaded" in one.results["NPA-04"].message
    run = run_checks(e, ["NPA-04"])
    r = run.results["NPA-04"]
    assert r.status is CheckStatus.EXCEPTIONS and r.exception_count == 1
    assert "Disbursement" not in (r.message or "")
    con = connect(e)
    try:
        assert con.execute("SELECT count(*) FROM silver_disbursements").fetchall() == [(0,)]
    finally:
        con.close()
    data = load_run(e, run.run_id)
    assert [x.split("|")[1] for x in data.exceptions.column("entity_id").to_pylist()] == ["B0"]
    used = {x["ref"]: x["reports"] for x in check_table(data)}
    assert used["NPA-04"] == "1. Portfolio file, 3. Disbursement register (if loaded)"

    s.export("eng", {"kind": "xlsx", "run_id": run.run_id})
    book = load_workbook(next(e.root.glob("exports/**/*.xlsx")), read_only=True)
    text = [str(c) for ws in book for row in ws.iter_rows(values_only=True) for c in row if c]
    assert any("no Disbursement register is loaded" in t for t in text)


def test_the_fee_tests_need_only_the_booked_fee_and_the_portfolio(eng, tmp_path):
    _, e, _ = eng
    refs = ["ATC-02", "ATC-09", "CTT-02"]
    before = run_checks(e, refs).results
    waits = {k: r.message for k, r in before.items() if r.status is CheckStatus.NOT_RUN}
    assert set(waits) == {"ATC-02", "CTT-02"}  # ATC-09 looks at the loans already
    assert not any("isbursement" in m for m in waits.values())
    f = tmp_path / "GL.csv"
    f.write_text(
        "ENTRY_ID,FEE_MONTH,FEE_CODE,ENTRY_TYPE,ENTRY_DATE,FEE_AMOUNT\n"
        "A1,30-09-2026,F1,INVOICE,05-10-2026,9000000\n"
        "A2,31-10-2026,F1,INVOICE,05-11-2026,5000\n"
    )
    ingest_file(e, f, MONTHS[2], report="fee_ledger")
    after = run_checks(e, refs).results
    assert all(r.status in (CheckStatus.EXCEPTIONS, CheckStatus.NO_EXCEPTIONS)
               for r in after.values()), after  # fmt: skip
    assert after["ATC-02"].exception_count == 1 and after["CTT-02"].exception_count == 1
