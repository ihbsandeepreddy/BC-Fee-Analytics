"""Engagement settings, test parameters, the record finder, the SQL console and the monitor."""

from __future__ import annotations

from datetime import date

import pytest

from bcfee import limits, settings, tools
from bcfee.api import ApiError, Service
from bcfee.checks import load_catalog
from bcfee.intake import ingest_file
from bcfee.storage import Engagement

from .conftest import PII_KEY, write_csv


@pytest.fixture
def book(tmp_path):
    e = Engagement.create(tmp_path / "ws" / "eng")
    f = write_csv(
        tmp_path / "Disbursement register.csv",
        [
            "Loan Account No,Cust ID,Product,Br Code,Disb Date,Loan Amount,Payout Mode",
            "L1,C1,MFI,BR01,01-07-2026,100,BANK_TRANSFER",
            "L2,C2,BMS,BR01,02-07-2026,250,CASH",
            "l3,C3,MFI,BR02,03-07-2026,75,CASH",
        ],
    )
    ingest_file(e, f, date(2027, 3, 31), pii_key=PII_KEY)
    return e


def test_settings_round_trip_and_validation(book):
    s = settings.load_settings(book)
    assert s["threshold"] == 100000 and s["fy_start"] == date(2026, 4, 1)
    s["params"] = {"INT-02:sd_limit": 3, "INT-02:min_months": "", "x": None}
    s["threshold"] = "30000"
    s["holidays"] = "2026-08-15, 2026-10-02"
    s["review"]["period_end"] = "2026-12-31"
    saved = settings.save_settings(book, s)
    assert saved["params"] == {"INT-02:sd_limit": 3}  # blanks keep the default
    assert saved["threshold"] == 30000
    assert saved["holidays"] == [date(2026, 8, 15), date(2026, 10, 2)]
    assert settings.read(book)["threshold"] == 30000
    assert settings.sql_params(book)["holidays"] == [date(2026, 8, 15), date(2026, 10, 2)]
    cat = load_catalog()
    assert settings.check_params(book, cat) == {"INT-02": {"sd_limit": 3}}
    # The flat writer keeps the rest of the document.
    settings.write(book, {"client": "BFIL", "threshold": 50000})
    assert settings.load_settings(book)["params"] == {"INT-02:sd_limit": 3}
    with pytest.raises(ValueError):
        settings.save_settings(book, {"threshold": "lots"})
    with pytest.raises(ValueError):
        settings.save_settings(book, {"fy_start": "2027-04-01", "fy_end": "2027-03-31"})
    with pytest.raises(ValueError):
        settings.save_settings(book, {"review": {"period_start": "2026-12-31",
                                                  "period_end": "2026-04-01"}})  # fmt: skip


def test_parameter_catalog_lists_every_test_parameter():
    cat = load_catalog()
    params = settings.parameter_catalog(cat)
    keys = {p["key"] for p in params}
    assert {"INT-02:sd_limit", "DCI-01:amount_tolerance_pct"} <= keys
    assert len(keys) == len(params)  # one row per test and parameter
    sd = next(p for p in params if p["key"] == "INT-02:sd_limit")
    assert sd["ref"] == "INT-02" and sd["default"] == 2 and sd["section"].startswith("6.")
    assert {p["sheet"] for p in params} == {"A4A", "A4B"}


def test_find_records(book):
    src = tools.sources(book)
    names = {t["name"] for t in src["tables"]}
    assert {"silver_disbursements", "bronze_disbursements"} <= names
    r = tools.find_records(book, "*", "lan", "equals", " l1 ")
    assert r["total"] == 1 and r["blocks"][0]["table"] == "silver_disbursements"
    assert "_row_no" in r["blocks"][0]["columns"]
    r = tools.find_records(
        book, "silver_disbursements", "disbursement_amount", "greater than", "90"
    )
    assert r["total"] == 2
    raw = tools.find_records(book, "bronze_disbursements", "Loan Account No", "contains", "L")
    assert raw["total"] == 3
    with pytest.raises(ValueError):
        tools.find_records(book, "*", "no_such_column", "equals", "x")
    with pytest.raises(ValueError):
        tools.find_records(book, "*", "lan", "equals", "")


