"""The additional columns of the client's portfolio file (synthetic values only)."""

import csv
from datetime import date

import duckdb
import pytest

from bcfee import categories, settings
from bcfee.api import ApiError, Service
from bcfee.checks import run_checks
from bcfee.checks import sql as sqlkit
from bcfee.dictionary import load_dictionary
from bcfee.intake.detect import detect_report
from bcfee.intake.mapping import map_headers, write_confirmed
from bcfee.intake.pipeline import ingest_file
from bcfee.reporting.portfolio import connect
from bcfee.schemas import CheckStatus
from bcfee.storage import Manifest, open_catalog, refresh_catalog
from bcfee.workflow import confirm_mappings
from tests.test_api import _wait

ROW = {
    "SchemeID": "NA", "SchemeName": "NA", "BussinessVertical": "RLMS", "UCID": "123456",
    "AgreementNo": "L1", "DisbursalDate": "2026-05-04 00:00:00", "BranchID": "B1",
    "BranchName": "Alpha", "Village": "V1", "Village/District": "V1/D1", "State": "KA",
    "Rural/Urban": "Rural", "ProductID": "P1", "ProductName": "Product One",
    "Loan_Status": "Normal", "CustomerID": "1000000000000001", "CustomerName": "Test Person",
    "FuturePOS": "900.00", "Principal Paid": "100", "Interest Paid": "10", "DrsPOS": "50.5",
    "DrsInt": "5", "Total POS": "950.50", "Principal Advance": "NA", "Interest Advance": "NA",
    "EMIAdvance": "NA", "Gross_Loans_and_Advances": "960.00", "DPD": "0", "SeasoningDPD": "",
    "MaxDPD": "3", "Stage": "[1 To 30]", "DPDBucketing": "[1 To 30]", "EAD": "970",
    "zero_90_int_Final": "NA", "Morethan_zero_90_int_Final": "NA", "NPATaggingDate": "",
    "MOB": "NA", "AccountingIRR": "24.123456789", "NPACategory": "STANDARD",
    "BusinessDate": "2026-11-30", "NPAFlagRemovalDate": "NA", "SANCTIONAMOUNT": "1200",
    "DISBURSEDAMOUNT": "1000", "SANCTIONED_DATE": "2026-05-01 00:00:00", "DISTRICT": "D1",
    "MATURITY_DATE": "2028-05-04 00:00:00", "EMI_FREQUENCY": "W", "BALANCE_TENURE": "80",
    "ORIGINAL_TENURE": "104", "Type_New": "CATEGORY ONE",
}  # fmt: skip


def _file(path, *changes):
    rows = [{**ROW, **c} for c in changes]
    path.write_text("\n".join("|".join(r) for r in [list(ROW), *(r.values() for r in rows)]))
    return path


@pytest.fixture
def e(engagement):
    return engagement


def test_every_heading_maps_and_ucid_is_only_a_suggestion():
    d = load_dictionary()
    maps = {m.source: m for m in map_headers(d, d.report("portfolio"), list(ROW))}
    assert [h for h, m in maps.items() if m.method != "exact"] == ["UCID"]
    assert (maps["UCID"].method, maps["UCID"].standard) == ("fuzzy", "customer_id")
    for h, std in {
        "Total POS": "closing_pos", "Stage": "stage", "ProductName": "product_name",
        "SANCTIONAMOUNT": "sanction_amount", "DISBURSEDAMOUNT": "disbursement_amount",
        "Principal Paid": "principal_paid", "BusinessDate": "report_month",
    }.items():  # fmt: skip
        assert maps[h].standard == std
    # A heading written a little differently is suggested.
    near = map_headers(d, d.report("portfolio"), ["Gross Loan and Advance", "Seasoning DPDs"])
    assert [(m.method, m.standard) for m in near] == [
        ("fuzzy", "gross_loans_and_advances"), ("fuzzy", "seasoning_dpd"),
    ]  # fmt: skip
    # Other reports keep their own meaning of the same headings.
    disb = map_headers(d, d.report("disbursements"), ["Product Name", "Sanction Amount"])
    assert [m.standard for m in disb] == ["product_type", "disbursement_amount"]
    assert detect_report(d, "A1.txt", list(ROW)).report == "portfolio"


