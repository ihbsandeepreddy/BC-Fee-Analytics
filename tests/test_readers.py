from datetime import date, datetime

import openpyxl
import pytest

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
