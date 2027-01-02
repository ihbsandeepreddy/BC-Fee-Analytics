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