def test_loads_and_keeps_rows_with_a_bad_additional_value(e, tmp_path):
    src = _file(tmp_path / "A1.txt", {}, {"AgreementNo": "L2", "MaxDPD": "many"})
    rec = ingest_file(e, src, date(2026, 11, 30), report="portfolio", pii_key=b"k")
    assert (rec.status, rec.rows_silver, rec.rows_rejected) == ("silver", 2, 0)
    assert any(w.startswith("max_dpd: 1 value(s)") for w in rec.warnings)
    with open_catalog(e) as con:
        rows = con.execute(
            "SELECT lan, customer_id, closing_pos, max_dpd, stage, accounting_irr, customer_name,"
            " maturity_date, scheme_id FROM silver_portfolio ORDER BY lan"
        ).fetchall()
    assert rows[0][1] == ROW["CustomerID"] and str(rows[0][2]) == "950.50"
    assert [r[3] for r in rows] == [3, None] and rows[0][4] == "[1 To 30]"
    assert str(rows[0][5]) == "24.1235" and rows[0][6] != "Test Person"
    assert rows[0][7] == date(2028, 5, 4) and rows[0][8] is None


def test_ucid_can_be_chosen_as_the_customer_id(e, tmp_path):
    src = _file(tmp_path / "A1.txt", {})
    ingest_file(e, src, date(2026, 11, 30), report="portfolio", pii_key=b"k")
    seen = []
    confirm_mappings(
        e, "portfolio", {"UCID": "customer_id", "CustomerID": None}, pii_key=b"k",
        on_progress=lambda *a: seen.append(a),
    )  # fmt: skip
    with open_catalog(e) as con:
        got = con.execute("SELECT customer_id FROM silver_portfolio").fetchall()
    assert got == [("123456",)]
    shares = [s for _, _, s, _ in seen]
    assert shares == sorted(shares) and shares[-1] > 0.85


def test_data_loaded_before_the_columns_existed(e, tmp_path):
    """Older Silver files lack the new columns: they read as blank until rebuilt."""
    src = tmp_path / "p.csv"
    src.write_text("LAN,Report Month,Closing POS,DPD\nL1,30-11-2026,10,0\n")
    rec = ingest_file(e, src, date(2026, 11, 30), report="portfolio")
    path = e.absolute(rec.silver_path)
    old = path.with_suffix(".old")
    path.rename(old)
    with duckdb.connect() as con:
        con.execute(
            f"COPY (SELECT * EXCLUDE (stage, max_dpd) FROM read_parquet('{old}')) "
            f"TO '{path}' (FORMAT parquet)"
        ).fetchall()
    refresh_catalog(e)
    with open_catalog(e) as con:
        assert con.execute("SELECT lan, stage, max_dpd FROM silver_portfolio").fetchall() == [
            ("L1", None, None)
        ]


def test_mapping_screen_offers_a_rebuild(tmp_path):
    """A file loaded before the engine knew its headings needs no second load."""

    svc = Service(tmp_path / "ws")
    svc.create("eng")
    e = svc.eng("eng")
    src = _file(tmp_path / "A1.txt", {})
    ingest_file(e, src, date(2026, 11, 30), report="portfolio", pii_key=b"k")
    m = Manifest.read(e)
    rec = m.loads[0].model_copy(deep=True)
    for x in rec.mapping:  # as the earlier engine left it
        if x.source not in ("State", "DPD"):
            x.method = "unmapped"
    rec.status, rec.silver_path = "needs_mapping", None
    m.replace(rec)
    m.write(e)

    pf = svc.mapping("eng")[0]
    assert pf["rebuild"] and pf["to_review"] == 1 and pf["missing_required"] == []
    assert "max_dpd" not in pf["not_in_file"]
    body = {"report": "portfolio", "updates": {}, "rebuild": True, "background": True}
    nokey = _wait(svc, svc.save_mapping("eng", body, ""))
    assert nokey["state"] == "done" and svc.mapping("eng")[0]["no_key"] == ["customer_name"]
    done = _wait(svc, svc.save_mapping("eng", body, "k"))
    assert done["state"] == "done" and done["result"][0]["status"] == "silver"
    assert not svc.mapping("eng")[0]["rebuild"]
    pf = svc.mapping("eng")[0]
    assert pf["no_key"] == []
    heads = {h["header"]: h for h in pf["headers"]}
    assert heads["Stage"]["samples"] == ["[1 To 30]"] and heads["CustomerName"]["samples"] == []
    # Confirming what is already matched records it, without writing the data again.
    before = Manifest.read(e).loads[0].silver_path
    svc.save_mapping("eng", {"report": "portfolio", "updates": {"State": "state"}}, "")
    after = Manifest.read(e).loads[0]
    assert after.silver_path == before
    assert {m.source: m.method for m in after.mapping}["State"] == "confirmed"
    with pytest.raises(ApiError, match="No changes"):
        svc.save_mapping("eng", {"report": "portfolio", "updates": {}}, "k")


