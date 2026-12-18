"""Dashboards: portfolio queries, chart specs and a smoke run of every page."""

from __future__ import annotations

from datetime import date

import pytest

pd = pytest.importorskip("pandas")
alt = pytest.importorskip("altair")
pytest.importorskip("streamlit")

from bcfee import review  # noqa: E402
from bcfee.reporting import load_run  # noqa: E402
from bcfee.reporting import portfolio as pf  # noqa: E402
from bcfee.schemas import Disposition  # noqa: E402
from bcfee.storage import Engagement  # noqa: E402
from bcfee.ui import charts  # noqa: E402

from .conftest import write_csv  # noqa: E402
from .test_checks_engine import _spec  # noqa: E402

APP = __import__("pathlib").Path(__file__).resolve().parents[1] / "src" / "bcfee" / "ui" / "app.py"


@pytest.fixture(scope="module")
def book(tmp_path_factory):
    """The demo engagement: a synthetic BC book of 1,000 loans run through all 78 tests."""
    from bcfee import workflow

    e, s = workflow.run_demo(tmp_path_factory.mktemp("ws"), "demo", loans=1000, seed=12)
    return e, s


def test_portfolio_queries(book):
    e, _ = book
    con = pf.connect(e)
    months = pf.months(con)
    assert months[0] == date(2026, 3, 31) and months[-1] == date(2027, 3, 31)
    aum = pf.aum_trend(con)
    # XYZ is the planted product code that DCI-03 reports
    assert set(aum["product"]) == {"MFI", "BMS", "BSS", "OTHER", "XYZ"}
    assert (aum.avg_std_aum > 0).all()
    dpd = pf.dpd_mix(con)
    mar = dpd[dpd.month == pd.Timestamp("2027-03-31")]
    assert "Current" in set(mar.bucket) and abs(mar.share_pct.sum() - 100) < 1e-9
    npa = pf.npa_trend(con)
    assert npa.npa_pct.between(0, 100).all()
    fees = pf.fee_comparison(con)
    assert set(fees.fee_code) == {f"F{i}" for i in range(1, 10)}
    summ = pf.fee_summary(con).set_index("fee_code")
    # the planted ledger over-books F1 by 80,000 (Sep) and F2 by 30,000 (Nov)
    assert round(summ.loc["F1", "difference"]) == 80000
    assert round(summ.loc["F2", "difference"]) == 30000
    assert round(summ.loc["F3", "difference"]) == 0
    col = pf.collections_90(con)
    assert {"BFIL", "BANK_AGENCY"} <= set(col.collected_by)
    comp = pf.complaint_rate(con)
    assert len(comp) == 4 and (comp.customers > 0).all()
    lan = pf.loan_dimensions(con).lan.iloc[0]
    assert pf.loan_profile(con, lan)["lan"] == lan
    assert len(pf.loan_history(con, lan)) >= 1
    assert "receipt_id" in pf.loan_receipts(con, lan).columns
    rd = pf.readiness(e).set_index("slug")
    assert rd.received.all() and rd.loc["portfolio", "tapes"] == 1
    exc = pf.exceptions_frame(con, load_run(e).exceptions)
    assert {"product", "branch", "agent", "employee"} <= set(exc.columns)
    assert exc.branch.notna().any() and exc.agent.notna().any() and exc.employee.notna().any()
    con.close()


def test_charts_build(book):
    e, _ = book
    con = pf.connect(e)
    aum = pf.aum_trend(con)
    sc = charts.product_scale(list(aum["product"].unique()))
    fees = pf.fee_comparison(con)
    specs = [
        charts.aum_chart(aum, sc),
        charts.npa_chart(pf.npa_trend(con), sc),
        charts.fee_chart(fees[(fees.fee_code == "F1") & fees.booked.notna()], "F1"),
        charts.overdue_chart(pf.dpd_mix(con)),
        charts.collections_chart(pf.collections_90(con)),
        charts.complaint_chart(pf.complaint_rate(con)),
        charts.ranked_bars(pd.DataFrame({"g": ["a", "b"], "n": [1, 2]}), "g", "n", "t", "n"),
        charts.history_chart(
            pf.loan_history(con, pf.loan_dimensions(con).lan.iloc[0]), "dpd", "DPD"
        ),  # fmt: skip
    ]
    for c in specs:
        assert c.to_dict()
    # a product keeps its colour whatever subset is shown
    assert sc.domain == ["BMS", "BSS", "MFI", "OTHER", "XYZ"]
    assert sc.range[:2] == charts.CATEGORICAL[:2]
    con.close()


PAGES = [
    "start", "load_data", "mapping", "readiness", "check_runs", "home", "explorer", "portfolio",
    "outputs",
]  # fmt: skip


@pytest.mark.parametrize("page", PAGES)
def test_every_page_renders(book, monkeypatch, page):
    from streamlit.testing.v1 import AppTest

    e, s = book
    ex = load_run(e).exceptions
    ref, ent = ex.column("check_ref")[0].as_py(), ex.column("entity_id")[0].as_py()
    review.record(e, [(ref, ent)], Disposition.EXPLAINED, "AB")
    monkeypatch.setenv("BCFEE_ENGAGEMENT", str(e.root))
    monkeypatch.setenv("BCFEE_UI_PAGE", page)
    at = AppTest.from_file(str(APP), default_timeout=120)
    at.run()
    assert not at.exception, [x.value for x in at.exception]
    assert at.title


