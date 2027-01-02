"""Exports of runs with very many exceptions (synthetic values only)."""

import pytest

from bcfee.checks import run_checks
from bcfee.checks.golden import ingest_synthetic
from bcfee.storage import Engagement
from bcfee.synthetic import Config, generate


@pytest.fixture(scope="module")
def parts_book(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("parts")
    generate(Config(1000, 7, True), tmp / "book")
    e = Engagement.create(tmp / "eng")
    ingest_synthetic(tmp / "book", e, b"synthetic-key")
    return e, run_checks(e)


def test_files_written_in_parts_are_the_same(parts_book, monkeypatch):
    """A run with lakhs of exceptions is scored and written in parts: nothing may change."""
    from bcfee.reporting import exception_files, insights, write_working_papers

    engagement, ran = parts_book

    def lists():
        out = write_working_papers(engagement, ran.run_id)
        folder = out.with_name(out.stem + "_csv")
        return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*.csv")}

    whole = lists()
    monkeypatch.setattr(exception_files, "COPY_ROWS", 40)
    monkeypatch.setattr(insights, "SCORE_PART", 60)
    parts = lists()
    assert whole.keys() == parts.keys()
    assert [k for k in whole if whole[k] != parts[k]] == []


def test_the_register_sheet_keeps_every_test_when_it_is_cut():
    from bcfee.reporting.workbook import _per_test

    assert _per_test([10, 20, 1000, 5000], 100_000) == 5000
    each = _per_test([10, 20, 1000, 5000], 1030)
    assert each == 500 and sum(min(n, each) for n in [10, 20, 1000, 5000]) <= 1030
    assert _per_test([], 5) == 0


def test_an_export_shows_how_far_it_has_got(parts_book):
    from bcfee.reporting import write_working_papers
    from bcfee.reporting.workbook import STEPS, Steps

    engagement, ran = parts_book
    seen = []
    steps = Steps(lambda share, stage: seen.append((share, stage)))
    write_working_papers(engagement, ran.run_id, steps=steps)
    shares = [s for s, _ in seen]
    assert shares == sorted(shares) and 0 <= shares[0] and 0.9 < shares[-1] <= 1
    assert list(dict.fromkeys(t for _, t in seen)) == [label for _, label in STEPS.values()]
    assert set(steps.seconds) == set(STEPS)