def test_categories_are_mapped_in_a_window(tmp_path):
    svc = Service(tmp_path / "ws")
    svc.create("eng")
    assert svc.categories("eng") == []
    src = _file(
        tmp_path / "A1.txt",
        {"DPD": "120"},
        {"AgreementNo": "L2", "BussinessVertical": "Smpt ", "NPACategory": "SUB"},
        {"AgreementNo": "L3", "NPACategory": "Standard", "DPD": "5"},
        {"AgreementNo": "L4", "NPACategory": "", "DPD": "200"},
    )
    e = svc.eng("eng")
    ingest_file(e, src, date(2026, 11, 30), report="portfolio", pii_key=b"k")
    got = {c["key"]: c for c in svc.categories("eng")}
    assert list(got) == [
        "portfolio.product_type", "portfolio.asset_class", "portfolio.book_status",
    ]  # fmt: skip
    prod, npa, _ = got.values()
    assert prod["heading"] == "BussinessVertical" and prod["todo"] == 2
    assert {v["value"]: v["rows"] for v in prod["values"]} == {"RLMS": 3, "SMPT": 1}
    assert {v["value"]: (v["standard"], v["likely"]) for v in npa["values"]} == {
        "STANDARD": (None, "STANDARD"), "SUB": (None, "NPA"), "": (None, None),
    }  # fmt: skip
    assert run_checks(e, ["NPA-01"], write=False).results["NPA-01"].status.value.startswith("Not")
    with pytest.raises(ApiError, match="must be one of"):
        svc.save_categories("eng", {"maps": {"portfolio.product_type": {"RLMS": "GOLD"}}})
    maps = {
        "portfolio.product_type": {"RLMS": "MFI", "SMPT": "BSS"},
        "portfolio.asset_class": {"STANDARD": "STANDARD", "SUB": "NPA", "": ""},
    }
    assert [c["todo"] for c in svc.save_categories("eng", {"maps": maps})] == [1, 0, 0]
    con = connect(e)
    fees = con.execute("SELECT product_type, base_pct FROM v_fee_tranche ORDER BY 1").fetchall()
    con.close()
    assert [(p, float(b)) for p, b in fees] == [("BSS", 8.0), ("MFI", 6.75)]
    # L1 is above 90 DPD but tagged Standard; L2 the reverse; L4 has no tag, so it is left out.
    r = run_checks(e, ["NPA-01"], write=False).results["NPA-01"]
    assert sorted(r.exceptions.column("entity_id").to_pylist()) == ["L1", "L2"]
    maps = {"portfolio.product_type": {"SMPT": ""}}
    assert svc.save_categories("eng", {"maps": maps})[0]["todo"] == 1


def test_a_reports_own_categories_are_mapped_too(e, tmp_path):
    src = tmp_path / "Cash transactions.csv"
    src.write_text(
        "Txn ID,Txn Date,Txn Type,Txn Amount,Txn Status\n"
        "T1,05-11-2026,WITHDRAWAL,100,Txn OK\nT2,05-11-2026,DEPOSIT,100,SUCCESS\n"
    )
    ingest_file(e, src, date(2026, 11, 30), report="cash_transactions")
    with duckdb.connect() as con:
        got = {c["key"]: c for c in categories.listing(e, con)}
    status = got["cash_transactions.transaction_status"]
    assert status["todo"] == 1 and got["cash_transactions.transaction_type"]["todo"] == 0
    st = settings.load_settings(e)
    st["categories"] = {status["key"]: {"Txn OK": "SUCCESS", "SUCCESS": "SUCCESS"}}
    assert settings.save_settings(e, st)["categories"] == {status["key"]: {"TXN OK": "SUCCESS"}}
    with open_catalog(e) as con:
        assert con.execute(
            "SELECT DISTINCT transaction_status FROM silver_cash_transactions"
        ).fetchall() == [("SUCCESS",)]


def test_tests_run_on_what_the_files_have(e, tmp_path):
    """A report with gaps still runs: tests that need what is missing say so."""
    src = _file(tmp_path / "A1.txt", {}, {"AgreementNo": "L2", "Total POS": "not a number"})
    rec = ingest_file(e, src, date(2026, 11, 30), report="portfolio")
    assert (rec.rows_silver, rec.rows_rejected) == (1, 1)  # the good row is analysed
    s = run_checks(e)
    assert s.by_status().get("Run failed") is None
    r = s.results["NPA-01"]  # the file has no asset class to compare the DPD with
    assert r.status.value == "Not run, data not received" and "portfolio.asset_class" in r.message
    assert s.results["DBR-05"].status.value.startswith("Run")


def test_a_missing_key_does_not_hold_up_the_rest(e, tmp_path):
    src = tmp_path / "Collections.csv"
    src.write_text("LAN,Receipt Date,Amount Collected,Principal Paid\nL1,05-11-2026,10,8\n")
    rec = ingest_file(e, src, date(2026, 11, 30), report="collections")
    assert rec.status == "silver" and rec.rows_silver == 1
    assert rec.blank_columns == ["receipt_id"]
    s = run_checks(e)
    r = s.results["DCI-02"]
    assert r.status.value.startswith("Not run") or "receipt_id" in (r.message or "")


