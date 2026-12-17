"""The fee grid as SQL macros, checked against values worked by hand from the grid."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from bcfee.feegrid import FEE_CODES, load_grid, macros_sql, stream_names


@pytest.fixture
def grid_con(con):
    for stmt in macros_sql():
        con.execute(stmt)
    return con


def one(con, expr: str):
    return con.execute(f"SELECT {expr}").fetchall()[0][0]


def test_streams_are_f1_to_f9():
    assert FEE_CODES == tuple(f"F{i}" for i in range(1, 10))
    names = stream_names()
    assert names["F1"] == "F1 MFI & BMS AUM fee"
    assert names["F9"] == "F9 Complaint clawback"
    assert load_grid()["effective_from"] == date(2026, 1, 1)


def test_base_rates(grid_con):
    assert [one(grid_con, f"base_rate_pct('{p}')") for p in ("MFI", "BMS", "BSS", "OTHER")] == [
        Decimal("6.75"), Decimal("6.75"), Decimal("8.00"), Decimal("9.00"),
    ]  # fmt: skip
    assert one(grid_con, "base_rate_pct('XYZ')") is None
    # 1 crore average Standard AUM of MFI for a 30-day month: 1,00,00,000 x 6.75% x 30 / 365
    fee = one(grid_con, "CAST(10000000 * base_rate_pct('MFI') / 100 * 30 / 365 AS DECIMAL(18,2))")
    assert fee == Decimal("55479.45")


@pytest.mark.parametrize(
    ("ratio", "fee", "slab"),
    [(0.0, 1.25, 1), (0.99, 1.25, 1), (1.0, 1.00, 2), (2.5, 0.75, 3), (3.99, 0.50, 4),
     (4.5, 0.25, 5), (5.0, 0, 6), (12.0, 0, 6)],
)  # fmt: skip
def test_performance_slabs(grid_con, ratio, fee, slab):
    assert float(one(grid_con, f"perf_fee_pct({ratio})")) == fee
    assert one(grid_con, f"perf_slab({ratio})") == slab


@pytest.mark.parametrize(
    ("dpd", "who", "pct"),
    [(90, "BFIL", 0), (91, "BFIL", 25), (180, "BFIL_AGENCY", 25), (181, "BFIL", 30),
     (360, "BFIL", 30), (361, "BFIL", 35), (2000, "BFIL", 35), (120, "BANK_AGENCY", 10),
     (400, "BANK_AGENCY", 10), (None, "BFIL", 0)],
)  # fmt: skip
def test_collection_fee(grid_con, dpd, who, pct):
    d = "NULL" if dpd is None else dpd
    assert one(grid_con, f"coll_fee_pct({d}, '{who}')") == pct


def test_dpd_buckets(grid_con):
    got = [one(grid_con, f"dpd_bucket_of({d})") for d in (0, 60, 61, 90, 91, 180, 181, 360, 361)]
    assert got == ["0-60", "0-60", "61-90", "61-90", "91-180", "91-180", "181-360", "181-360",
                   ">360"]  # fmt: skip


def test_liability_fees(grid_con):
    assert one(grid_con, "account_fee('CA', NULL)") == 100
    assert one(grid_con, "account_fee('SA', 500)") == 25
    assert one(grid_con, "account_fee('RD', 500)") == 10
    assert float(one(grid_con, "account_fee('FD', 10000)")) == 50.0  # 0.5% of 10,000
    assert float(one(grid_con, "account_fee('FD', 50000)")) == 100.0  # capped at 100
    assert float(one(grid_con, "txn_fee(500)")) == 5.0  # 0.4% = 2, minimum 5
    assert float(one(grid_con, "txn_fee(2500)")) == 10.0
    assert float(one(grid_con, "txn_fee(10000)")) == 20.0  # 40, capped at 20


def test_insurance_scheme_and_clawback(grid_con):
    assert one(grid_con, "insurance_fee('CREDIT_SHIELD')") == 75
    assert one(grid_con, "insurance_fee('HOSPICASH')") == 75
    assert one(grid_con, "scheme_fee('APY', DATE '2026-08-10')") == 75
    assert one(grid_con, "scheme_fee('PMSBY', DATE '2026-08-10')") == 2
    pmjjby = [one(grid_con, f"scheme_fee('PMJJBY', DATE '2026-{m:02d}-15')") for m in (6, 9, 12)]
    assert pmjjby + [one(grid_con, "scheme_fee('PMJJBY', DATE '2027-03-15')")] == [41, 33, 22, 11]
    claw = [float(one(grid_con, f"clawback_pct({p})")) for p in (0.25, 0.26, 0.6, 0.8, 1.0, 1.5)]
    assert claw == [0, 0.25, 0.5, 0.75, 0.75, 1.0]
    assert [one(grid_con, f"clawback_slab({p})") for p in (0.1, 0.3, 1.2)] == [0, 1, 4]
    assert one(grid_con, "charges_share_pct()") == 50
