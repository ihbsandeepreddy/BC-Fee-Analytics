"""Tests that compare the Portfolio file of two or three months (synthetic values only)."""

import csv
from datetime import date

import pyarrow.parquet as pq
import pytest
from openpyxl import load_workbook

from bcfee.api import Service
from bcfee.checks import run_checks
from bcfee.checks import sql as sqlkit
from bcfee.intake.pipeline import ingest_file
from bcfee.schemas import CheckStatus
from tests.test_api import _wait
from tests.test_client_columns import ROW

MONTHS = [date(2026, 8, 31), date(2026, 9, 30), date(2026, 10, 31)]
LOAN_TESTS = ["RFR-05", "RFR-06", "RFR-07", "RFR-08", "RFR-09", "RFR-10", "ATC-15", "ATC-16",
              "ATC-17", "DCI-08", "DCI-09", "DTL-08", "DTL-09", "INT-05", "NPA-13", "NPA-14",
              "NPA-15", "NPA-16", "NPA-17", "DBR-10", "DBR-11"]  # fmt: skip
TRENDS = [f"CTT-{n:02d}" for n in range(5, 14)]


def _row(i: int, lan: str, **changes) -> dict:
    """Loan ``lan`` in month ``i``, repaying as it should unless ``changes`` say otherwise."""
    own = {
        "AgreementNo": lan, "CustomerID": "C" + lan, "BusinessDate": str(MONTHS[i]),
        "BranchID": "B1", "DISBURSEDAMOUNT": "50000", "SANCTIONAMOUNT": "50000",
        "Total POS": str(40000 - 2000 * i), "Principal Paid": str(10000 + 2000 * i),
        "Interest Paid": str(3000 + 700 * i), "BALANCE_TENURE": str(20 - i), "DPD": "0",
        "ORIGINAL_TENURE": "24", "EMI_FREQUENCY": "M", "AccountingIRR": "24", "DrsPOS": "0",
        "DrsInt": "0", "MaxDPD": "100", "Type_New": "Advances", "NPATaggingDate": "",
    }  # fmt: skip
    return {**ROW, **own, **changes}


def _book() -> list[list[dict]]:
    book: list[list[dict]] = [[], [], []]

    def loan(lan: str, *by_month: dict | None, **always) -> None:
        for i, own in enumerate(by_month or ({}, {}, {})):
            if own is not None:
                book[i].append(_row(i, lan, **{**always, **own}))

    for n in range(30):
        loan(f"OK{n:02d}")
    npa = {"DPD": "120", "DrsPOS": "8000", "DrsInt": "900", "NPATaggingDate": "2026-08-02"}
    gone, new = {"DisbursalDate": "2026-10-05 00:00:00"}, {}
    loan("GONE", {}, npa, None)
    loan("CANCEL", None, {"DisbursalDate": "2026-09-28 00:00:00"}, None)
    loan("LATE", None, None, {})
    loan("BACK", {}, None, {})
    loan("REVIVED", {}, {"Type_New": "Writeoff_Sep26"}, {})
    loan("EARLYWO", {}, {}, {"Type_New": "Writeoff_Oct26"})
    loan("RECOVER", {}, {}, {"Total POS": "30000"}, Type_New="Writeoff_Mar26", DPD="400")
    loan("POSUP", {}, {}, {"Total POS": "45000"})
    loan("NOCASH", {}, {}, {"Total POS": "20000"})
    loan("REVERSED", {}, {}, {"Principal Paid": "9000", "Total POS": "41000"})
    loan("MOVED", {}, {}, {"CustomerID": "CX", "SANCTIONAMOUNT": "60000"})
    loan("RESCHED", {}, {}, {"MATURITY_DATE": "2029-05-04 00:00:00", "BALANCE_TENURE": "30"})
    slow = {"EMI_FREQUENCY": "W"}  # one instalment less after a month of weekly ones
    loan("SLOW", {**slow, "BALANCE_TENURE": "40"}, {**slow, "BALANCE_TENURE": "36"},
         {**slow, "BALANCE_TENURE": "35"})  # fmt: skip
    loan("RATE", {}, {}, {"AccountingIRR": "26"})
    loan("INTEREST", {}, {}, {"Interest Paid": "9000"})
    same = {"Total POS": "38000", "Principal Paid": "12000", "Interest Paid": "3700"}
    loan("CURED", {}, {**npa, **same}, {**same, "DPD": "10", "DrsPOS": "3000"})
    loan("QEND", {"DPD": "95"}, {"DPD": "5"}, {"DPD": "100"})
    loan("MAXDPD", {}, {}, {"MaxDPD": "10"})
    loan("OLDLOAN", {}, {"DPD": "45"}, None, CustomerID="CEG")
    loan("NEWLOAN", None, None, gone, CustomerID="CEG")
    loan("STACK1", None, None, gone, CustomerID="CST")
    loan("STACK2", None, None, gone, CustomerID="CST")
    loan("POOL", None, new, {}, Type_New="ARC_Mar26")
    loan("POOL2", None, None, {}, Type_New="ARC_Mar26")
    loan("BR", {}, {}, {"BranchName": "Beta"}, BranchID="B2")
    return book