def test_tags_saved_by_an_older_version_are_kept(e):
    path = e.root / "settings.yaml"
    path.write_text("product_tags:\n  RLMS: MFI\n", encoding="utf-8")
    assert categories.saved(e) == {"portfolio.product_type": {"RLMS": "MFI"}}


def test_a_large_books_tranches_are_kept_and_follow_the_data(e, tmp_path, monkeypatch):
    def fees():
        con = connect(e)
        try:
            return con.execute("SELECT * FROM v_fee_tranche ORDER BY ALL").fetchall()
        finally:
            con.close()

    def tag(maps):
        s = settings.load_settings(e)
        settings.save_settings(e, {**s, "categories": {"portfolio.product_type": maps}})

    src = _file(tmp_path / "A1.txt", {}, {"AgreementNo": "L2", "BussinessVertical": "SMPT"})
    ingest_file(e, src, date(2026, 11, 30), report="portfolio", pii_key=b"k")
    tag({"RLMS": "MFI"})
    plain = fees()
    assert plain and not (e.root / "cache").exists()
    monkeypatch.setattr(sqlkit, "KEEP_ROWS", 1)
    assert fees() == plain == fees()
    first = {p.name for p in (e.root / "cache").iterdir()}
    assert len(first) == len(sqlkit.KEPT)
    tag({"RLMS": "MFI", "SMPT": "BSS"})
    tagged = fees()
    assert tagged != plain
    second = {p.name for p in (e.root / "cache").iterdir()}
    assert len(second) == len(sqlkit.KEPT) and not first & second
    monkeypatch.setattr(sqlkit, "KEEP_ROWS", 10**9)
    assert fees() == tagged


def test_a_changed_view_leaves_the_files_before_it(tmp_path, monkeypatch):
    svc = Service(tmp_path / "ws")
    svc.create("eng")
    e = svc.eng("eng")
    ingest_file(e, _file(tmp_path / "A1.txt", {}), date(2026, 11, 30), report="portfolio")
    monkeypatch.setattr(sqlkit, "KEEP_ROWS", 1)
    before = sqlkit.prepare(e)
    old = "date_diff('day', prev_month, month) AS gap_days"
    assert sqlkit._VIEWS.count(old) == 1
    monkeypatch.setattr(sqlkit, "_VIEWS", sqlkit._VIEWS.replace(old, f"1 + {old}"))
    after = sqlkit.prepare(e)
    assert {n for n in before if before[n] != after[n]} == {"v_mom", "v_moves"}


def test_a_disbursement_file_remakes_only_the_tables_that_read_it(tmp_path, monkeypatch):
    svc = Service(tmp_path / "ws")
    svc.create("eng")
    e = svc.eng("eng")
    ingest_file(e, _file(tmp_path / "A1.txt", {}), date(2026, 11, 30), report="portfolio")
    monkeypatch.setattr(sqlkit, "KEEP_ROWS", 1)
    before = sqlkit.prepare(e)
    p = tmp_path / "disb.csv"
    p.write_text("Loan Account No,Disbursement Date,Loan Amount\nL1,05-11-2026,1200\n")
    ingest_file(e, p, date(2026, 11, 30), report="disbursements")
    said = []
    after = sqlkit.prepare(e, lambda share, stage: said.append((share, stage)))
    assert {n for n in before if before[n] != after[n]} == set(sqlkit.FROM_REGISTER)
    assert said == [
        (0.0, "Preparing the fee tables (1 of 2): disbursements"),
        (0.5, "Preparing the fee tables (2 of 2): tranches"),
    ]


def test_fee_tranches_are_sent_in_part_with_full_totals(tmp_path):
    svc = Service(tmp_path / "ws")
    svc.create("eng")
    src = _file(tmp_path / "A1.txt", {}, {"AgreementNo": "L2", "BussinessVertical": "SMPT"})
    ingest_file(svc.eng("eng"), src, date(2026, 11, 30), report="portfolio", pii_key=b"k")
    maps = {"portfolio.product_type": {"RLMS": "MFI", "SMPT": "BSS"}}
    svc.save_categories("eng", {"maps": maps})
    every = svc.fee_tranches("eng")
    assert every["count"] == every["matching"] == len(every["rows"]) == 2
    one = svc.fee_tranches("eng", {"limit": "1"})
    assert len(one["rows"]) == 1 and one["matching"] == 2 and one["totals"] == every["totals"]
    bss = svc.fee_tranches("eng", {"q": "bss"})
    assert [r["product_type"] for r in bss["rows"]] == ["BSS"] and bss["count"] == 2
    none = svc.fee_tranches("eng", {"q": "zzz"})
    assert none["rows"] == [] and none["totals"] == every["totals"]


