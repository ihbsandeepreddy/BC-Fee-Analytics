"""Which files a run uses: months side by side, no rows counted twice, no space wasted
(synthetic values only)."""

import csv
import json
from datetime import date

import pytest
from openpyxl import load_workbook

from bcfee import workflow
from bcfee.api import ApiError, Service
from bcfee.intake.pipeline import ingest_file
from bcfee.storage import Manifest, files
from tests.test_api import _wait
from tests.test_month_on_month import MONTHS, _row

SEP, OCT = MONTHS[1], MONTHS[2]


def _file(folder, i, name, lans=("L1", "L2"), rows=1):
    path = folder / name
    data = [_row(i, lan) for lan in lans] * rows
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, list(data[0]))
        w.writeheader()
        w.writerows(data)
    return path


@pytest.fixture
def svc(tmp_path):
    s = Service(tmp_path / "ws")
    s.create("eng", {})
    return s


def _months(svc, e):
    con = svc_connect(e)
    try:
        return con.execute("SELECT month FROM v_months ORDER BY 1").fetchall()
    finally:
        con.close()


def svc_connect(e):
    from bcfee.reporting.portfolio import connect

    return connect(e)


def test_two_months_stay_side_by_side_and_can_be_left_out(svc, tmp_path):
    e = svc.eng("eng")
    a = ingest_file(e, _file(tmp_path, 1, "PORTFOLIO_SEP.csv"), SEP, report="portfolio")
    b = ingest_file(e, _file(tmp_path, 2, "PORTFOLIO_OCT.csv"), OCT, report="portfolio")
    got = svc.files("eng")
    assert [(f["months"], f["included"]) for f in got["files"]] == [
        ([str(SEP)], True), ([str(OCT)], True)]  # fmt: skip
    assert got["clashes"] == [] and got["unused"] == 0
    assert _months(svc, e) == [(SEP,), (OCT,)]

    job = _wait(svc, svc.start_run("eng", {"load_ids": [b.load_id]}))
    assert job["state"] == "done", job
    assert _months(svc, e) == [(OCT,)]
    run = json.loads((e.results_dir(job["result"]["run_id"]) / "run.json").read_text())
    assert [x["load_id"] for x in run["loads"]] == [b.load_id]
    assert [x["load_id"] for x in run["left_out"]] == [a.load_id]
    assert not svc.checks("eng", run["run_id"])["files_changed"]
    assert len(svc.loads("eng")) == 2  # still loaded

    svc.export("eng", {"kind": "xlsx", "run_id": run["run_id"]})
    book = load_workbook(next(e.root.glob("exports/**/*.xlsx")), read_only=True)
    text = {str(c) for ws in book for r in ws.iter_rows(values_only=True) for c in r if c}
    assert any("PORTFOLIO_SEP.csv" in t for t in text) and any("Left out: " in t for t in text)

    job = _wait(svc, svc.start_run("eng", {"load_ids": [a.load_id, b.load_id]}))
    assert job["state"] == "done", job
    assert _months(svc, e) == [(SEP,), (OCT,)]
    assert svc.checks("eng", run["run_id"])["files_changed"]


def test_the_same_file_is_not_counted_twice(svc, tmp_path):
    e = svc.eng("eng")
    path = _file(tmp_path, 1, "PORTFOLIO_SEP.csv")
    first = ingest_file(e, path, SEP, report="portfolio")
    with pytest.raises(ValueError, match="already loaded as on 30-09-2026"):
        ingest_file(e, path, OCT, report="portfolio")
    assert len(Manifest.read(e).loads) == 1
    moved = ingest_file(e, path, date(2026, 9, 29), report="portfolio", force=True)
    assert [r.load_id for r in Manifest.read(e).kept_loads()] == [moved.load_id]
    assert Manifest.read(e).get(first.load_id).superseded_by == moved.load_id


def test_the_reason_is_shown_plainly(svc, tmp_path):
    e = svc.eng("eng")
    path = _file(tmp_path, 1, "PORTFOLIO_SEP.csv")
    outs = [workflow.ingest_paths(e, [path], d, report="portfolio")[0] for d in (OCT, SEP, OCT)]
    assert [o.ok for o in outs] == [False, True, False]
    assert outs[0].error.startswith("The rows of this file are for September 2026")
    assert outs[2].error.startswith("This same file is already loaded")