@pytest.mark.parametrize("page", PAGES)
def test_pages_without_an_engagement(tmp_path, monkeypatch, page):
    from streamlit.testing.v1 import AppTest

    monkeypatch.delenv("BCFEE_ENGAGEMENT", raising=False)
    monkeypatch.setenv("BCFEE_HOME", str(tmp_path / "ws"))
    monkeypatch.setenv("BCFEE_UI_PAGE", page)
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.run()
    assert not at.exception, [x.value for x in at.exception]


def test_ui_workflow_end_to_end(tmp_path, monkeypatch):
    """Create an engagement, load files from a folder, fix a mapping, run tests, export."""
    from streamlit.testing.v1 import AppTest

    monkeypatch.delenv("BCFEE_ENGAGEMENT", raising=False)
    monkeypatch.setenv("BCFEE_HOME", str(tmp_path / "ws"))
    root = tmp_path / "checks"
    _spec(root, "T-01").write_text(
        "-- requires: disbursements\nSELECT lan AS entity_id, disbursement_amount AS "
        "amount_at_risk FROM silver_disbursements WHERE disbursement_amount > 200\n"
    )
    monkeypatch.setenv("BCFEE_CHECKS_DIR", str(root))
    src = tmp_path / "client"
    src.mkdir()
    write_csv(
        src / "Disbursement register.csv",
        ["Loan Account No,Loan Amount,Disbursmnt Dt", "L1,100,01-07-2026", "L2,250,02-07-2026"],
    )

    monkeypatch.setenv("BCFEE_UI_PAGE", "start")
    at = AppTest.from_file(str(APP), default_timeout=120)
    at.run()
    at.text_input(key="pii_text").set_value("engagement-secret")
    next(t for t in at.text_input if t.label == "Name").set_value("bfil-fy27")
    next(b for b in at.button if b.label == "Create").click().run()
    assert not at.exception, [x.value for x in at.exception]
    eng = tmp_path / "ws" / "bfil-fy27"
    assert (eng / "manifest.json").exists()

    monkeypatch.setenv("BCFEE_UI_PAGE", "load_data")
    at = AppTest.from_file(str(APP), default_timeout=120)
    at.session_state["pii_text"] = "engagement-secret"
    at.run()
    path_box = next(t for t in at.text_input if t.label == "Folder path")
    path_box.set_value(str(src)).run()
    at.date_input(key="dir_tape").set_value(date(2027, 3, 31)).run()
    next(b for b in at.button if b.label == "Load selected files").click().run()
    assert not at.exception, [x.value for x in at.exception]
    assert any("1 of 1 file(s) loaded" in s.value for s in at.success)

    from bcfee import workflow
    from bcfee.storage import Manifest

    e = Engagement(eng)
    rec = Manifest.read(e).current_loads()[0]
    assert {m.source: m.method for m in rec.mapping}["Disbursmnt Dt"] == "fuzzy"
    assert workflow.key_status(e, b"engagement-secret") == "match"
    assert workflow.key_status(e, b"typo") == "mismatch"

    monkeypatch.setenv("BCFEE_UI_PAGE", "mapping")
    at = AppTest.from_file(str(APP), default_timeout=120)
    at.session_state["pii_text"] = "engagement-secret"
    at.run()
    next(b for b in at.button if b.label == "Save mapping and rebuild").click().run()
    assert not at.exception, [x.value for x in at.exception]
    rec = Manifest.read(e).current_loads()[0]
    assert {m.source: m.method for m in rec.mapping}["Disbursmnt Dt"] == "confirmed"

    monkeypatch.setenv("BCFEE_UI_PAGE", "check_runs")
    at = AppTest.from_file(str(APP), default_timeout=120)
    at.run()
    next(b for b in at.button if b.label == "Run tests").click().run()
    assert not at.exception, [x.value for x in at.exception]
    assert len(list((eng / "results").glob("run_id=*"))) == 1

    monkeypatch.setenv("BCFEE_UI_PAGE", "outputs")
    at = AppTest.from_file(str(APP), default_timeout=120)
    at.run()
    next(b for b in at.button if b.label.startswith("Export working papers")).click().run()
    assert not at.exception, [x.value for x in at.exception]
    exports = workflow.list_exports(e)
    assert [p.suffix for p in exports if p.is_file()] == [".xlsx"]
    assert [p.name.endswith("_csv") for p in exports if p.is_dir()] == [True]


def test_mapping_page_shows_columns_when_all_matched(book, monkeypatch):
    """Exact matches only: the page still lists every loaded column (toggle starts off)."""
    from streamlit.testing.v1 import AppTest

    e, _ = book
    monkeypatch.setenv("BCFEE_ENGAGEMENT", str(e.root))
    monkeypatch.setenv("BCFEE_UI_PAGE", "mapping")
    at = AppTest.from_file(str(APP), default_timeout=60)
    at.run()
    assert not at.exception, [x.value for x in at.exception]
    metrics = {m.label: m.value for m in at.metric}
    assert int(metrics["Mapped to standard"]) > 0 and metrics["To review"] == "0"
    assert at.toggle[0].value is False
    headers = at.dataframe[0].value["client header"].tolist()
    # the synthetic files use the standard names as headers
    assert len(headers) > 3 and all(h == h.upper() for h in headers)
