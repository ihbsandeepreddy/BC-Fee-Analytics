import os
import stat
from datetime import date
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest

from bcfee.intake import ingest_file, make_token, restandardise
from bcfee.storage import LayerWriteError, Manifest, open_catalog, write_query

from .conftest import PII_KEY, write_csv

TAPE = date(2027, 3, 31)


def register(tmp_path, name="Disbursement register FY27.csv", extra_rows=()):
    return write_csv(
        tmp_path / name,
        [
            "BFIL - Disbursement register for FY 2026-27",
            "",
            "Loan Account No,Cust ID,Product,Br Code,Disb Date,Loan Amount,Payout Mode,Remarks X",
            'L001,C1,mfi,BR01,05-11-2026,"1,00,000.00",bank_transfer,ok',
            "L002,C2,BMS,BR01,06/11/2026,(500),CASH,",
            "L003,C3,BSS,BR02,31-02-2026,2000,CASH,bad date",
            "L004,C4,BSS,BR02,07-11-2026,abc,CASH,bad amount",
            ",C5,BSS,BR02,07-11-2026,100,CASH,blank key",
            "L001,C1,MFI,BR01,05-11-2026,100000,BANK_TRANSFER,duplicate key",
            *extra_rows,
            "Grand Total,,,,,1,02,100.00,,",
        ],
    )


def test_ingest_csv_end_to_end(tmp_path, engagement):
    rec = ingest_file(engagement, register(tmp_path), TAPE, pii_key=PII_KEY)
    assert rec.report == "disbursements"
    assert rec.status == "silver"
    assert rec.header_row == 3
    assert rec.rows_bronze == 7
    assert rec.rows_silver + rec.rows_rejected == rec.rows_bronze
    assert rec.rows_silver == 3  # L001, L002, L001 again
    assert rec.rows_rejected == 4  # bad date, bad amount, blank key, total row
    assert rec.duplicate_keys == 2
    assert rec.date_formats == {"disbursement_date": "%d-%m-%Y"}
    assert rec.control_totals["disbursement_amount"] == Decimal("199500.00")
    assert rec.missing_required == []

    con = open_catalog(engagement)
    rows = con.execute(
        "SELECT lan, product_type, disbursement_date, disbursement_amount, disbursement_mode,"
        " _row_no, _source_file FROM silver_disbursements ORDER BY _row_no"
    ).fetchall()
    assert rows[0] == (
        "L001",
        "MFI",
        date(2026, 11, 5),
        Decimal("100000.00"),
        "BANK_TRANSFER",
        4,
        "Disbursement register FY27.csv",
    )
    assert rows[1][2:4] == (date(2026, 11, 6), Decimal("-500.00"))

    rej = dict(con.execute("SELECT _row_no, _reasons FROM rejects_disbursements").fetchall())
    assert rej[6] == ["disbursement_date: not a valid Date"]
    assert rej[7] == ["disbursement_amount: not a valid Amount"]
    assert rej[8] == ["lan: key is blank"]
    assert rej[10] == ["lan: looks like a total row"]
    # Every typed column of the dictionary is in the view, even ones the client lacked.
    cols = {r[0]: r[1] for r in con.execute("DESCRIBE silver_disbursements").fetchall()}
    assert cols["old_lan"] == "VARCHAR"
    assert cols["disbursement_amount"] == "DECIMAL(18,2)"
    assert cols["_tape_date"] == "DATE"
    con.close()


def test_landing_copy_is_read_only_and_hashed(tmp_path, engagement):
    rec = ingest_file(engagement, register(tmp_path), TAPE, pii_key=PII_KEY)
    landed = engagement.absolute(rec.landing_path)
    assert landed.read_bytes() == (tmp_path / "Disbursement register FY27.csv").read_bytes()
    assert not os.stat(landed).st_mode & stat.S_IWUSR
    assert landed.name.startswith(rec.sha256[:12])


def test_reingest_same_file_is_idempotent(tmp_path, engagement):
    a = ingest_file(engagement, register(tmp_path), TAPE, pii_key=PII_KEY)
    b = ingest_file(engagement, register(tmp_path), TAPE, pii_key=PII_KEY)
    assert a.load_id == b.load_id
    assert len(Manifest.read(engagement).loads) == 1


