from datetime import date, datetime

import openpyxl
import pytest

from bcfee.intake import readers
from bcfee.intake.readers import UnsupportedFileError, cell_to_text, clean_headers, read_file

from .conftest import write_csv


@pytest.fixture
def known(dictionary):
    return set(dictionary.alias_index)


def test_csv_with_title_rows_and_blank_lines(tmp_path, known):
    p = write_csv(
        tmp_path / "loan book.csv",
        [
            "Loan Book as on 31-12-2026",
            "Generated On: 01-01-2027",
            "",
            "Loan Account No,Cust ID,Disb Date,Loan Amount",
            'L001,C1,05-11-2026,"1,00,000.00"',
            "",
            "L002,C2,06-11-2026,500",
        ],
    )
    raw = read_file(p, known)
    assert raw.headers == ["Loan Account No", "Cust ID", "Disb Date", "Loan Amount"]
    assert raw.header_row == 4
    rows = raw.table.to_pylist()
    assert [r["_row_no"] for r in rows] == [5, 7]  # physical lines, blank line skipped
    assert rows[0]["Loan Amount"] == "1,00,000.00"


def test_pipe_delimited_txt_and_short_rows(tmp_path, known):
    p = write_csv(tmp_path / "x.txt", ["LAN|POS|DPD", "L1|100|0", "L2|200"])
    raw = read_file(p, known)
    assert raw.headers == ["LAN", "POS", "DPD"]
    assert raw.table.to_pylist()[1] == {"LAN": "L2", "POS": "200", "DPD": None, "_row_no": 3}


def test_latin1_file(tmp_path, known):
    p = tmp_path / "x.csv"
    p.write_bytes("LAN,Customer Name\nL1,Jos\xe9\n".encode("latin-1"))
    assert read_file(p, known).table.to_pylist()[0]["Customer Name"] == "José"


def test_xlsx_values_rendered_as_text(tmp_path, known):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "EAD Dec"
    ws.append(["EAD as on 31-Dec-2026"])
    ws.append(["Loan Account No", "As On Date", "POS", "DPD", "Event Time"])
    ws.append(["L1", datetime(2026, 12, 31), 100000.5, 30, datetime(2026, 12, 31, 10, 5)])
    ws.append([None, None, None, None, None])
    ws.append(["L2", date(2026, 12, 31), 2e7, 0.0, None])
    p = tmp_path / "ead.xlsx"
    wb.save(p)
    raw = read_file(p, known)
    assert raw.sheet == "EAD Dec"
    assert raw.header_row == 2
    rows = raw.table.to_pylist()
    assert rows[0] == {
        "Loan Account No": "L1",
        "As On Date": "2026-12-31",
        "POS": "100000.5",
        "DPD": "30",
        "Event Time": "2026-12-31 10:05:00",
        "_row_no": 3,
    }
    assert rows[1]["_row_no"] == 5
    assert rows[1]["POS"] == "20000000"
    assert rows[1]["DPD"] == "0"


def test_cell_to_text():
    assert cell_to_text(1.0) == "1"
    assert cell_to_text(0.1 + 0.2) == "0.30000000000000004"
    assert cell_to_text(1e-7) == "0.0000001"
    assert cell_to_text(True) == "TRUE"


def test_clean_headers():
    assert clean_headers(["LAN", None, "lan", "  POS  "]) == ["LAN", "column_2", "lan_2", "POS"]


def test_explicit_header_row(tmp_path, known):
    p = write_csv(tmp_path / "x.csv", ["a,b", "LAN,POS", "L1,1"])
    assert read_file(p, known, header_row=1).headers == ["a", "b"]


def test_unsupported(tmp_path, known):
    p = tmp_path / "x.xls"
    p.write_bytes(b"\xd0\xcf")
    with pytest.raises(UnsupportedFileError):
        read_file(p, known)


def test_windows_1252_file(tmp_path, known):
    p = tmp_path / "x.csv"
    p.write_bytes("LAN,Remarks\nL1,\u201cpaid\u201d \u20ac5\n".encode("cp1252"))
    assert read_file(p, known).table.to_pylist()[0]["Remarks"] == "\u201cpaid\u201d \u20ac5"


def test_utf16_unicode_text_export(tmp_path, known):
    # Excel's "Unicode Text" save: UTF-16 with a byte-order mark, tab-delimited.
    p = tmp_path / "x.txt"
    p.write_bytes("LAN\tCustomer Name\nL1\tJos\u00e9\n".encode("utf-16"))
    raw = read_file(p, known)
    assert raw.headers == ["LAN", "Customer Name"]
    assert raw.table.to_pylist()[0]["Customer Name"] == "Jos\u00e9"


