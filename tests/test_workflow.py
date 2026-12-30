"""bcfee.workflow: what the dashboards call."""

from __future__ import annotations

from datetime import date

import pytest

from bcfee import workflow
from bcfee.storage import Manifest

from .conftest import PII_KEY


def test_engagements_in_a_workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("BCFEE_HOME", str(tmp_path / "ws"))
    assert workflow.default_workspace() == tmp_path / "ws"
    assert workflow.list_engagements(tmp_path / "ws") == []
    e = workflow.create_engagement(tmp_path / "ws", "bfil bc-fee fy27")
    assert (e.root / "manifest.json").exists()
    assert [p.name for p in workflow.list_engagements(tmp_path / "ws")] == ["bfil bc-fee fy27"]
    for bad in ("", "../x", "a/b", ".hidden"):
        with pytest.raises(ValueError):
            workflow.create_engagement(tmp_path / "ws", bad)


def test_pii_key_check(tmp_path):
    e = workflow.create_engagement(tmp_path, "e")
    assert workflow.key_bytes("00ff") == b"\x00\xff"
    assert workflow.key_bytes(" secret ") == b"secret"
    assert workflow.key_status(e, None) == "none"
    assert workflow.key_status(e, b"k1") == "new"
    assert workflow.check_pii_key(e, b"k1")
    assert "k1" not in (e.root / workflow.KEY_CHECK_FILE).read_text()
    assert workflow.key_status(e, b"k1") == "match"
    assert not workflow.check_pii_key(e, b"k2")
    assert workflow.key_status(e, b"k2") == "mismatch"


def test_uploads_and_mapping(tmp_path):
    e = workflow.create_engagement(tmp_path, "e")
    good = b"Loan Account No,Loan Amount,Disbursmnt Dt\nL1,100,01-07-2026\nL2,250,02-07-2026\n"
    junk = b"foo,bar\n1,2\n"
    outs = workflow.ingest_uploads(
        e,
        [("Disbursement register.csv", good), ("mystery.csv", junk)],
        date(2027, 3, 31),
        pii_key=PII_KEY,
    )
    assert [o.ok for o in outs] == [True, False]
    assert outs[0].record.report == "disbursements"
    assert "cannot tell which report" in outs[1].error
    rec = Manifest.read(e).current_loads()[0]
    assert {m.source: m.method for m in rec.mapping}["Disbursmnt Dt"] == "fuzzy"
    with pytest.raises(ValueError):
        workflow.confirm_mappings(e, "disbursements", {"Disbursmnt Dt": "not_a_column"})
    recs = workflow.confirm_mappings(
        e, "disbursements", {"Disbursmnt Dt": "disbursement_date"}, pii_key=PII_KEY
    )
    assert len(recs) == 1 and recs[0].silver_version == 2
    assert {m.source: m.method for m in recs[0].mapping}["Disbursmnt Dt"] == "confirmed"


def test_folder_files(tmp_path):
    for n in ("a.csv", "b.XLSX", "~$lock.xlsx", "c.pdf"):
        (tmp_path / n).write_text("x")
    assert [p.name for p in workflow.folder_files(tmp_path)] == ["a.csv", "b.XLSX"]
    assert workflow.folder_files(tmp_path / "missing") == []


def test_demo_builds_and_runs(tmp_path):
    with pytest.raises(ValueError, match="at least 1,000 loans"):
        workflow.run_demo(tmp_path, "tiny", loans=500)
    e, s = workflow.run_demo(tmp_path, "demo", loans=1000, seed=12)
    assert len(s.results) == 102
    assert (e.root / "settings.yaml").exists()
    assert (tmp_path / "demo-synthetic-book" / "truth" / "anomalies.csv").exists()


def test_folder_files_in_subfolders(tmp_path):
    for n in ("a.csv", "Dec/a.csv", "Dec/Week 1/b.txt", ".git/x.csv", "~tmp/y.csv"):
        (tmp_path / n).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / n).write_text("x")
    assert [p.name for p in workflow.folder_files(tmp_path)] == ["a.csv"]
    got = [p.relative_to(tmp_path).as_posix() for p in workflow.folder_files(tmp_path, True)]
    assert got == ["a.csv", "Dec/a.csv", "Dec/Week 1/b.txt"]


def test_preview_files_suggests_reports(tmp_path):
    """Files in a folder (and its subfolders) are matched to reports by their columns before
    loading; an unknown file is left for the auditor to name."""
    from bcfee import workflow

    sub = tmp_path / "Dec"
    sub.mkdir()
    (sub / "extract_01.csv").write_text(
        "Title line\nLAN,Customer ID,Branch Code,Product Type,Report Month,Closing POS,DPD,"
        "Asset Class,Write Off Flag\nL1,C1,B1,MFI,2026-12-31,100,0,STANDARD,N\n"
    )
    (tmp_path / "notes.csv").write_text("foo,bar\n1,2\n")
    pv = {r["file"]: r for r in workflow.preview_files(tmp_path, recursive=True)}
    assert pv["Dec/extract_01.csv"]["report"] == "portfolio"
    assert pv["Dec/extract_01.csv"]["method"] == "headers"
    assert pv["notes.csv"]["report"] is None
    assert workflow.preview_files(tmp_path)[0]["file"] == "notes.csv"  # no subfolders