@pytest.fixture(scope="module")
def loaded(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("mom")
    svc = Service(tmp / "ws")
    svc.create("eng")
    e = svc.eng("eng")
    for m, rows in zip(MONTHS, _book(), strict=True):
        f = tmp / f"P{m:%b}.txt"
        f.write_text("\n".join("|".join(r) for r in [list(ROW), *(r.values() for r in rows)]))
        ingest_file(e, f, m, report="portfolio", pii_key=b"k")
        if m == MONTHS[0]:
            one = run_checks(e, [*LOAN_TESTS, *TRENDS])
    status = {
        "ADVANCES": "LIVE", "WRITEOFF_SEP26": "WRITTEN_OFF", "WRITEOFF_OCT26": "WRITTEN_OFF",
        "WRITEOFF_MAR26": "WRITTEN_OFF", "ARC_MAR26": "SOLD",
    }  # fmt: skip
    maps = {"portfolio.book_status": status, "portfolio.product_type": {"RLMS": "MFI"}}
    svc.save_categories("eng", {"maps": maps})
    return svc, e, one, run_checks(e, [*LOAN_TESTS, *TRENDS])


def test_one_month_is_not_compared(loaded):
    one = loaded[2].results
    for ref in [*LOAN_TESTS, *TRENDS]:
        if ref == "CTT-06":  # reads the disbursement dates of a single file
            assert one[ref].status is not CheckStatus.NOT_RUN
            continue
        assert one[ref].status is CheckStatus.NOT_RUN, ref
        assert "months; 1 loaded" in one[ref].message or "product_type" in one[ref].message


def test_each_change_is_found(loaded):
    got = loaded[3]
    failed = {r: x.message for r, x in got.results.items() if x.status is not CheckStatus.EXCEPTIONS
              and x.status is not CheckStatus.NO_EXCEPTIONS}  # fmt: skip
    assert not failed
    expected = {
        "RFR-05": {"GONE", "CANCEL", "BACK", "OLDLOAN"},
        "RFR-06": {"LATE"},
        "RFR-07": {"BACK"},
        "RFR-08": {"REVIVED", "EARLYWO"},
        "RFR-10": {"RECOVER"},
        "ATC-15": {"POSUP", "REVERSED"},
        "ATC-16": {"NOCASH"},
        "ATC-17": {"REVERSED"},
        "DCI-08": {"MOVED"},
        "DCI-09": {"B2|2026-10-31"},
        "DTL-08": {"RESCHED"},
        "DTL-09": {"RESCHED", "SLOW"},
        "INT-05": {"RATE", "INTEREST"},
        "NPA-14": {"CURED"},
        "NPA-15": {"CURED"},
        "NPA-16": {"QEND"},
        "NPA-17": {"MAXDPD"},
        "DBR-10": {"OLDLOAN"},
        "DBR-11": {"CST|2026-10-31"},
        "CTT-13": {"2026-10-31|ARC_Mar26"},
    }
    for ref, ids in expected.items():
        assert ids <= got.flagged(ref), (ref, got.flagged(ref))
        assert not {x for x in got.flagged(ref) if x.startswith("OK")}, ref
    for ref in ("RFR-06", "RFR-07", "ATC-15", "ATC-17", "DCI-08", "NPA-17", "DBR-10", "DBR-11"):
        assert got.flagged(ref) == expected[ref], ref
    assert "CURED" in got.flagged("NPA-13")


def test_kept_files_give_the_same_result(loaded, monkeypatch):
    svc, e, _, plain = loaded
    monkeypatch.setattr(sqlkit, "KEEP_ROWS", 1)
    monkeypatch.setattr(sqlkit, "PART_ROWS", 20)  # several parts, put together again
    before = svc.moves("eng")
    kept = run_checks(e, [*LOAN_TESTS, *TRENDS], write=False)
    assert (e.root / "cache").is_dir() and not list((e.root / ".tmp").glob("months-*"))
    assert svc.moves("eng") == before
    for ref in plain.results:
        assert kept.flagged(ref) == plain.flagged(ref), ref


def test_a_very_long_list_is_counted_in_full(loaded, monkeypatch):
    from bcfee.checks import engine

    _, e, _, plain = loaded
    whole = plain.results["RFR-05"]
    assert whole.exception_count == whole.exceptions.num_rows == 4
    monkeypatch.setattr(engine, "LIST_ROWS", 2)
    part = run_checks(e, ["RFR-05"], write=False).results["RFR-05"]
    assert part.exceptions.num_rows == 2 and part.exception_count == 4
    assert part.amount == sum(whole.exceptions.column("amount_at_risk").to_pylist())
    assert part.message.startswith("4 exceptions found. The list keeps the 2 ")


def test_the_tables_add_up_on_screen_and_in_the_workbook(loaded):
    svc, e, _, run = loaded
    out = svc.moves("eng")
    assert len(out["months"]) == 3
    t = {x["key"]: x for x in out["tables"]}
    assert set(t) == {"aum", "disbursed", "npa_product", "npa_state", "buckets", "collected",
                      "loans", "fee", "slabs", "pools"}  # fmt: skip
    for x in t.values():
        assert all(len(r) == len(x["cols"]) for r in x["rows"])
    num = lambda r: [float(v or 0) for v in r]  # noqa: E731
    for r in t["aum"]["rows"]:
        v = num(r[2:9])
        assert sum(v[:-1]) == pytest.approx(v[-1])
    for r in t["fee"]["rows"]:
        v = num(r[2:8])
        assert sum(v[:-1]) == pytest.approx(v[-1])
    for r in t["loans"]["rows"]:
        opening, new, left, back, appeared, missing, closing = num(r[1:])
        assert opening + new - left + back + appeared - missing == closing
    # One month's closing balance is the next one's opening balance.
    assert float(t["aum"]["rows"][0][2]) == float(t["aum"]["rows"][1][8])

    res = svc.export("eng", {"kind": "xlsx", "run_id": run.run_id})
    if "job" in res:
        _wait(svc, res["job"])
    book = next((e.root / "exports").rglob("Analytics_Workbook*.xlsx"))
    text = [str(v) for r in load_workbook(book, read_only=True)["Month on month"].iter_rows(
        values_only=True) for v in r if v]  # fmt: skip
    assert {"STANDARD AUM", "WHY THE BC FEE MOVED", "Oct 2026"} <= set(text)
    lst = next((e.root / "exports").rglob("month_on_month_branches.csv"))
    with lst.open(encoding="utf-8-sig") as fh:
        assert {"B1", "B2"} <= {r["Branch"] for r in csv.DictReader(fh)}


@pytest.mark.parametrize("kept", [False, True])
def test_balance_tenure_that_counts_instalments_gone_by(tmp_path, monkeypatch, kept):
    """Some Bank files count up: a normal loan then rises every month and is not flagged."""
    if kept:  # a large book, whose comparison is kept as a file
        monkeypatch.setattr(sqlkit, "KEEP_ROWS", 1)
    svc = Service(tmp_path / "ws")
    svc.create("eng")
    e = svc.eng("eng")
    # Disbursed 4 May 2026, weekly: 17 weeks by end August and 21 by end September.
    sep = {f"OK{n:02d}": n % 2 + 21 for n in range(20)} | {"SAME": 17, "DOWN": 12, "ZERO": 0}
    aug = dict.fromkeys(sep, 17) | {"ZERO": 0}
    for i, counts in enumerate((aug, sep)):
        weekly = {"EMI_FREQUENCY": "W", "ORIGINAL_TENURE": "104"}
        rows = [_row(i, lan, **weekly, BALANCE_TENURE=str(n)) for lan, n in counts.items()]
        f = tmp_path / f"P{i}.txt"
        f.write_text("\n".join("|".join(r) for r in [list(ROW), *(r.values() for r in rows)]))
        ingest_file(e, f, MONTHS[i], report="portfolio", pii_key=b"k")
    run = run_checks(e, ["DTL-05", "DTL-09"])
    found = pq.read_table(run.results_dir / "exceptions.parquet").to_pylist()
    moved = {x["entity_id"]: x for x in found if x["check_ref"] == "DTL-09"}
    assert {k: x["severity"] for k, x in moved.items()} == {
        "SAME": "Low", "DOWN": "High", "ZERO": "Low"}  # fmt: skip
    assert "gone by went down" in moved["DOWN"]["details"]
    other = [x["entity_id"] for x in found if x["check_ref"] == "DTL-05"]
    assert not [x for x in other if "zero before maturity" in x]
    assert [x for x in other if "is zero although it goes up" in x]
    wrong = [x for x in found if "already gone by" in x["entity_id"]]
    assert [(x["severity"], x["check_ref"]) for x in wrong] == [("High", "DTL-05")] * 2
    assert [float(x["actual"]) for x in wrong] == [22, 22]