def test_table_rows_are_written_as_openpyxl_would(tmp_path):
    """The workbook's fast rows read back as the same cells as openpyxl's own writer."""
    from decimal import Decimal

    from openpyxl import Workbook, load_workbook

    from bcfee.reporting import workbook as w

    ctx = w.Ctx("C", "P", "F", "", "r" * 8, "now", None, tmp_path, "csv", 100)
    kinds = ("text", "amount", "int", "date", "severity")
    cols = [w.Col(k, k, "code" if k == "severity" else k) for k in kinds]
    rows = [
        [" a <b> & 'c'\n ", Decimal("12.50"), 3, date(2026, 11, 30), "High"],
        ["=1+1", "1234567.89", Decimal("4"), None, "Low"],
        ["#N/A", float("nan"), None, date(2024, 2, 29), "x\x01y"],
        [None, None, 0, date(1999, 1, 1), None],
    ]
    wb = Workbook(write_only=True)
    w._STYLES.clear()
    fast = w.Sheet(wb, "fast", "R", "o", cols, ctx)
    slow = w.Sheet(wb, "slow", "R", "o", cols, ctx)
    for r in rows:
        fast.values(r)
        slow.append([w._value_cell(slow.ws, c, v) for c, v in zip(cols, r, strict=True)])
    fast.values(["n", 1, 2, None, None], formulas={"amount": "=C{r}*2"})
    wb.save(tmp_path / "a.xlsx")
    got = load_workbook(tmp_path / "a.xlsx")

    def look(c):
        return c.value, c.data_type, c.number_format, c.fill.fgColor.rgb, c.border.left.style

    n = len(rows)
    a, b = ([[look(c) for c in r] for r in got[s].iter_rows(min_row=11, max_row=10 + n)]
            for s in ("fast", "slow"))  # fmt: skip
    assert a == b and a[1][0][:2] == ("=1+1", "s")
    assert got["fast"].cell(11 + n, 2).value == f"=C{11 + n}*2"


def test_the_fee_comes_both_ways_and_repeats_are_described(tmp_path):
    """'Each loan once' on a file with exact repeats is the plain result of that file without
    them; the every-row version says what the repeats are, how many and how much."""
    from openpyxl import load_workbook

    from bcfee.reporting import portfolio as pf

    a = {"AgreementNo": "L1", "Total POS": "1000", "DPD": "0"}
    b = {"AgreementNo": "L2", "Total POS": "500", "DPD": "120"}  # NPA: moves the slab
    c = {"AgreementNo": "L3", "Total POS": "700", "DPD": "0", "BranchID": "B9"}
    differs = {**c, "Total POS": "701"}  # same loan, another balance: counted both ways
    svc = Service(tmp_path / "ws")
    got = {}
    for name, rows in (("dup", (a, a, a, b, b, c, differs)), ("clean", (a, b, c, differs))):
        svc.create(name)
        e = svc.eng(name)
        for tape in (date(2026, 10, 31), date(2026, 11, 30)):
            dated = [{**r, "BusinessDate": str(tape)} for r in rows]
            src = _file(tmp_path / f"{name}{tape.month}.txt", *dated)
            ingest_file(e, src, tape, report="portfolio", pii_key=b"k")
        svc.save_categories(name, {"maps": {"portfolio.product_type": {"RLMS": "MFI"}}})
        con = connect(e)
        got[name] = {o: pf.fee_by_tranche(con, once=o) for o in (True, False)}
        got[name]["fees"] = pf.fee_comparison(con)
        con.close()
    keys = [k for k, _ in pf.TRANCHE_COLUMNS]
    once, every, clean = got["dup"][True], got["dup"][False], got["clean"][False]
    assert once[keys].equals(clean[keys])
    assert got["clean"][True][keys].equals(clean[keys]) and clean.dup_note.isna().all()
    d = every[every.dup_rows > 0]
    assert d[["dup_loans", "dup_rows", "dup_pos"]].values.tolist() == [[2, 3, 2500.0]] * 2
    assert "2 loans are repeated" in d.dup_note.iloc[0] and "Rs 2,500.00" in d.dup_note.iloc[0]
    assert (every.dup_fee.round(2) == (every.total_fee - once.total_fee).round(2)).all()
    f, g = got["dup"]["fees"], got["clean"]["fees"]
    assert f.recomputed_once.tolist() == g.recomputed.tolist() != f.recomputed.tolist()

    api = svc.fee_tranches("dup"), svc.fee_tranches("dup", {"version": "once"})
    assert api[0]["duplicates"] == {"loans": 2, "rows": 3, "pos": 2500.0} and api[0]["fees"]
    assert api[1]["totals"]["total_fee"] == pytest.approx(api[0]["fees"]["once"])
    run = run_checks(svc.eng("dup"), ["DCI-02"])
    out = svc.export("dup", {"kind": "xlsx", "run_id": run.run_id})
    from pathlib import Path

    book = Path(out["folder"]) / out["file"]
    wb = load_workbook(book, read_only=True)
    for sheet, noted in (("BC fee computation", True), ("BC fee - each loan once", False)):
        text = [str(v) for r in wb[sheet].iter_rows(values_only=True) for v in r if v]
        assert any("2 loans are repeated" in t for t in text) == noted
    csvs = book.with_name(book.stem + "_csv")
    assert (csvs / "bc_fee_each_loan_once.csv").exists()
    import csv

    with next(csvs.rglob("DCI-02*.csv")).open(encoding="utf-8-sig") as fh:
        rows = [r for r in csv.DictReader(fh)]
    said = {(r["Duplicate description"], r["Extra rows (exact copies)"]) for r in rows}
    assert said == {
        ("Exact copies of the whole row: 2 extra", "2"),
        ("Exact copies of the whole row: 1 extra", "1"),
        ("Same loan and month, but the rows differ", "0"),
    }
    marks = [r["In 'each loan once'"] for r in rows]
    assert marks.count("Extra copy") == 6 and marks.count("Counted once") == 8


