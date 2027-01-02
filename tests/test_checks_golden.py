"""Golden test: generate a synthetic BC book, run all 155 tests, score against the truth.

The book (11 reports, fee ledger and control totals) comes from :mod:`bcfee.synthetic`,
standard library only. The planted book has 109 known cases; the clean book has none.
Synthetic data only, written to a temporary folder.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from bcfee import settings
from bcfee.checks import run_checks
from bcfee.checks.golden import ingest_synthetic, score_run
from bcfee.schemas import CheckStatus
from bcfee.storage import Engagement
from bcfee.synthetic import Config, generate

N_LOANS = 2000
SEED = 2027
THRESHOLD = 25000

# Tests built on other tests' exceptions, and statistical listings: they flag branches,
# agents or segments around the planted cases (or, for INT-02, the tails of any book).
DERIVED = {
    "DBR-05",
    "DBR-06",
    "INT-02",
    "NPA-08",
    "DBR-07",
    "DBR-08",
    "DBR-09",
    "DCI-05",
    "DCI-11",
    "DBR-15",
    "RFR-11",
    "DBR-11",
    "DBR-12",
    "CTT-07",
    "NPA-14",
    "NPA-15",
}
# Listing tests that flag a clean book by design.
LISTINGS = {
    "INT-02",
    "NPA-08",
    "DBR-07",
    "DBR-08",
    "DBR-09",
    "DCI-05",
    "DCI-11",
    "DBR-15",
    "DBR-11",
    "DBR-12",
    "CTT-07",
    "NPA-14",
    "NPA-15",
}


def _book(tmp: Path, plant: bool):
    name = "planted" if plant else "clean"
    generate(Config(N_LOANS, SEED, plant), tmp / name)
    eng = Engagement.create(tmp / f"eng_{name}")
    recs = ingest_synthetic(tmp / name, eng, b"synthetic-key")
    bad = [
        (r.report, r.status, r.rows_rejected)
        for r in recs
        if r.status != "silver" or r.rows_rejected
    ]
    assert not bad, bad
    settings.write(eng, {"threshold": THRESHOLD})
    summary = run_checks(eng, sheets=("a4a", "a4b"))
    return summary, score_run(summary.results_dir, tmp / name / "truth")


@pytest.fixture(scope="module")
def planted(tmp_path_factory):
    return _book(tmp_path_factory.mktemp("golden"), True)


@pytest.fixture(scope="module")
def clean(tmp_path_factory):
    return _book(tmp_path_factory.mktemp("golden"), False)


def test_every_test_runs(planted):
    summary, _ = planted
    assert len(summary.results) == 155
    failed = {r: x.message for r, x in summary.results.items() if x.status is CheckStatus.FAILED}
    assert not failed
    not_run = {r for r, x in summary.results.items() if x.status is CheckStatus.NOT_RUN}
    assert not not_run


def test_every_planted_case_is_found(planted):
    _, scores = planted
    assert sum(len(s.planted) for s in scores.values()) >= 90
    missed = {ref: sorted(s.missed) for ref, s in scores.items() if s.missed}
    assert not missed


def test_planted_book_flags_little_else(planted):
    _, scores = planted
    noise = {ref: sorted(s.unexplained) for ref, s in scores.items()
             if s.unexplained and ref not in DERIVED}  # fmt: skip
    assert not noise


def test_clean_book_flags_only_listings(clean):
    _, scores = clean
    flagged = {ref for ref, s in scores.items() if s.flagged}
    assert flagged <= LISTINGS, flagged - LISTINGS
