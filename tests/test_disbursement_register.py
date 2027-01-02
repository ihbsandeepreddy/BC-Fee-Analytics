"""The Disbursement register as the client sends it: every heading, and the tests on it."""

from datetime import date

import pytest

from bcfee.api import Service
from bcfee.checks import run_checks
from bcfee.intake import ingest_file
from bcfee.schemas import CheckStatus
from tests.test_client_columns import ROW, _file

HEADS = (
    "Disb_Mnth|AGREEMENTNO|PRODUCT|Village Name|Center Creation Date|Value Date|SubmissionDate|"
    "Submitted By|Mode of Disbursement|Disbursement Made By|Loan Amount Applied|"
    "Loan Amount Approved|Loan Amount Disbursed|EMI Amount|Insurance Premium - CLI|"
    "Insurance Premium - Hospi Cash|Old Loan AccountID|Old Principal Outstanding|"
    "Old Interest Outstanding|Old Net of Interest Paid Reversal|Old Loan Total Outstanding|"
    "Old Net Payable Amount|UTR Number|IsExistingClient|Scheme Name|Processing Fees|Occupation|"
    "Customer Classification|Emp_Disburse_Id|Emp_Disburse_Name|Emp_Approval|Employee_Incentive|"
    "Application Number|Purpose|Customer ID|Branch ID|BranchName|State|Location"
).split("|")
REFS = (
    "DCI-11 DCI-12 DCI-13 DTL-10 ATC-18 ATC-19 ATC-20 INT-06 CRC-04 RFR-11 DBR-15 DBR-16 DBR-17 "
    "DBR-18 CTT-14 CTT-15 FEF-11 FEF-12"
).split()


def _loan(i, **kw):
    """A regular loan: Rs 60,000 given on 5 November, 24 monthly instalments at 24%."""
    lan, day = f"L{i:03d}", kw.pop("day", "2026-11-05")
    return {
        "Disb_Mnth": day[:7].replace("-", ""),
        "AGREEMENTNO": lan,
        "PRODUCT": "MFI",
        "Village Name": f"Village {i}",
        "Center Creation Date": "2024-01-10 00:00:00",
        "Value Date": day + " 00:00:00",
        "SubmissionDate": day + " 00:00:00",
        "Submitted By": f"S{i % 20}",
        "Mode of Disbursement": "cashless",
        "Disbursement Made By": f"T{i % 20}",
        "Loan Amount Applied": "0",
        "Loan Amount Approved": "60000",
        "Loan Amount Disbursed": "60000",
        "EMI Amount": "3172",
        "Insurance Premium - CLI": "1200",
        "Insurance Premium - Hospi Cash": "0",
        "Old Loan AccountID": "0",
        "Old Loan Total Outstanding": "0",
        "IsExistingClient": "Existing",
        "Processing Fees": "1062",
        "Emp_Approval": "YES",
        "Application Number": f"A{i:03d}",
        "Customer ID": f"C{i:03d}",
        "Branch ID": "B1",
        "BranchName": "North",
        "State": "Odisha",
        "Location": "Rural",
    } | kw


def _pf(r, **kw):
    """The loan of a register row as the Portfolio file has it in November."""
    return {
        **ROW,
        "AgreementNo": r["AGREEMENTNO"],
        "CustomerID": r["Customer ID"],
        "BranchID": r["Branch ID"],
        "DisbursalDate": r["Value Date"],
        "DISBURSEDAMOUNT": r["Loan Amount Disbursed"],
        "MATURITY_DATE": "2028-11-05 00:00:00",
        "EMI_FREQUENCY": "M",
        "AccountingIRR": "24",
    } | kw