def test_new_file_supersedes_old_for_same_date(tmp_path, engagement):
    a = ingest_file(engagement, register(tmp_path), TAPE, pii_key=PII_KEY)
    b = ingest_file(
        engagement,
        register(tmp_path, extra_rows=["L009,C9,MFI,BR02,08-11-2026,10,CASH,"]),
        TAPE,
        pii_key=PII_KEY,
    )
    m = Manifest.read(engagement)
    assert m.get(a.load_id).superseded_by == b.load_id
    assert [r.load_id for r in m.current_loads("disbursements")] == [b.load_id]
    assert engagement.absolute(a.silver_path).exists()  # old files are kept
    con = open_catalog(engagement)
    assert con.execute("SELECT count(*) FROM silver_disbursements").fetchall()[0][0] == 4
    assert con.execute("SELECT count(*) FROM loads").fetchall()[0][0] == 2
    con.close()


def test_two_tapes_union_in_one_view(tmp_path, engagement):
    ingest_file(engagement, register(tmp_path), date(2026, 12, 31), pii_key=PII_KEY)
    # The same bytes under a second date would count twice; another period's file differs.
    second = Path(register(tmp_path))
    second.write_bytes(second.read_bytes().rstrip() + b"\n\n")
    ingest_file(engagement, second, TAPE, pii_key=PII_KEY)
    con = open_catalog(engagement)
    got = con.execute(
        "SELECT _tape_date, count(*) FROM silver_disbursements GROUP BY 1 ORDER BY 1"
    ).fetchall()
    assert got == [(date(2026, 12, 31), 3), (TAPE, 3)]
    con.close()


