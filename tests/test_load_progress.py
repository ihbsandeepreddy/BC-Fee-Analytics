"""The load's percentage: moves forward only, through every stage, up to the end."""

from datetime import date

from bcfee.intake import ingest_file
from bcfee.intake.progress import STAGES
from bcfee.storage import Engagement


def test_progress_of_a_large_file(tmp_path):
    head = "Month End,Loan Account No,Product,Branch Code,POS,DPD,NPA Status,Written Off\n"
    f = tmp_path / "Portfolio file.csv"
    with f.open("w") as out:  # large enough for the streaming reader
        out.write(head)
        for i in range(300_000):
            out.write(f"30-11-2026,L{i},MFI,BR01,1000.50,0,standard,N\n")
    seen = []
    e = Engagement.create(tmp_path / "eng")
    rec = ingest_file(
        e, f, date(2026, 11, 30), pii_key=b"k", on_progress=lambda x, s: seen.append((x, s))
    )
    assert rec.status == "silver" and rec.rows_silver == 300_000
    shares = [x for x, _ in seen]
    assert shares == sorted(shares) and 0 <= shares[0] and 0.9 < shares[-1] <= 1
    assert list(dict.fromkeys(s for _, s in seen)) == [label for _, _, label in STAGES]
    reading = {round(x, 2) for x, s in seen if s == "Reading rows"}
    assert len(reading) > 2  # moves within the stage, not only between stages
    assert not [p for p in e.root.rglob("*.tmp") if p.is_file()]


def test_large_file_with_irregular_rows(tmp_path):
    """Arrow's reader gives up on it part-way; the row-by-row one streams it, and says so."""
    head = "Month End|Loan Account No|Product|Branch Code|POS|DPD|NPA Status|Written Off\n"
    f = tmp_path / "Portfolio file.txt"
    n = 300_000
    with f.open("w", encoding="cp1252", newline="") as out:
        out.write(head)
        for i in range(n):
            tail = "|x|y" if i == n - 10 else ""  # an extra value or two, near the end
            name = "BR\u00e9" if i == n - 5 else "BR01"  # not UTF-8 either
            blank = "\n" if i == 7 else ""
            out.write(f"30-11-2026|L{i}|MFI|{name}|1000.50|0|standard|N{tail}\n{blank}")
    seen = []
    e = Engagement.create(tmp_path / "eng")
    rec = ingest_file(
        e, f, date(2026, 11, 30), pii_key=b"k", on_progress=lambda x, s: seen.append((x, s))
    )
    assert rec.status == "silver" and rec.rows_silver == n and rec.rows_rejected == 0
    assert any(w.startswith("1 rows do not have the same number") for w in rec.warnings)
    shares = [x for x, _ in seen]
    assert shares == sorted(shares) and 0.9 < shares[-1] <= 1
    again = {round(x, 2) for x, s in seen if s.startswith("Reading row by row")}
    assert len(again) > 2
    import duckdb

    rows = duckdb.execute(
        "SELECT min(_row_no), max(_row_no), count(DISTINCT _row_no) FROM "
        f"read_parquet('{e.absolute(rec.bronze_path)}')"
    ).fetchall()
    assert rows == [(2, n + 2, n)]  # physical line numbers, past the blank line
