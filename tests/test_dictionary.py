from collections import Counter
from datetime import date
from decimal import Decimal

import openpyxl
import pyarrow as pa
import pytest
from pydantic import ValidationError

from bcfee.dictionary import PII_COLUMNS, Required, normalise_header, slugify
from bcfee.dictionary.builder import (
    DEFAULT_NAMES,
    DictionaryError,
    parse_format,
    read_workbook,
    to_yaml,
    validate,
)
from bcfee.types import DataType


def test_committed_dictionary_matches_the_standard_columns(dictionary):
    """Counts from the "Reports & Columns" sheet of the A4A workbook (11 reports, 100 rows)
    plus the fee ledger and control totals the fee tests need."""
    assert len(dictionary.reports) == 13
    assert [r.number for r in dictionary.reports] == [str(i) for i in range(1, 12)] + ["GL", "CT"]
    rows = [c for r in dictionary.reports for c in r.columns if c.origin == "standard"]
    assert len(rows) == 100
    assert len({c.name for c in rows}) == 73
    assert Counter(c.data_type.value for c in rows) == {
        "Text": 45,
        "Date": 16,
        "Code": 16,
        "Amount": 13,
        "Flag": 7,
        "Integer": 3,
    }
    assert Counter(c.required.value for c in rows) == {"N": 55, "Y": 27, "Key": 18}
    assert dictionary.reports[0].name == "Portfolio file"
    assert dictionary.reports[10].name == "Complaints registers"


def test_committed_dictionary_is_valid(dictionary):
    validate(dictionary)  # raises on alias or type conflicts


def test_every_report_has_columns_and_a_key(dictionary):
    for r in dictionary.reports:
        assert r.columns, r.name
        assert r.key_columns, r.name


def test_lookup_by_name_slug_and_number(dictionary):
    assert dictionary.report("Portfolio file").slug == "portfolio"
    assert dictionary.report("portfolio").number == "1"
    assert dictionary.report("4").slug == "collections"
    assert dictionary.report("gl").slug == "fee_ledger"
    assert dictionary.report("Write-off / restructure / transfer lists").slug == "loan_events"
    with pytest.raises(KeyError):
        dictionary.report("Nope")


def test_pii_tags(dictionary):
    tagged = {c.name for c in dictionary.standard_columns.values() if c.pii}
    assert tagged == set(PII_COLUMNS) == {"customer_name", "employee_name"}
    assert dictionary.report("customer_master").column("customer_name").physical_type == "VARCHAR"
    # KYC, mobile and bank account numbers arrive masked and stay usable for matching
    assert not dictionary.report("customer_master").column("kyc_number_masked").pii


def test_allowed_values_and_scope(dictionary):
    pf = dictionary.report("portfolio")
    assert pf.column("product_type").allowed_values == ("MFI", "BMS", "BSS", "OTHER")
    assert pf.column("closing_pos").procedure_refs  # used by tests
    assert {c.scope.value for r in dictionary.reports for c in r.columns} <= {
        "A4A",
        "A4B",
        "Both",
        "None",
    }
    assert "FBF-05" in dictionary.report("collections").column("collected_by").procedure_refs


def test_alias_index(dictionary):
    assert dictionary.alias_index["loan account no"] == "lan"
    assert dictionary.alias_index["pos"] == "closing_pos"


def test_normalise_header():
    assert normalise_header(" Loan  Account No. ") == "loan account no"
    assert normalise_header("LOAN_ACCOUNT_NO") == "loan account no"
    assert normalise_header("Fee %") == "fee pct"
    assert slugify("Write-off / restructure / transfer lists") == (
        "write_off_restructure_transfer_lists"
    )


def test_parse_format():
    assert parse_format("Date (DD-MM-YYYY)") == (DataType.DATE, ())
    assert parse_format("Number, 2 decimals (₹)") == (DataType.AMOUNT, ())
    assert parse_format("Whole number") == (DataType.INTEGER, ())
    assert parse_format("Y / N") == (DataType.FLAG, ())
    assert parse_format("Text: MFI / BMS / BSS") == (DataType.CODE, ("MFI", "BMS", "BSS"))
    assert parse_format("Text: 0-60 / 61-90 / >180") == (DataType.CODE, ("0-60", "61-90", ">180"))
    # free text among the values: any value is allowed
    assert parse_format("Text: PROCESSING_FEE / name of other charge") == (DataType.CODE, ())
    assert parse_format("Time (HH:MM:SS)") == (DataType.TEXT, ())


