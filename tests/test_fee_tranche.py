"""The BC fee by tranche (branch x disbursement month) on synthetic numbers: average
Standard AUM excludes NPA and written-off loans, written-off POS counts in 90+ DPD %, and
the first month's opening Standard POS is its closing."""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

import pytest

from bcfee.intake import ingest_file
from bcfee.reporting import portfolio as pf
from bcfee.storage import Engagement

MAY, JUN = date(2026, 5, 31), date(2026, 6, 30)
# lan, branch, product, disbursed, May POS, June POS, June DPD, written off in June
LOANS = [
    ("L1", "B001", "MFI", 700_000, 600_000, 500_000, 0, False),
    ("L2", "B001", "MFI", 200_000, 150_000, 20_000, 120, False),  # NPA in June
    ("L3", "B001", "MFI", 100_000, 80_000, 10_000, 400, True),  # written off in June
    ("L4", "B002", "BSS", 400_000, 300_000, 260_000, 0, False),
]


def _write(path: Path, rows: list[dict]) -> Path:
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return path


@pytest.fixture
def con(tmp_path):
    e = Engagement.create(tmp_path / "eng")
    dis = [
        dict(lan=lan, customer_id="C" + lan, branch_code=br, product_type=p,
             disbursement_date="2026-01-15", disbursement_amount=amt)
        for lan, br, p, amt, *_ in LOANS
    ]  # fmt: skip
    for month in (MAY, JUN):
        rows = []
        for lan, br, p, amt, may, jun, dpd, wo in LOANS:
            june = month == JUN
            rows.append(
                dict(report_month=month.isoformat(), lan=lan, customer_id="C" + lan,
                     branch_code=br, product_type=p, disbursement_date="2026-01-15",
                     disbursement_amount=amt, closing_pos=jun if june else may,
                     dpd=dpd if june else 0,
                     asset_class="NPA" if june and dpd > 90 else "STANDARD",
                     write_off_flag="Y" if june and wo else "N")
            )  # fmt: skip
        f = _write(tmp_path / f"Portfolio_{month}.csv", rows)
        ingest_file(e, f, month, report="portfolio", pii_key=b"k")
    f = _write(tmp_path / "Disbursement register.csv", dis)
    ingest_file(e, f, JUN, report="disbursements", pii_key=b"k")
    c = pf.connect(e)
    yield c
    c.close()


def test_fee_by_tranche(con):
    df = pf.fee_by_tranche(con, JUN).set_index("branch_code")
    b1 = df.loc["B001"]
    assert b1.disb_month == "2026-01" and b1.loans == 3 and b1.days == 30
    # Standard only: L1 (L2 is NPA and L3 written off in June)
    assert b1.opening_std == 600_000 + 150_000 + 80_000  # all standard in May
    assert b1.closing_std == 500_000
    assert b1.avg_std == 665_000
    assert b1.gnpa_pos == 20_000 and b1.wo_pos == 10_000 and b1.pos_90 == 30_000
    assert b1.dpd90_pct == pytest.approx(3.0)  # 30,000 / 10,00,000 -> slab 3-4%
    assert b1.base_pct == 6.75 and b1.perf_pct == 0.50
    assert b1.base_fee == pytest.approx(round(665_000 * 6.75 / 100 * 30 / 365, 2))
    assert b1.perf_fee == pytest.approx(round(665_000 * 0.50 / 100 * 30 / 365, 2), abs=0.01)
    assert b1.total_fee == pytest.approx(b1.base_fee + b1.perf_fee)
    b2 = df.loc["B002"]
    assert b2.product_type == "BSS" and b2.base_pct == 8 and b2.perf_pct == 1.25
    assert b2.avg_std == 280_000


def test_first_month_opening_is_closing(con):
    df = pf.fee_by_tranche(con, MAY).set_index("branch_code")
    assert df.loc["B002"].opening_std == df.loc["B002"].closing_std == 300_000
    assert df.loc["B001"].avg_std == 830_000 and df.loc["B001"].days == 31
