import random

import pytest

from bcfee.intake.detect import DetectionError, detect_report
from bcfee.intake.mapping import loaded_columns, map_headers, read_confirmed, write_mapping_file


def test_detect_by_filename(dictionary):
    assert detect_report(dictionary, "01_Portfolio_file_Mar27.csv", ["x"]).report == "portfolio"
    assert detect_report(dictionary, "Disbursement register.xlsx", ["x"]).report == "disbursements"
    assert detect_report(dictionary, "complaints FY27.csv", ["x"]).report == "complaints"
    assert detect_report(dictionary, "GL Fee ledger.csv", ["x"]).report == "fee_ledger"
    d = detect_report(dictionary, "AEPS transactions.csv", ["Transaction ID"])
    assert (d.report, d.method) == ("cash_transactions", "filename")


def test_detect_filename_tie_broken_by_headers(dictionary):
    # "accounts" names both Accounts opened and the scheme enrolments' account column; a
    # generic name falls back to the headers.
    acc = detect_report(
        dictionary,
        "bfil data.csv",
        ["Account Number", "Account Type", "Account Opening Date", "Opening Amount"],
    )
    sch = detect_report(
        dictionary,
        "bfil data.csv",
        ["Enrolment ID", "Scheme Type", "Scheme Date", "Account Number"],
    )
    assert (acc.report, sch.report) == ("accounts_opened", "scheme_enrolments")


def test_detect_by_headers(dictionary):
    coll = dictionary.report("collections")
    headers = [c.aliases[0] if c.aliases else c.name for c in coll.columns]
    d = detect_report(dictionary, "upload_123.csv", headers)
    assert (d.report, d.method) == ("collections", "headers")


def test_detect_ambiguous_raises(dictionary):
    with pytest.raises(DetectionError) as exc:
        detect_report(dictionary, "upload_123.csv", ["Loan Account No"])
    assert exc.value.candidates


def test_detect_explicit(dictionary):
    assert detect_report(dictionary, "x.csv", [], explicit="Fee ledger and invoices").report == (
        "fee_ledger"
    )
    assert detect_report(dictionary, "x.csv", [], explicit="11").report == "complaints"


def test_every_alias_of_every_report_maps_exactly(dictionary):
    """Scrambled client headers (random alias, random case and punctuation) map back."""
    rnd = random.Random(7)
    for r in dictionary.reports:
        headers, expected = [], {}
        for c in r.columns:
            h = rnd.choice([c.name, *c.aliases])
            h = rnd.choice([h, h.upper(), h.lower(), h.replace(" ", "_"), h + "."])
            headers.append(h)
            expected[h] = c.name
        m = map_headers(dictionary, r, headers)
        assert {x.source: x.standard for x in m} == expected, r.name
        assert all(x.method == "exact" for x in m), r.name


def test_mapping_methods(dictionary):
    lm = dictionary.report("disbursements")
    m = {
        x.source: x
        for x in map_headers(
            dictionary,
            lm,
            ["Loan Account No", "Disbursmnt Date", "Closing POS", "Internal Note", "Br Code"],
        )
    }
    assert m["Loan Account No"].method == "exact"
    assert m["Disbursmnt Date"].method == "fuzzy"
    assert m["Disbursmnt Date"].standard == "disbursement_date"
    assert m["Closing POS"].method == "other_report"  # a Portfolio file column
    assert m["Internal Note"].method == "unmapped"
    assert loaded_columns(list(m.values())) == {"lan": "Loan Account No", "branch_code": "Br Code"}


def test_conflict_and_confirmed(dictionary):
    lm = dictionary.report("disbursements")
    m = map_headers(dictionary, lm, ["Loan No", "LAN", "Disbursmnt Date", "Internal Note"])
    assert [x.method for x in m[:2]] == ["conflict", "conflict"]
    assert "lan" not in loaded_columns(m)

    confirmed = {"LAN": "lan", "Disbursmnt Date": "disbursement_date", "Internal Note": None}
    m = map_headers(
        dictionary, lm, ["Loan No", "LAN", "Disbursmnt Date", "Internal Note"], confirmed
    )
    assert [x.method for x in m] == ["conflict", "confirmed", "confirmed", "ignored"]
    assert loaded_columns(m) == {"lan": "LAN", "disbursement_date": "Disbursmnt Date"}

    with pytest.raises(ValueError, match="not a Disbursement register column"):
        map_headers(dictionary, lm, ["X"], {"X": "closing_pos"})


def test_mapping_file_keeps_confirmed(dictionary, tmp_path):
    lm = dictionary.report("disbursements")
    path = tmp_path / "disbursements.yaml"
    path.write_text("report: disbursements\nconfirmed:\n  Loan A/c: lan\n", encoding="utf-8")
    m = map_headers(dictionary, lm, ["Loan A/c", "Disbursmnt Date"], read_confirmed(path))
    write_mapping_file(path, "disbursements", m)
    assert read_confirmed(path) == {"Loan A/c": "lan"}
    assert "Disbursmnt Date" in path.read_text(encoding="utf-8")
