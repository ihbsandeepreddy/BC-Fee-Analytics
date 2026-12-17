from __future__ import annotations

import duckdb
import pytest

from bcfee.dictionary import load_dictionary
from bcfee.storage import Engagement

PII_KEY = b"test-engagement-key"


@pytest.fixture(scope="session")
def dictionary():
    return load_dictionary()


@pytest.fixture
def engagement(tmp_path):
    return Engagement.create(tmp_path / "eng")


@pytest.fixture
def con():
    c = duckdb.connect()
    yield c
    c.close()


def write_csv(path, lines: list[str]) -> str:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)