def test_run_tests_says_what_is_left_when_the_file_waits_for_mapping(tmp_path):
    svc = Service(tmp_path / "ws")
    svc.create("eng")
    with pytest.raises(ApiError, match="Load data first"):
        svc.start_run("eng", {})
    e = svc.eng("eng")
    ingest_file(e, _file(tmp_path / "A1.txt", {}), date(2026, 11, 30), report="portfolio")
    m = Manifest.read(e)
    r = m.loads[0].model_copy(update={"status": "needs_mapping", "silver_path": None})
    m.replace(r)
    m.write(e)
    with pytest.raises(ApiError, match="press the rebuild button"):
        svc.start_run("eng", {})


def test_settings_and_find_do_not_wait_for_the_fee_tables(tmp_path, monkeypatch):
    monkeypatch.setattr(sqlkit, "KEEP_ROWS", 1)
    svc = Service(tmp_path / "ws")
    svc.create("eng")
    e = svc.eng("eng")
    src = _file(tmp_path / "A1.txt", {}, {"AgreementNo": "L2"})
    ingest_file(e, src, date(2026, 11, 30), report="portfolio", pii_key=b"k")
    cache = e.root / "cache"
    assert svc.settings("eng")["months"] == ["2026-11-30"]
    assert svc.sources("eng")["tables"]
    assert svc.find("eng", {"table": "*", "column": "lan", "value": "L2"})["total"] == 1
    assert svc.sql("eng", {"query": "SELECT count(*) FROM silver_portfolio"})["rows"] == [[2]]
    assert not cache.exists()
    assert svc.sql("eng", {"query": "SELECT sum(loans) FROM v_tranche"})["rows"] == [[2]]
    made = {p.name for p in cache.iterdir()}
    assert len(made) == len(sqlkit.KEPT)

    # Not while a heading (UCID) waits for the auditor: confirming it changes them again.
    body = {"tape": "2026-11-30", "report": "portfolio", "background": True}
    src2 = _file(tmp_path / "A2.txt", {}, {"AgreementNo": "L3"})
    _wait(svc, svc.load_paths("eng", {**body, "paths": [str(src2)]}, None))
    assert {p.name for p in cache.iterdir()} == made

    # Otherwise a load makes them before it ends, so no screen has to.
    write_confirmed(e.mapping_path("portfolio"), "portfolio", {"UCID": None})
    src3 = _file(tmp_path / "A3.txt", {}, {"AgreementNo": "L4"})
    _wait(svc, svc.load_paths("eng", {**body, "paths": [str(src3)]}, None))
    after = {p.name for p in cache.iterdir()}
    assert len(after) == len(sqlkit.KEPT) and not after & made
    assert after == {p.name for p in sqlkit.prepare(e).values()}