@pytest.fixture(scope="module")
def book(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("reg")
    s = Service(tmp / "ws")
    s.create("eng", {})
    e = s.eng("eng")
    rows = [_loan(i, day="2026-10-06") for i in range(1, 31)]
    rows += [_loan(i) for i in range(31, 100)]
    odd = {
        200: {"Processing Fees": "0"},
        201: {"Loan Amount Disbursed": "70000"},
        202: {"EMI Amount": "0"},
        203: {"Insurance Premium - CLI": "-10"},
        204: {"SubmissionDate": "2026-11-09 00:00:00"},
        205: {"Center Creation Date": "2026-11-05 00:00:00"},
        206: {"Center Creation Date": "1900-01-01 00:00:00"},
        207: {"Mode of Disbursement": "Cash", "Submitted By": "", "SubmissionDate": "",
              "Disbursement Made By": "", "PRODUCT": ""},
        208: {"State": "ODISHA", "Village Name": "1234"},
        209: {"Disb_Mnth": "202610"},
        210: {"Customer ID": "C031", "IsExistingClient": "New"},
        211: {"Application Number": "A040"},
        212: {"Old Loan AccountID": "L032", "Old Loan Total Outstanding": "5000"},
        213: {"Disbursement Made By": "S13"},
        214: {"EMI Amount": "4200"},
        215: {"Loan Amount Disbursed": "40000", "Loan Amount Approved": "40000",
              "EMI Amount": "2115", "Processing Fees": "700"},
    }  # fmt: skip
    rows += [_loan(i, **kw) for i, kw in odd.items()]
    rows += [dict(rows[50])]  # one loan twice
    rows += [_loan(300 + i, **{"Submitted By": "S99", "Branch ID": "B2", "BranchName": "North"})
             for i in range(70)]  # fmt: skip
    src = tmp / "A2_oct26_nov26.txt"
    lines = ["|".join(HEADS)] + ["|".join(r.get(h, "") for h in HEADS) for r in rows]
    src.write_text("\n".join(lines) + "\n")
    rec = ingest_file(e, src, date(2026, 11, 30), from_month=date(2026, 10, 1))
    seen = {r["AGREEMENTNO"]: r for r in rows}
    pf = [_pf(r) for lan, r in seen.items() if lan != "L060"]
    pf[5]["BranchID"] = "B9"
    ingest_file(e, _file(tmp / "A1.txt", *pf), date(2026, 11, 30), report="portfolio")
    s.save_categories("eng", {"maps": {
        "portfolio.book_status": {"CATEGORY ONE": "LIVE"},
        "portfolio.product_type": {"RLMS": "BMS"},
        "disbursements.disbursement_mode": {"CASHLESS": "BANK_TRANSFER"},
    }})  # fmt: skip
    return s, e, rec, run_checks(e, REFS)


def test_every_heading_is_known_and_loads(book):
    s, _, rec, _ = book
    assert rec.report == "disbursements" and rec.rows_rejected == 0
    assert {m.method for m in rec.mapping} == {"exact"}
    by = {m.source: m.standard for m in rec.mapping}
    assert by["Loan Amount Disbursed"] == "disbursement_amount"
    assert by["Disbursement Made By"] == "disbursed_by"
    assert list(rec.months) == ["2026-10-31", "2026-11-30"]
    cats = {c["key"]: c for c in s.categories("eng")}
    assert "disbursements.disbursement_mode" in cats
    # the register's product, next to what the Portfolio file calls the same loans
    mfi, blank = cats["disbursements.product_type"]["values"]
    assert mfi["standard"] == "MFI"
    assert mfi["also"] == [{"value": "RLMS", "rows": 183, "standard": "BMS"}]
    assert blank["value"] == "" and blank["also"][0]["rows"] == 1
    # the blank product waits to be mapped, and the Portfolio's product is suggested for it
    assert cats["disbursements.product_type"]["todo"] == 1 and blank["likely"] == "BMS"


def test_register_tests(book):
    _, _, _, got = book
    bad = {r: x.message for r, x in got.results.items() if x.status is CheckStatus.FAILED}
    assert not bad
    f = {r: got.flagged(r) for r in REFS}
    assert {"disbursements.utr_number", "disbursements.submitted_by"} <= f["DCI-11"]
    assert {"disbursements.state|ODISHA", "branch_name|NORTH",
            "disbursements.village|digits"} <= f["DCI-12"]  # fmt: skip
    assert f["DCI-13"] == {"L051", "L040", "L211"}
    assert f["DTL-10"] == {"L204", "L209", "disbursements.center_creation_date|filler"}
    assert f["ATC-18"] == {"L201", "L202"}
    assert f["ATC-19"] >= {"L200", "L215"} and "L031" not in f["ATC-19"]
    assert f["ATC-20"] == {"L203"}
    assert "L214" in f["INT-06"] and "L031" not in f["INT-06"]
    assert f["CRC-04"] == {"L006"}
    assert "B1|2026-11-30" in f["RFR-11"] and "B2|2026-11-30" not in f["RFR-11"]
    assert f["DBR-15"] == {"C031"}
    assert f["DBR-16"] == {"S99"}
    assert f["DBR-17"] == {"L205"}
    assert f["DBR-18"] == {"L212"}
    assert f["CTT-14"] == set()
    assert f["CTT-15"] == {"S99|2026-11-30"}
    assert f["FEF-11"] == {"L207"}
    assert f["FEF-12"] == {"L213"}


def test_a_product_named_differently_is_one_line(book):
    """All loans MFI in the register and BMS in the Portfolio file: one line, not each loan."""
    _, e, _, _ = book
    each = run_checks(e, ["FBF-07"]).flagged("FBF-07")
    assert "L031" in each and len(each) > 100
    one = run_checks(e, ["FBF-07"], params={"FBF-07": {"max_lines": 20}})
    assert one.flagged("FBF-07") == {"product|MFI|BMS"}


def test_the_registers_product_can_be_mapped_to_the_portfolios(book):
    s, e, _, _ = book
    s.save_categories("eng", {"maps": {"disbursements.product_type": {"MFI": "BMS", "": "BSS"}}})
    try:  # the blank one is given another product here: only it differs now
        assert run_checks(e, ["FBF-07"]).flagged("FBF-07") == {"L207"}
        cats = {c["key"]: c for c in s.categories("eng")}
        assert cats["disbursements.product_type"]["values"][0]["standard"] == "BMS"
    finally:
        s.save_categories("eng", {"maps": {"disbursements.product_type": {"MFI": "MFI", "": ""}}})
    assert run_checks(e, ["FBF-07"]).flagged("FBF-07")


def test_register_product_does_not_drop_a_tranche(book):
    """The register says MFI and the Portfolio file BMS: the tranche keeps its amount."""
    from bcfee.tools import _connect

    _, e, _, _ = book
    con = _connect(e, query="v_tranche")
    try:
        rows = con.execute(
            "SELECT product_type, tranche, disbursed FROM v_tranche WHERE branch_code = 'B2'"
        ).fetchall()
    finally:
        con.close()
    assert [(p, int(d)) for p, _, d in rows] == [("BMS", 70 * 60000)]


def test_a_second_run_gives_the_same_files(book):
    """Audit evidence must repeat: the same data run and exported again gives the same CSVs."""
    from bcfee.reporting.workbook import write_working_papers

    e = book[1]
    got = []
    for _ in range(2):
        run = run_checks(e)
        out = write_working_papers(e, run_id=run.run_id)
        folder = out.with_name(out.stem + "_csv")
        got.append({p.relative_to(folder): p.read_bytes() for p in folder.rglob("*.csv")})
    assert got[0].keys() == got[1].keys() and len(got[0]) > 5
    assert [str(k) for k in got[0] if got[0][k] != got[1][k]] == []