def test_utf8_character_across_the_sniff_boundary(tmp_path, known):
    # The 64 KiB sample ends inside a multi-byte character: still UTF-8, not latin-1.
    head = "LAN,Name\n"
    pad = "L0," + "a" * (65536 - len(head) - 3 - 1) + "\n"
    p = tmp_path / "x.csv"
    p.write_bytes((head + pad[:-2] + "\u00e9\nL1,Jos\u00e9\n").encode("utf-8"))
    assert read_file(p, known).table.to_pylist()[-1]["Name"] == "Jos\u00e9"


def test_utf8_head_then_windows_bytes(tmp_path, known):
    body = "LAN,Name\n" + "L0,ascii\n" * 10_000
    p = tmp_path / "x.csv"
    p.write_bytes(body.encode() + "L1,Jos\u00e9\n".encode("cp1252"))
    assert read_file(p, known).table.to_pylist()[-1]["Name"] == "Jos\u00e9"


def test_very_long_cell(tmp_path, known):
    p = tmp_path / "x.csv"
    p.write_text("LAN,Remarks\nL1," + "x" * 500_000 + "\n", encoding="utf-8")
    assert len(read_file(p, known).table.to_pylist()[0]["Remarks"]) == 500_000


@pytest.mark.parametrize(
    "data",
    [b"not a zip", b"PK\x03\x04" + b"\0" * 64, b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 64],
)
def test_unreadable_xlsx_says_why(tmp_path, known, data):
    # The last one is an OLE file: what a password-protected workbook or an old .xls is.
    p = tmp_path / "x.xlsx"
    p.write_bytes(data)
    with pytest.raises(UnsupportedFileError, match="password-protected"):
        read_file(p, known)


def test_missing_sheet_lists_the_sheets(tmp_path, known):
    wb = openpyxl.Workbook()
    wb.active.title = "Data"
    wb.active.append(["LAN"])
    p = tmp_path / "x.xlsx"
    wb.save(p)
    with pytest.raises(UnsupportedFileError, match="sheets: Data"):
        read_file(p, known, sheet="Dec")


def _big(path, body_lines: list[str], n: int) -> str:
    """A file over the fast-reader threshold: title line, header, then n data rows."""
    lines = ["Loan Book as on 31-12-2026", "LAN,POS,DPD"]
    lines += [f"L{i},{i}.50,{i % 90}" for i in range(n)] + body_lines
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    assert path.stat().st_size >= readers.FAST_CSV_MIN_BYTES
    return str(path)


def test_large_csv_is_read_by_the_fast_reader(tmp_path, known, monkeypatch):
    calls = []
    real = readers._fast_body
    monkeypatch.setattr(readers, "_fast_body", lambda *a: calls.append(1) or real(*a))
    p = _big(tmp_path / "big.csv", [], 150_000)
    fast = read_file(p, known)
    assert calls and fast.verify is None  # checked inside: a plain table needs no check
    slow = read_file(p, known, fast=False)
    assert fast.table.to_pylist()[:3] == slow.table.to_pylist()[:3]
    assert fast.table.num_rows == slow.table.num_rows == 150_000
    assert fast.table.to_pylist()[-1]["_row_no"] == 150_002


def test_large_csv_streams_in_batches(tmp_path, known):
    p = _big(tmp_path / "big.csv", [], 150_000)
    raw = read_file(p, known, stream=True)
    rows = sum(b.num_rows for b in raw.table)
    assert rows == 150_000 and raw.verify()


def test_large_csv_with_blank_and_quoted_newline_rows(tmp_path, known):
    # A quoted value over two lines: the fast reader must not split it (falls back or
    # reports a count mismatch), and blank lines are skipped with true line numbers.
    p = _big(tmp_path / "big.csv", ["", 'L-x,"1\n2",0', "L-y,7,1"], 150_000)
    raw = read_file(p, known)
    rows = raw.table.to_pylist() if raw.verify is None or raw.verify() else None
    if rows is None:  # fast path refused it: the pipeline re-reads with the slow reader
        rows = read_file(p, known, fast=False).table.to_pylist()
    assert rows[-2]["LAN"] == "L-x" and rows[-2]["POS"] == "1\n2"
    assert rows[-1] == {"LAN": "L-y", "POS": "7", "DPD": "1", "_row_no": 150_006}