def test_screens_that_need_the_fee_tables_together_make_them_once(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setattr(sqlkit, "KEEP_ROWS", 1)
    svc = Service(tmp_path / "ws")
    svc.create("eng")
    e = svc.eng("eng")
    ingest_file(e, _file(tmp_path / "A1.txt", {}), date(2026, 11, 30), report="portfolio")
    made, keep = [], sqlkit._keep
    monkeypatch.setattr(sqlkit, "_keep", lambda c, n, *a: (made.append(n), keep(c, n, *a)))
    with ThreadPoolExecutor(4) as pool:
        got = list(pool.map(lambda _: sqlkit.prepare(e), range(4)))
    assert made == list(sqlkit.KEPT) and all(g == got[0] for g in got)


def test_saving_the_settings_screen_keeps_the_categories(tmp_path):
    svc = Service(tmp_path / "ws")
    svc.create("eng")
    e = svc.eng("eng")
    ingest_file(e, _file(tmp_path / "A1.txt", {}), date(2026, 11, 30), report="portfolio")

    # Not mapped: the loan has no product and no fee, and is never taken as Other (F7).
    def fee():
        with connect(e) as con:
            return con.execute(
                "SELECT product_type, round(base_fee, 2) > 0 FROM v_fee_tranche"
            ).fetchall(), con.execute("SELECT fee_code FROM v_fee_recomputed").fetchall()

    assert fee() == ([("NOT MAPPED", False)], [])
    run_checks(e, ["DCI-02"])
    assert svc.overview("eng")["runs"][0]["categories_changed"] is False
    maps = {"portfolio.product_type": {"RLMS": "MFI"}}
    svc.save_categories("eng", {"maps": maps})
    assert svc.overview("eng")["runs"][0]["categories_changed"] is True

    d = svc.settings("eng")
    svc.save_settings("eng", {"settings": d["defaults"]})  # Restore defaults, then Save
    svc.save_settings("eng", {"settings": {**d["settings"], "categories": {}}})  # an old copy
    assert settings.load_settings(e)["categories"] == maps
    assert fee() == ([("MFI", True)], [("F1",)])


def test_portfolio_tests_read_only_what_the_file_holds(tmp_path):
    """The new Portfolio tests on the client's headings, with the live book from Type_New."""
    svc = Service(tmp_path / "ws")
    svc.create("eng")
    e = svc.eng("eng")
    src = _file(
        tmp_path / "A1.txt",
        {"Principal Paid": "49.50", "Gross_Loans_and_Advances": "955.50"},
        {"AgreementNo": "L2", "SANCTIONED_DATE": "2026-05-09 00:00:00"},
        {"AgreementNo": "L3", "MATURITY_DATE": "2029-05-04 00:00:00"},
        {"AgreementNo": "L4", "Principal Paid": "700", "AccountingIRR": ""},
        {"AgreementNo": "L5", "Type_New": "Writeoff_Sep25", "SANCTIONED_DATE": "2026-05-09"},
        {"AgreementNo": "L6", "Type_New": "ARC_Dec21", "DPD": "400"},
        {"AgreementNo": "L7", "Type_New": "LoanWoJun21"},
    )
    ingest_file(e, src, date(2026, 11, 30), report="portfolio", pii_key=b"k")
    book = next(c for c in svc.categories("eng") if c["key"] == "portfolio.book_status")
    likely = {v["value"]: v["likely"] for v in book["values"]}
    assert likely == {
        "CATEGORY ONE": None, "WRITEOFF_SEP25": "WRITTEN_OFF", "ARC_DEC21": "SOLD",
        "LOANWOJUN21": "WRITTEN_OFF",
    }  # fmt: skip
    refs = ["DTL-03", "DTL-04", "ATC-12", "ATC-13", "INT-03", "NPA-07"]
    before = run_checks(e, refs).results
    assert before["ATC-13"].status is CheckStatus.NOT_RUN  # the live book is not known yet
    assert before["NPA-07"].status is CheckStatus.NOT_RUN  # tagging date: a column with no value
    assert "empty" in before["NPA-07"].message
    maps = {
        "portfolio.book_status": {**likely, "CATEGORY ONE": "LIVE"},
        "portfolio.product_type": {"RLMS": "MFI"},
    }
    svc.save_categories("eng", {"maps": maps})
    got = run_checks(e, refs)
    assert got.flagged("DTL-03") == {"L2", "L5"} and got.flagged("DTL-04") == {"L3"}
    assert "L4" in got.flagged("ATC-12") and "L1" not in got.flagged("ATC-12")
    assert got.flagged("INT-03") == {"L4"}
    assert got.flagged("ATC-13") == {"2026-11-30|WRITTEN_OFF|MFI"}
    with connect(e) as con:
        live, std = con.execute(
            "SELECT count(*) FILTER (WHERE is_live), count(*) FILTER (WHERE is_standard) "
            "FROM v_portfolio"
        ).fetchall()[0]
        assert (live, std) == (4, 4)
        assert con.execute("SELECT closing_std, gnpa_pos, wo_pos FROM v_tranche").fetchall() == [
            (4 * 950.5, 0, 2 * 950.5)
        ]


def test_more_portfolio_tests(tmp_path):
    svc = Service(tmp_path / "ws")
    svc.create("eng")
    e = svc.eng("eng")
    own = {
        "ORIGINAL_TENURE": "104",
        "EMI_FREQUENCY": "W",
        "AccountingIRR": "24",
        "DPD": "0",
        "Total POS": "750",
        "Principal Paid": "250",
        "Interest Paid": "110",
    }  # on schedule
    rows = [{**own, "AgreementNo": f"L{i:03d}", "CustomerID": f"C{i:03d}"} for i in range(100, 160)]
    rows += [
        # Given in May 2025, 104 weeks: about 81 instalments due, but almost nothing repaid.
        {**own, "AgreementNo": "L201", "CustomerID": "C201", "Total POS": "950",
         "Interest Paid": "10",
         "DisbursalDate": "2025-05-05 00:00:00",
         "MATURITY_DATE": "2027-05-03 00:00:00"},
        {**own, "AgreementNo": "L202", "CustomerID": "C202", "DPD": "190", "Principal Paid": "0"},
        {**own, "AgreementNo": "L203", "CustomerID": "C203", "DISBURSEDAMOUNT": "250000"},
        {**own, "AgreementNo": "X-1", "CustomerID": "C204", "Loan_Status": "NORmal"},
        # A new loan in October to the customer who has not paid since May.
        {**own, "AgreementNo": "L205", "CustomerID": "C202",
         "DisbursalDate": "2026-10-05 00:00:00"},
        {**own, "AgreementNo": "L206", "CustomerID": "C206", "Type_New": "Writeoff_Mar26",
         "DPD": "300"},
    ]  # fmt: skip
    rows += [
        {**own, "AgreementNo": f"L{i}", "CustomerID": "C300", "BranchID": "B2", "DPD": "88"}
        for i in range(300, 312)
    ]
    src = _file(tmp_path / "A1.txt", *rows)
    ingest_file(e, src, date(2026, 11, 30), report="portfolio", pii_key=b"k")
    maps = {
        "portfolio.book_status": {"CATEGORY ONE": "LIVE", "WRITEOFF_MAR26": "WRITTEN_OFF"},
        "portfolio.product_type": {"RLMS": "MFI"},
    }
    svc.save_categories("eng", {"maps": maps})
    refs = ["DCI-05", "DCI-06", "DCI-07", "DTL-07", "ATC-14", "INT-04", "NPA-09", "NPA-10",
            "NPA-11", "NPA-12", "DBR-02", "DBR-07", "DBR-08", "DBR-09"]  # fmt: skip
    got = run_checks(e, refs, params={"DCI-07": {"max_share_pct": 2}})
    failed = {r: x.message for r, x in got.results.items() if x.status is CheckStatus.FAILED}
    assert not failed
    assert {"portfolio.mob", "portfolio.scheme_id"} <= got.flagged("DCI-05")
    assert got.flagged("DCI-06") == {"portfolio.loan_status|NORMAL"}
    assert got.flagged("DCI-07") == {"X-1"}
    # Given in May 2026, after its write-off month, and only 56 DPD at the end of that month.
    assert got.flagged("DTL-07") == {"L206", "2026-11-30|Writeoff_Mar26"}
    assert got.flagged("ATC-14") == {"L203"}
    assert "L201" in got.flagged("INT-04") and "L201" in got.flagged("NPA-09")
    assert "L150" not in got.flagged("INT-04") | got.flagged("NPA-09")
    assert got.flagged("NPA-10") == {"B2|2026-11-30"}
    assert got.flagged("DBR-02") == {"B2|2026-05-31"} or not got.flagged("DBR-02")
    assert "L202" in got.flagged("DBR-08") and got.flagged("DBR-09") == {"L205"}
    # A customer's exception shows the customer's loans in the report file.
    out = svc.export("eng", {"kind": "xlsx", "run_id": got.run_id})
    if "job" in out:
        _wait(svc, out["job"])
    folder = next((e.root / "exports").rglob("*_csv"))
    files = list(folder.rglob("Portfolio file*.csv"))
    assert files, sorted(str(p) for p in (e.root / "exports").rglob("*"))
    with files[0].open(encoding="utf-8-sig") as fh:
        seen = [r for r in csv.DictReader(fh) if r["Analytics Code"] == "DBR-07"]
    assert seen and all(r["LAN"] and r["Customer ID"] for r in seen)


def test_a_rebuild_that_changes_nothing_is_skipped(e, tmp_path):
    ingest_file(e, _file(tmp_path / "A1.txt", {}), date(2026, 11, 30), report="portfolio")
    before = Manifest.read(e).current_loads("portfolio")[0]
    (same,) = confirm_mappings(e, "portfolio", {})
    assert same.silver_path == before.silver_path
    # With the key the names, left blank until now, are filled: that is a change.
    (filled,) = confirm_mappings(e, "portfolio", {}, pii_key=b"k")
    assert filled.silver_path != before.silver_path and "customer_name" not in filled.blank_columns
