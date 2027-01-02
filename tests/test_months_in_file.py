"""One month or several months in a file: the choice on Load data."""

from datetime import date

import pytest

from bcfee.api import Service
from bcfee.intake import ingest_file
from bcfee.intake.pipeline import LoadRefused
from bcfee.storage import files
from tests.test_run_files import _file

OCT, NOV, DEC = date(2026, 10, 31), date(2026, 11, 30), date(2026, 12, 31)
HEAD = "Loan Account No,Customer ID,Branch Code,Product Type,Disbursement Date,Loan Amount\n"


@pytest.fixture
def svc(tmp_path):
    s = Service(tmp_path / "ws")
    s.create("eng", {})
    return s, s.eng("eng"), tmp_path


def _disb(tmp, name, **days):
    """A Disbursement file with so many loans on each day (``d01102026=5``)."""
    rows, n = [], 0
    for day, count in days.items():
        d = f"{day[1:3]}-{day[3:5]}-{day[5:]}"
        for _ in range(count):
            n += 1
            rows.append(f"{name}{n},C{n},B1,MFI,{d},30000")
    p = tmp / f"{name}.csv"
    p.write_text(HEAD + "\n".join(rows) + "\n")
    return p


def _load(e, p, as_on, first=None, **kw):
    return ingest_file(e, p, as_on, report="disbursements", from_month=first, **kw)


def test_several_months_in_one_register(svc):
    s, e, tmp = svc
    p = _disb(tmp, "two", d05102026=40, d06112026=50, d30092026=1)
    rec = _load(e, p, NOV, date(2026, 10, 1))
    assert rec.months == {"2026-09-30": 1, "2026-10-31": 40, "2026-11-30": 50}
    assert files.main_months(e, rec) == ["2026-10-31", "2026-11-30"]
    assert [w for w in rec.warnings if "outside" in w] == [
        "months in the file: 1 rows are dated outside Oct 2026 to Nov 2026"
    ]
    (f,) = s.files("eng")["files"]
    assert f["months"] == ["2026-10-31", "2026-11-30"]
    # a November file beside it would count November twice
    _load(e, _disb(tmp, "nov", d07112026=20), date(2026, 11, 29), NOV)
    (c,) = s.files("eng")["clashes"]
    assert c["month"] == "2026-11-30" and c["report"] == "disbursements"


def test_the_choice_can_be_made_after_the_load(svc):
    _, e, tmp = svc
    p = _disb(tmp, "two", d05102026=40, d06112026=50)
    rec = _load(e, p, NOV)  # as before the choice existed
    assert rec.from_month is None and not any("months in" in w for w in rec.warnings)
    one = _load(e, p, NOV, NOV)
    assert one.load_id == rec.load_id
    assert any("also holds Oct 2026 (40 rows)" in w for w in one.warnings)
    several = _load(e, p, NOV, OCT.replace(day=1))  # the same file: nothing is read again
    assert several.load_id == rec.load_id and several.silver_version == 1
    assert not any("months in" in w for w in several.warnings)


def test_wrong_months_stop_the_load(svc):
    _, e, tmp = svc
    p = _disb(tmp, "oct", d05102026=40)
    with pytest.raises(LoadRefused, match="for October 2026"):
        _load(e, p, NOV, NOV)
    with pytest.raises(LoadRefused, match="Nov 2026 to Dec 2026"):
        _load(e, p, DEC, NOV)
    rec = _load(e, p, DEC, OCT)
    assert "months in the file: no row is dated Nov 2026, Dec 2026" in rec.warnings


def test_portfolio_of_two_months(svc):
    s, e, tmp = svc
    a = _file(tmp, 1, "sep.csv")
    b = _file(tmp, 2, "oct.csv").read_text().splitlines()[1:]
    both = tmp / "both.csv"
    both.write_text(a.read_text().rstrip("\n") + "\n" + "\n".join(b) + "\n")
    with pytest.raises(LoadRefused, match="Several months in the file"):
        ingest_file(e, both, OCT, report="portfolio", from_month=OCT)
    rec = ingest_file(e, both, OCT, report="portfolio", from_month=date(2026, 9, 1))
    assert list(rec.months) == ["2026-09-30", "2026-10-31"]


def test_first_month_from_the_screen(svc):
    s, _, _ = svc
    opts = s._load_opts({"tape": "2026-11-30", "from_month": "2026-10-01"})
    assert opts["from_month"] == date(2026, 10, 1)
    with pytest.raises(Exception, match="after its last month"):
        s._load_opts({"tape": "2026-10-31", "from_month": "2026-11-01"})