def test_sql_console_is_read_only(book):
    r = tools.run_sql(
        book, "SELECT lan, disbursement_amount FROM silver_disbursements ORDER BY lan"
    )
    assert r["columns"] == ["lan", "disbursement_amount"] and r["total"] == 3
    assert tools.run_sql(book, "SELECT ';' AS semi")["rows"] == [[";"]]
    for bad in (
        "DROP VIEW silver_disbursements",
        "SELECT 1; SELECT 2",
        "COPY (SELECT 1) TO 'x.csv'",
        "WITH t AS (SELECT 1) INSERT INTO x SELECT * FROM t",
        "ATTACH 'x.db'",
        "",
    ):
        with pytest.raises(ValueError):
            tools.run_sql(book, bad)
    with pytest.raises(ValueError):
        tools.run_sql(book, "SELECT * FROM no_such_table")
    out = tools.export_sql(book, "SELECT * FROM silver_disbursements")
    assert out.parent == book.root / "exports" / "sql"
    assert len(out.read_text(encoding="utf-8-sig").splitlines()) == 4


def test_system_status_and_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "_LIMITS_FILE", tmp_path / "engine.json")
    monkeypatch.setattr(limits, "MEMORY_LIMIT", limits.MEMORY_LIMIT)
    monkeypatch.setattr(limits, "THREADS", limits.THREADS)
    s = tools.system_status(tmp_path)
    assert s["memory_total"] > 0 and s["cpus"] >= 1 and s["limits"]["threads"] >= 1
    out = tools.set_engine_limits({"memory_gb": 1, "threads": 1})
    assert out == {"memory_limit": "1GB", "threads": 1}
    assert (tmp_path / "engine.json").exists()
    with pytest.raises(ValueError):
        tools.set_engine_limits({"memory_gb": 0.1})
    with pytest.raises(ValueError):
        tools.set_engine_limits({"memory_limit": "1GB; DROP"})
    spill = tmp_path / "eng" / ".tmp"
    spill.mkdir(parents=True)
    (spill / "x.tmp").write_bytes(b"0" * 100)
    assert tools.clear_spill(tmp_path) == 100


def test_service_settings_find_and_sql(book):
    svc = Service(book.root.parent)
    d = svc.settings("eng")
    assert d["parameters"] and d["settings"]["threshold"] == 100000 and d["months"] == []
    assert d["sections"][0]["id"].startswith("1. Data Completeness")
    st = d["settings"]
    st["threshold"] = 40000
    st["params"] = {"INT-02:sd_limit": 3}
    out = svc.save_settings("eng", {"settings": st})
    assert out["settings"]["threshold"] == 40000
    assert next(p for p in out["parameters"] if p["key"] == "INT-02:sd_limit")["value"] == 3
    assert svc.overview("eng")["steps"]["settings"]
    with pytest.raises(ApiError):
        svc.save_settings("eng", {"settings": {"fy_start": "not a date"}})
    assert svc.find("eng", {"column": "lan", "value": "L2"})["total"] == 1
    q = {"query": "SELECT count(*) AS n FROM silver_disbursements"}
    assert svc.sql("eng", q)["rows"] == [[3]]
    with pytest.raises(ApiError):
        svc.sql("eng", {"query": "DELETE FROM x"})


def test_portfolio_without_a_portfolio_file(book):
    svc = Service(book.root.parent)
    assert svc.portfolio("eng")["months"] == []
    assert svc.lan("eng", "L2")["profile"]["disbursement_amount"] == 250