def test_a_month_entered_wrongly_does_not_replace_the_other(svc, tmp_path):
    e = svc.eng("eng")
    ingest_file(e, _file(tmp_path, 1, "PORTFOLIO_SEP.csv"), SEP, report="portfolio")
    big = _file(tmp_path, 2, "PORTFOLIO_OCT.csv", rows=1500)
    with pytest.raises(ValueError, match="for October 2026.*Enter 31-10-2026"):
        ingest_file(e, big, SEP, report="portfolio")
    assert [r.source_name for r in Manifest.read(e).kept_loads()] == ["PORTFOLIO_SEP.csv"]


def test_two_files_of_one_month_stop_the_run(svc, tmp_path):
    e = svc.eng("eng")
    a = ingest_file(e, _file(tmp_path, 1, "P_A.csv"), SEP, report="portfolio")
    b = ingest_file(e, _file(tmp_path, 1, "P_B.csv", ("L1", "L3")), date(2026, 9, 29),
                    report="portfolio")  # fmt: skip
    clash = svc.files("eng")["clashes"]
    assert [c["month"] for c in clash] == [str(SEP)]
    with pytest.raises(ApiError, match="both cover Sep 2026"):
        svc.start_run("eng", {})
    job = _wait(svc, svc.start_run("eng", {"load_ids": [b.load_id]}))
    assert job["state"] == "done", job
    assert not Manifest.read(e).get(a.load_id).included
    assert ingest_file(e, tmp_path / "P_A.csv", SEP, report="portfolio").included
    with pytest.raises(ApiError, match="at least one"):
        svc.start_run("eng", {"load_ids": []})


def test_old_versions_go_and_replaced_files_only_when_asked(svc, tmp_path):
    e = svc.eng("eng")
    a = ingest_file(e, _file(tmp_path, 1, "P_A.csv"), SEP, report="portfolio")
    v1 = e.absolute(a.silver_path)
    new = workflow.confirm_mappings(e, "portfolio", {"BranchName": None})[0]
    assert new.silver_version == 2 and e.absolute(new.silver_path).exists()
    assert not v1.exists()

    b = ingest_file(e, _file(tmp_path, 1, "P_B.csv", ("L1", "L3")), SEP, report="portfolio")
    got = svc.files("eng")
    assert [r["file"] for r in got["replaced"]] == ["P_A.csv"] and got["unused"] > 0
    assert e.absolute(a.landing_path).exists()
    done = svc.free_space("eng", {})
    assert done["freed"] == got["unused"] and done["unused"] == 0 and done["replaced"] == []
    assert not e.absolute(a.landing_path).exists() and not e.absolute(a.bronze_path).exists()
    m = Manifest.read(e)
    assert m.get(a.load_id).removed_at and len(m.loads) == 2
    assert all(e.absolute(p).exists() for p in (b.landing_path, b.bronze_path, b.silver_path))
    assert files.unused(e) == []
    assert _months(svc, e) == [(SEP,)]


def test_settings_and_find_open_while_the_catalog_is_busy(svc, tmp_path, monkeypatch):
    e = svc.eng("eng")
    ingest_file(e, _file(tmp_path, 1, "PORTFOLIO_SEP.csv"), SEP, report="portfolio")

    def busy(*a, **k):
        raise AssertionError("must not wait for the catalog")

    monkeypatch.setattr("bcfee.storage.catalog.connect_file", busy)
    assert svc.settings("eng")["months"] == [str(SEP)]
    tables = {t["name"]: t["columns"] for t in svc.sources("eng")["tables"]}
    assert "AgreementNo" in {c["name"] for c in tables["bronze_portfolio"]}
    assert {"name": "lan", "type": "VARCHAR"} in tables["silver_portfolio"]