def _xlsx(path, title, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = title
    for r in rows:
        ws.append(r)
    wb.save(path)
    return path


def test_ingest_xlsx_with_excel_dates(tmp_path, engagement):
    p = _xlsx(
        tmp_path / "Portfolio Mar27.xlsx",
        "POS",
        [
            ["Month-end portfolio"],
            [
                "Month End",
                "Loan Account No",
                "Branch Code",
                "Branch",
                "POS",
                "DPD",
                "NPA Status",
                "Written Off",
            ],  # fmt: skip
            [date(2027, 3, 31), "L001", "BR01", "Hubli", 95000.25, 0, "standard", "N"],
            [date(2027, 3, 31), "L002", "BR01", "Hubli", 400, 95, "NPA", "Y"],
        ],
    )
    rec = ingest_file(engagement, p, TAPE)
    assert (rec.report, rec.sheet, rec.rows_silver, rec.rows_rejected) == ("portfolio", "POS", 2, 0)
    con = open_catalog(engagement)
    assert con.execute(
        "SELECT lan, report_month, closing_pos, dpd, asset_class, write_off_flag"
        " FROM silver_portfolio ORDER BY lan"
    ).fetchall() == [
        ("L001", TAPE, Decimal("95000.25"), 0, "STANDARD", False),
        ("L002", TAPE, Decimal("400.00"), 95, "NPA", True),
    ]
    con.close()


def test_pii_is_tokenised_consistently_across_reports(tmp_path, engagement):
    cm = write_csv(
        tmp_path / "Customer Master.csv",
        [
            "Month End,Cust ID,Borrower Name,KYC Type,KYC Number,Mobile",
            "31-03-2027,C1,ramesh  kumar,AADHAAR,XXXX-XXXX-1234,XXXXXX3210",
        ],
    )
    cr = write_csv(
        tmp_path / "Complaints register.csv",
        [
            "Source,Complaint No,Category,Description,Staff ID,Staff Name",
            "BFIL,CP1,COLLECTION,paid cash but not credited,E1,Ramesh Kumar",
        ],
    )
    a = ingest_file(engagement, cm, TAPE, pii_key=PII_KEY)
    b = ingest_file(engagement, cr, TAPE, pii_key=PII_KEY)
    assert (a.report, b.report) == ("customer_master", "complaints")
    con = open_catalog(engagement)
    row = con.execute(
        "SELECT customer_name, kyc_number_masked, mobile_number_masked FROM silver_customer_master"
    ).fetchall()[0]
    # Names are tokenised; numbers the client already masked are kept for matching.
    assert row == (make_token(PII_KEY, "RAMESH KUMAR"), "XXXX-XXXX-1234", "XXXXXX3210")
    joined = con.execute(
        "SELECT count(*) FROM silver_customer_master c"
        " JOIN silver_complaints r ON r.employee_name = c.customer_name"
    ).fetchall()[0][0]
    assert joined == 1
    # No clear-text PII anywhere in Silver.
    silver = engagement.absolute(a.silver_path).read_bytes()
    assert b"RAMESH" not in silver.upper()
    con.close()


def test_names_are_left_blank_without_the_key(tmp_path, engagement):
    cm = write_csv(
        tmp_path / "Customer Master.csv", ["Month End,Cust ID,Name", "31-03-2027,C1,Ramesh"]
    )
    rec = ingest_file(engagement, cm, TAPE)
    assert rec.status == "silver" and rec.blank_columns == ["customer_name"]
    assert any("no PII key" in w for w in rec.warnings)
    assert b"RAMESH" not in engagement.absolute(rec.silver_path).read_bytes().upper()
    with open_catalog(engagement) as con:
        assert con.execute(
            "SELECT customer_id, customer_name FROM silver_customer_master"
        ).fetchall() == [("C1", None)]
    # With the key later, a rebuild fills the name.
    again = restandardise(engagement, rec.load_id, pii_key=PII_KEY)
    assert again.blank_columns == []


def test_missing_key_column_needs_mapping_then_confirm(tmp_path, engagement):
    p = write_csv(
        tmp_path / "Disbursement register.csv",
        [
            "Loan Acct Number,Disbursmnt Date,Loan Amount",
            "L1,05-11-2026,100",
            "L2,06-11-2026,200",
        ],
    )
    rec = ingest_file(engagement, p, TAPE)
    assert rec.status == "needs_mapping"
    assert rec.silver_path is None
    mapping_file = engagement.mapping_path("disbursements")
    text = mapping_file.read_text(encoding="utf-8")
    assert "Loan Acct Number" in text and "Disbursmnt Date" in text

    # The auditor confirms the mappings, then Silver is rebuilt from Bronze.
    mapping_file.write_text(
        "report: disbursements\nconfirmed:\n  Loan Acct Number: lan\n"
        "  Disbursmnt Date: disbursement_date\n",
        encoding="utf-8",
    )
    rec2 = restandardise(engagement, rec.load_id)
    assert (rec2.status, rec2.rows_silver, rec2.silver_version) == ("silver", 2, 1)
    con = open_catalog(engagement)
    assert con.execute(
        "SELECT lan, disbursement_date FROM silver_disbursements ORDER BY lan"
    ).fetchall() == [("L1", date(2026, 11, 5)), ("L2", date(2026, 11, 6))]
    con.close()

    rec3 = restandardise(engagement, rec.load_id)
    assert rec3.silver_version == 2
    assert rec3.silver_path.endswith(".v2.parquet")


def test_catalog_has_typed_empty_views_for_every_report(engagement, dictionary):
    con = open_catalog(engagement)
    for r in dictionary.reports:
        assert con.execute(f'SELECT count(*) FROM "silver_{r.slug}"').fetchall()[0][0] == 0
    cols = {x[0]: x[1] for x in con.execute("DESCRIBE silver_portfolio").fetchall()}
    assert cols["closing_pos"] == "DECIMAL(18,2)"
    assert cols["write_off_flag"] == "BOOLEAN"
    con.close()


def test_layer_files_are_written_once(engagement, con):
    p = engagement.root / "silver" / "x" / "part-1.parquet"
    assert write_query(con, "SELECT 1 AS a", p) == 1
    with pytest.raises(LayerWriteError):
        write_query(con, "SELECT 2 AS a", p)


def test_report_date_column_is_not_replaced_by_folder_partition(engagement, tmp_path):
    """Bronze and Silver sit under ``as_on_date=<date>`` folders; reading them must not let
    that folder name override a raw ``as_on_date`` column (hive partitioning)."""
    from datetime import date

    from bcfee.intake import ingest_file
    from bcfee.storage import open_catalog

    f = write_csv(
        tmp_path / "Portfolio.csv",
        ["Loan Account No,as_on_date,POS,DPD,Branch Code,Branch",
         "L1,15-07-2026,100,0,B1,X", "L2,15-07-2026,200,0,B1,X"],
    )  # fmt: skip
    rec = ingest_file(engagement, f, date(2026, 7, 31), report="portfolio", pii_key=PII_KEY)
    assert rec.status == "silver" and rec.rows_rejected == 0
    c = open_catalog(engagement)
    got = c.execute("SELECT DISTINCT report_month FROM silver_portfolio").fetchall()
    c.close()
    assert got == [(date(2026, 7, 15),)]


@pytest.mark.parametrize("key", [b"k", b"x" * 64, b"y" * 100, "pässwörd".encode()])
def test_tokens_made_in_duckdb_match_make_token(key):
    import duckdb

    from bcfee.intake.standardise import make_token, register_tokeniser

    con = duckdb.connect()
    register_tokeniser(con, key)
    vals = ["L001", "ÉLAN ß 123", "", "x" * 500, None]
    got = [
        r[0] for r in con.execute("SELECT bcfee_token(v) FROM unnest(?) t(v)", [vals]).fetchall()
    ]
    assert got == [None if v is None else make_token(key, v) for v in vals]
