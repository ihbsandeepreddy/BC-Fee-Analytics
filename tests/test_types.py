from datetime import date, datetime
from decimal import Decimal

import pytest

from bcfee.types import (
    EXCEL_SERIAL,
    DataType,
    cast_sql,
    detect_date_format,
    physical_type,
)


def cast(con, raw, dtype, name="col", fmt=None):
    expr = cast_sql("v", dtype, name, fmt)
    return con.execute(f"SELECT {expr} FROM (SELECT ?::VARCHAR AS v)", [raw]).fetchall()[0][0]


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("1,00,000.50", Decimal("100000.50")),
        ("100000", Decimal("100000.00")),
        ("(1,234.5)", Decimal("-1234.50")),
        ("-250", Decimal("-250.00")),
        ("₹ 5,000", Decimal("5000.00")),
        ("Rs. 75", Decimal("75.00")),
        ("INR 10", Decimal("10.00")),
        ("1,500.00 Cr", Decimal("-1500.00")),
        ("1500cr.", Decimal("-1500.00")),
        ("(1,500) Cr", Decimal("-1500.00")),  # brackets and Cr: still one credit
        ("-1500 Cr", Decimal("-1500.00")),
        ("₹ 2,000 CR", Decimal("-2000.00")),
        ("1500Dr", Decimal("1500.00")),
        ("1500 DR.", Decimal("1500.00")),
        ("1.5E+07", Decimal("15000000.00")),
        ("12.345", Decimal("12.35")),
        ("", None),
        ("  ", None),
        ("NA", None),
        ("-", None),
        ("abc", None),
    ],
)
def test_amount(con, raw, expected):
    assert cast(con, raw, DataType.AMOUNT) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("12.5", Decimal("12.5")),
        ("12.5%", Decimal("12.5")),
        (" 9 % ", Decimal("9")),
        ("0.125", Decimal("0.125")),
        ("x", None),
    ],
)
def test_rate(con, raw, expected):
    assert cast(con, raw, DataType.RATE) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [("12", 12), ("1,200", 1200), ("12.0", 12), ("12.5", None), ("abc", None), ("", None)],
)
def test_integer(con, raw, expected):
    assert cast(con, raw, DataType.INTEGER, "dpd") == expected


def test_integer_overflow_rejected_for_int32(con):
    assert cast(con, "99999999999", DataType.INTEGER, "dpd") is None
    assert cast(con, "99999999999", DataType.INTEGER, "record_count") == 99999999999


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Y", True),
        ("yes", True),
        ("1", True),
        ("True", True),
        ("T", True),
        ("N", False),
        ("No", False),
        ("0", False),
        ("false", False),
        ("maybe", None),
    ],
)
def test_flag(con, raw, expected):
    assert cast(con, raw, DataType.FLAG) == expected


def test_code_and_text(con):
    assert cast(con, "  twl   new ", DataType.CODE) == "TWL NEW"
    assert cast(con, "  Ramesh Kumar ", DataType.TEXT) == "Ramesh Kumar"
    # NFC: decomposed e + combining acute becomes the single code point.
    assert cast(con, "Café", DataType.TEXT) == "Café"


@pytest.mark.parametrize(
    "raw,fmt,expected",
    [
        ("05-11-2026", "%d-%m-%Y", date(2026, 11, 5)),
        ("05/11/2026", "%d-%m-%Y", date(2026, 11, 5)),  # sibling separator
        ("2026-11-05", "%d-%m-%Y", date(2026, 11, 5)),  # ISO always accepted
        ("05-Nov-26", "%d-%b-%y", date(2026, 11, 5)),
        ("46331", EXCEL_SERIAL, date(2026, 11, 5)),
        ("31-02-2026", "%d-%m-%Y", None),  # impossible date
        ("01-01-2999", "%d-%m-%Y", None),  # outside 1900-2100
        ("garbage", "%d-%m-%Y", None),
    ],
)
def test_date(con, raw, fmt, expected):
    assert cast(con, raw, DataType.DATE, "disbursement_date", fmt) == expected


def test_timestamp(con):
    got = cast(con, "05-11-2026 14:30:00", DataType.DATE, "event_timestamp", "%d-%m-%Y %H:%M:%S")
    assert got == datetime(2026, 11, 5, 14, 30)


def test_detect_date_format_prefers_day_first(con):
    # Every value is valid both day-first and month-first: day-first wins the tie.
    assert detect_date_format(con, ["01/02/2026", "03/04/2026"]) == "%d/%m/%Y"
    # 13/25 only parse month-first? No: 25 cannot be a month, so day-first still wins.
    assert detect_date_format(con, ["05/11/2026", "25/12/2026"]) == "%d/%m/%Y"
    # Month-first only wins when it parses strictly more.
    assert detect_date_format(con, ["12/25/2026", "11/30/2026"]) == "%m/%d/%Y"
    assert detect_date_format(con, ["05-Nov-2026"]) == "%d-%b-%Y"
    assert detect_date_format(con, ["46331", "46332"]) == EXCEL_SERIAL
    assert detect_date_format(con, ["", "NA"]) is None


def test_physical_types():
    assert physical_type("Amount", "x") == "DECIMAL(18,2)"
    assert physical_type("Rate", "x") == "DECIMAL(9,4)"
    assert physical_type("Date", "sanction_date") == "DATE"
    assert physical_type("Date", "event_timestamp") == "TIMESTAMP"
    assert physical_type("Integer", "dpd") == "INTEGER"
    assert physical_type("Integer", "record_count") == "BIGINT"
    assert physical_type("Flag", "x") == "BOOLEAN"
    assert physical_type("Code", "x") == "VARCHAR"
    assert physical_type("Text", "x") == "VARCHAR"


def test_detect_two_digit_year_format(con):
    from bcfee.types import detect_date_format

    assert detect_date_format(con, ["01-Jul-26", "15-Aug-26"]) == "%d-%b-%y"
    assert detect_date_format(con, ["01-Jul-2026"]) == "%d-%b-%Y"


def test_date_column_with_time_of_day(con):
    from bcfee.types import DataType, cast_sql, detect_date_format

    fmt = detect_date_format(con, ["01-Jul-2026 10:34:08", "02-Jul-2026 09:01:00"])
    assert fmt == "%d-%b-%Y %H:%M:%S"
    expr = cast_sql("v", DataType.DATE, "entry_date", fmt)
    got = con.execute(f"SELECT {expr} FROM (SELECT '01-Jul-2026 10:34:08' AS v)").fetchall()
    assert str(got[0][0]) == "2026-07-01"