def test_an_export_deep_in_the_clients_folders_stays_within_the_path_limit(tmp_path, monkeypatch):
    from bcfee.reporting import results

    deep = tmp_path / "Limited Review" / "Specifical Purpose Financial Statements Review"
    s = Service(deep)
    s.create("eng", {})
    e = s.eng("eng")
    for i, name, day in ((1, "SEP", SEP), (2, "OCT", OCT)):
        lans = [f"L{n}" for n in range(30 * i)]  # half of October's loans are not in September
        ingest_file(e, _file(tmp_path, i, f"P_{name}.csv", lans), day, report="portfolio")
    run = _wait(s, s.start_run("eng", {}))["result"]["run_id"]
    room = len(str(e.root / "exports")) + 1 + 15 + 1 + 39 + 1 + 14 + 26  # a short name's worth
    monkeypatch.setattr(results, "MAX_PATH", room)
    s.export("eng", {"kind": "xlsx", "run_id": run})
    made = [p for p in (e.root / "exports").rglob("*.csv") if p.parent.name[0].isdigit()]
    assert made and len({p.name for p in made}) and max(len(str(p)) for p in made) <= room
    assert {f["run_id"] for f in s.exports("eng")} == {run}
    assert s.overview("eng")["steps"]["outputs"]


def test_a_failed_export_says_what_went_wrong_and_leaves_nothing(svc, tmp_path, monkeypatch):
    e = svc.eng("eng")
    ingest_file(e, _file(tmp_path, 1, "P.csv"), SEP, report="portfolio")
    with pytest.raises(ApiError, match="No test run yet"):
        svc.export("eng", {"kind": "xlsx"})
    assert _wait(svc, svc.start_run("eng", {}))["state"] == "done"

    def fail(*a, **k):
        raise FileNotFoundError(2, "No such file", "x" * 270 + ".csv")

    monkeypatch.setattr("bcfee.reporting.exception_files.write_files", fail)
    with pytest.raises(ApiError, match="has 274 characters"):
        svc.export("eng", {"kind": "xlsx"})
    assert svc.exports("eng") == []


def _save(svc, slug="portfolio", **body):
    body = {"report": slug, "rebuild": True, "background": True, **body}
    job = _wait(svc, svc.save_mapping("eng", body, None))
    assert job["state"] == "done", job
    return next(r for r in svc.mapping("eng") if r["report"] == slug)


def _how(f):
    return {h["header"]: (h["method"], h["standard"]) for h in f["headers"]}


def test_each_file_has_its_own_columns_to_confirm(svc, tmp_path):
    e = svc.eng("eng")
    a = ingest_file(e, _file(tmp_path, 1, "P_SEP.csv"), SEP, report="portfolio")
    pf = svc.mapping("eng")[0]
    ignore = {h["header"]: None for h in pf["headers"] if h["review"]}
    sep = _save(svc, updates=ignore, load_id=a.load_id, confirm=True)["files"][0]
    assert sep["checked_at"] and sep["previous"] is None
    assert {m for m, _ in _how(sep).values()} == {"confirmed", "ignored"}

    path = _file(tmp_path, 2, "P_OCT.csv")
    path.write_text("".join(f"{line},{x}\n" for line, x in zip(
        path.read_text().splitlines(), ["Brand New Heading", "1", "2"], strict=True)))  # fmt: skip
    b = ingest_file(e, path, OCT, report="portfolio")
    oct_, sep = svc.mapping("eng")[0]["files"]
    assert (oct_["file"], sep["file"]) == ("P_OCT.csv", "P_SEP.csv")
    assert not oct_["checked_at"] and sep["checked_at"]
    assert oct_["previous"]["new"] == ["Brand New Heading"] and not oct_["previous"]["gone"]
    # Filled in from September, but still to confirm for October.
    assert {m for m, _ in _how(oct_).values()} == {"carried", "unmapped"}
    assert [f["columns_checked"] for f in svc.files("eng")["files"]] == [True, False]

    pf = _save(svc, load_id=b.load_id, confirm=True)
    assert not pf["files"][0]["checked_at"]  # one heading still needs a choice
    pf = _save(svc, updates={"Brand New Heading": None}, load_id=b.load_id)
    assert all(f["checked_at"] for f in pf["files"])
    assert [r.silver_version for r in Manifest.read(e).kept_loads()] == [1, 1]  # no rebuild

    # A choice changed for October leaves September, which is confirmed, alone.
    pf = _save(svc, updates={"BranchName": None}, load_id=b.load_id)
    assert [_how(f)["BranchName"][0] for f in pf["files"]] == ["ignored", "confirmed"]
    assert all(f["checked_at"] for f in pf["files"])
    assert {r.load_id: r.silver_version for r in Manifest.read(e).kept_loads()} == {
        a.load_id: 1, b.load_id: 2}  # fmt: skip

    # Rebuild works for one file although nothing changed, and keeps what was confirmed.
    pf = _save(svc, load_id=b.load_id, force=True)
    assert {r.load_id: r.silver_version for r in Manifest.read(e).kept_loads()} == {
        a.load_id: 1, b.load_id: 3}  # fmt: skip
    assert [_how(f)["BranchName"][0] for f in pf["files"]] == ["ignored", "confirmed"]
    assert all(f["checked_at"] for f in pf["files"])

    # A change for the whole report (a configuration file) has to be confirmed again.
    pf = _save(svc, updates={"BranchName": None})
    assert [bool(f["checked_at"]) for f in pf["files"]] == [True, False]
    with pytest.raises(ApiError, match="replaced or removed"):
        svc.save_mapping("eng", {"report": "portfolio", "rebuild": 1, "load_id": "x"}, None)