def test_arrow_schema_and_pydantic_model(dictionary):
    pf = dictionary.report("portfolio")
    schema = pf.arrow_schema()
    assert schema.field("lan").type == pa.string()
    assert schema.field("report_month").type == pa.date32()
    assert schema.field("closing_pos").type == pa.decimal128(18, 2)
    assert schema.field("dpd").type == pa.int32()
    assert schema.field("write_off_flag").type == pa.bool_()
    Row = pf.pydantic_model()
    row = Row(lan="L1", report_month=date(2027, 3, 31), closing_pos=Decimal("10.00"))
    assert row.dpd is None
    with pytest.raises(ValidationError):
        Row(report_month=date(2027, 3, 31))  # Key column lan missing


HEAD = [
    "Sl No.",
    "Type",
    "Report Description",
    "Standard Column Name",
    "Meaning",
    "Format / allowed values",
    "Core / Additional",
    "Key",
]


def _workbook(path, extra=(), drop=None, program=()):
    """A small standard-columns workbook: one key column per report plus ``extra`` rows
    (number, column, format, core, key) and an A4A sheet with ``program`` rows (code,
    columns used)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Reports & Columns"
    ws.append(["Standard column names"])
    ws.append([])
    ws.append(HEAD)
    rows = [(n, "KEY_" + n if n != "1" else "LAN", "Text", "Core", "Yes") for n in DEFAULT_NAMES]
    rows += list(extra)
    for num, col, fmt, core, key in rows:
        if num == drop:
            continue
        ws.append([num, "Monthly", DEFAULT_NAMES.get(num, num), col, col.title(), fmt, core, key])
    a4a = wb.create_sheet("A4A")
    a4a.append(["Analytics Code", "Types of Analytics", "Columns Used"])
    for code, used in program:
        a4a.append([code, "1. Data Completeness & Integrity", used])
    wb.save(path)
    return path


def test_builder_reads_a_workbook(tmp_path):
    extra = [
        ("1", "CLOSING_POS", "Number, 2 decimals (₹)", "Core", "No"),
        ("1", "PRODUCT_TYPE", "Text: MFI / BMS", "Additional", "No"),
        ("2", "CUSTOMER_NAME", "Text", "Core", "No"),
    ]
    path = _workbook(tmp_path / "w.xlsx", extra, program=[("DCI-01", "[1] LAN, CLOSING_POS")])
    d = read_workbook(path)
    assert [r.slug for r in d.reports][:3] == ["portfolio", "customer_master", "disbursements"]
    pf = d.report("Portfolio file")
    assert pf.column("lan").required is Required.KEY
    assert pf.column("closing_pos").required is Required.YES
    assert pf.column("product_type").required is Required.NO
    assert pf.column("product_type").allowed_values == ("MFI", "BMS")
    assert pf.column("closing_pos").procedure_refs == ("DCI-01",)
    assert pf.column("closing_pos").scope.value == "A4A"
    assert pf.column("product_type").scope.value == "None"  # no test uses it
    assert "POS" in pf.column("closing_pos").aliases  # from aliases.yaml
    assert d.report("customer_master").column("customer_name").pii
    assert d.report("fee_ledger").column("fee_amount").origin == "extension"
    assert "physical_type: DECIMAL(18,2)" in to_yaml(d)


def test_builder_rejects_type_conflicts(tmp_path):
    bad = [("1", "CLOSING_POS", "Number", "Core", "No"), ("3", "CLOSING_POS", "Text", "Core", "No")]
    with pytest.raises(DictionaryError, match="closing_pos: type"):
        read_workbook(_workbook(tmp_path / "w.xlsx", bad))


def test_builder_rejects_unknown_and_missing_reports(tmp_path):
    with pytest.raises(DictionaryError, match="unknown report number '12'"):
        read_workbook(_workbook(tmp_path / "w.xlsx", [("12", "X", "Text", "Core", "Yes")]))
    with pytest.raises(DictionaryError, match="reports missing"):
        read_workbook(_workbook(tmp_path / "w2.xlsx", drop="7"))


def test_extension_reports(dictionary):
    """The fee ledger and control totals are kept in data/extensions.yaml."""
    ext = {r.slug for r in dictionary.reports if any(c.origin == "extension" for c in r.columns)}
    assert ext == {"fee_ledger", "control_totals"}
    gl = dictionary.report("fee_ledger")
    assert gl.key_columns == ("entry_id",)
    assert gl.column("fee_code").allowed_values[:2] == ("F1", "F2")
    assert gl.column("fee_amount").physical_type == "DECIMAL(18,2)"