def test_config_export_import_carries_settings_and_mappings_only(book, tmp_path):
    import json

    from bcfee import config_io
    from bcfee.workflow import confirm_mappings

    st = settings.load_settings(book)
    st["params"] = {"INT-02:sd_limit": 3}
    st["review"]["period_end"] = "2026-12-31"
    settings.save_settings(book, st)
    confirm_mappings(book, "disbursements", {"Payout Mode": None}, pii_key=PII_KEY)
    path = config_io.write_config_file(book)
    text = path.read_text(encoding="utf-8")
    doc = json.loads(text)
    assert doc["format"] == "bcfee-config" and path.parent == book.root / "exports" / "config"
    assert doc["mappings"]["disbursements"]["Payout Mode"] is None
    assert "L1" not in text and "Disbursement register" not in text  # no rows, no file names

    other = Engagement.create(tmp_path / "ws" / "next")
    out = config_io.import_config(other, text)
    assert out["settings"] and out["reports"] == ["Disbursement register"]
    assert not out["rebuilt"]
    got = settings.load_settings(other)
    assert got["params"] == {"INT-02:sd_limit": 3}
    assert got["review"]["period_end"] is None  # its own dates are kept by default
    assert config_io.export_config(other)["mappings"] == doc["mappings"]
    with pytest.raises(ValueError):
        config_io.import_config(other, {"settings": {}})
    with pytest.raises(ValueError):
        config_io.import_config(other, "not json")

    svc = Service(book.root.parent)
    r = svc.export_config("eng")
    assert r["path"].startswith("config/") and r["config"]["settings"]["params"]
    back = svc.import_config("eng", {"config": r["config"], "mappings": False}, None)
    assert back["settings"] and back["reports"] == []
    with pytest.raises(ApiError):
        svc.import_config("eng", {"config": {"format": "x"}}, None)


def test_window_mode_engine_stops_when_idle_or_told(tmp_path, monkeypatch):
    import threading
    import time

    from bcfee import api, window

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("BCFEE_BROWSER", str(tmp_path / "edge.exe"))
    assert window.find_browser() == tmp_path / "edge.exe"
    assert window.profile_dir() == tmp_path / "local" / "Lekha" / "bcfee-window"
    monkeypatch.setenv("BCFEE_BROWSER", "")
    monkeypatch.setattr(window, "_candidates", lambda: [tmp_path / "missing.exe"])
    assert window.find_browser() is None and not window.open_app_window("http://x")

    for kw in ({"idle_exit": 0.1}, {"stop": threading.Event()}):
        urls = []
        t = threading.Thread(
            target=api.serve, args=(tmp_path / "ws", 0), daemon=True,
            kwargs={"static_dir": None, "ready": urls.append, **kw},
        )  # fmt: skip
        t.start()
        time.sleep(1)
        assert urls
        if "stop" in kw:
            kw["stop"].set()
        t.join(timeout=15)
        assert not t.is_alive()


def test_idle_engine_stays_while_its_window_is_open(tmp_path, monkeypatch):
    """A paused page (the computer slept, the window is minimised) must not lose its engine."""
    import threading

    from bcfee import api, window

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    lock = window.profile_dir() / "lockfile"  # held by the browser while a window is open
    lock.parent.mkdir(parents=True)
    lock.touch()
    t = threading.Thread(
        target=api.serve, args=(tmp_path / "ws", 0), daemon=True,
        kwargs={"static_dir": None, "idle_exit": 0.1, "window_open": window.already_open},
    )  # fmt: skip
    t.start()
    t.join(timeout=7)
    assert t.is_alive()
    lock.unlink()
    t.join(timeout=12)
    assert not t.is_alive()


def test_a_load_outlives_its_window(tmp_path, monkeypatch):
    """Closing the window during a load finishes the load, then stops the engine."""
    import threading

    from bcfee import api

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(api, "REOPEN_SECONDS", 0.5)
    made = []
    keep = api.Service.__init__
    monkeypatch.setattr(
        api.Service, "__init__", lambda self, ws: (keep(self, ws), made.append(self))[0]
    )
    stop, up, go = threading.Event(), threading.Event(), threading.Event()
    t = threading.Thread(
        target=api.serve, args=(tmp_path / "ws", 0), daemon=True,
        kwargs={"static_dir": None, "ready": lambda _: up.set(), "stop": stop},
    )  # fmt: skip
    t.start()
    assert up.wait(10)
    svc = made[0]
    svc.create("eng", {})
    job = svc._queue_load(svc.eng("eng"), ["a.csv"], lambda job: go.wait(30) and [])
    stop.set()  # the window is closed
    t.join(timeout=3)
    assert t.is_alive() and svc.job(job["id"])["state"] == "running"
    go.set()
    t.join(timeout=15)
    assert not t.is_alive() and svc.job(job["id"])["state"] == "done"