def test_choices_reach_files_not_confirmed_yet_and_other_reports(svc, tmp_path):
    e = svc.eng("eng")
    a = ingest_file(e, _file(tmp_path, 1, "P_SEP.csv"), SEP, report="portfolio")
    b = ingest_file(e, _file(tmp_path, 2, "P_OCT.csv"), OCT, report="portfolio")
    pf = _save(svc, updates={"BranchName": None}, load_id=b.load_id)
    assert [_how(f)["BranchName"][0] for f in pf["files"]] == ["ignored", "carried"]

    # Two headings for one column are refused and nothing is saved.
    lan = next(h for h, (_, s) in _how(pf["files"][1]).items() if s == "lan")
    body = {"report": "portfolio", "load_id": a.load_id, "confirm": True}
    with pytest.raises(ApiError, match="Two headings are set to lan"):
        svc.save_mapping("eng", {**body, "updates": {"BranchName": "lan"}}, None)
    assert _how(svc.mapping("eng")[0]["files"][1])[lan] == ("exact", "lan")

    # A report loaded later is shown first, with its own headings, and works the same way.
    d = tmp_path / "Disb.csv"
    d.write_text("Loan Account No,Loan Amount,Disbursmnt Dt\nL1,100,01-10-2026\n")
    c = ingest_file(e, d, OCT, report="disbursements")
    first = svc.mapping("eng")[0]
    assert first["report"] == "disbursements" and first["files"][0]["load_id"] == c.load_id
    got = _save(svc, "disbursements", updates={"Disbursmnt Dt": "disbursement_date"},
                load_id=c.load_id, confirm=True)  # fmt: skip
    assert got["files"][0]["checked_at"]
    assert svc.mapping("eng")[0]["report"] == "portfolio"  # still to confirm


def test_a_date_in_the_future_is_not_offered_as_a_correction(svc, tmp_path):
    e = svc.eng("eng")
    path = _file(tmp_path, 1, "PORTFOLIO_SEP.csv")
    ingest_file(e, path, SEP, report="portfolio")
    with pytest.raises(ValueError, match="in the future: check the year") as got:
        ingest_file(e, path, date(date.today().year + 2, 9, 30), report="portfolio")
    assert "tick" not in str(got.value)


def test_a_refused_file_does_not_remake_the_tables(svc, tmp_path, monkeypatch):
    """While a loaded file's headings wait to be confirmed, a later load that brings nothing
    must not spend minutes on tables that confirming changes again."""
    from bcfee.intake.pipeline import WAITING

    e = svc.eng("eng")
    path = _file(tmp_path, 1, "PORTFOLIO_SEP.csv")
    rec = ingest_file(e, path, SEP, report="portfolio")
    made = []
    monkeypatch.setattr(type(svc), "_prepare", staticmethod(lambda *a: made.append(a)))
    ask = {"paths": [str(path)], "tape": "2026-10-31", "report": "portfolio", "background": "1"}
    for waiting in (False, True):
        m = Manifest.read(e)
        m.get(rec.load_id).warnings = [f"{WAITING}: UCID"] if waiting else []
        m.write(e)
        job = _wait(svc, svc.load_paths("eng", ask, None))
        assert job["state"] == "done" and not job["result"][0]["ok"]
        assert len(made) == 1  # once, when nothing waits
