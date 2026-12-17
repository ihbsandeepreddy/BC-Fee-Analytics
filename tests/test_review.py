"""Sign-offs, review notes and the audit trail (no client data)."""

from __future__ import annotations

import pytest

from bcfee import signoff


def test_preparer_then_a_different_reviewer(engagement):
    e = engagement
    r = signoff.sign(e, ["FBF-01"], "reviewer", "AK", "run1")
    assert r["refused"] == {"FBF-01": "needs the preparer's sign-off on this run first"}
    assert signoff.sign(e, ["FBF-01", "ATC-01"], "preparer", "SR", "run1")["signed"] == [
        "FBF-01",
        "ATC-01",
    ]
    r = signoff.sign(e, ["FBF-01"], "reviewer", " sr ", "run1")
    assert "different person" in r["refused"]["FBF-01"]
    assert signoff.sign(e, ["FBF-01"], "reviewer", "AK", "run1")["signed"] == ["FBF-01"]
    st = signoff.state(e, "run1")
    assert st["FBF-01"]["reviewer"]["name"] == "AK" and not st["FBF-01"]["reviewer"]["stale"]
    assert st["ATC-01"]["reviewer"] is None
    # A later run makes the sign-offs stale.
    assert signoff.state(e, "run2")["FBF-01"]["preparer"]["stale"]
    assert signoff.summary(e, ["FBF-01", "ATC-01"], "run1") == {
        "analytics": 2,
        "prepared": 2,
        "reviewed": 1,
        "open_notes": 0,
    }
    # Withdrawing the preparation withdraws the review too.
    signoff.unsign(e, ["FBF-01"], "preparer", "SR", "re-perform")
    assert signoff.state(e, "run1")["FBF-01"] == {
        "preparer": None,
        "reviewer": None,
        "open_notes": 0,
    }


def test_open_note_blocks_the_review(engagement):
    e = engagement
    signoff.sign(e, ["ATC-01"], "preparer", "SR", "run1")
    n = signoff.raise_note(
        e, "ATC-01", "Agree the F1 rate to the signed BC agreement", "AK", "run1"
    )
    r = signoff.sign(e, ["ATC-01"], "reviewer", "AK", "run1")
    assert r["refused"] == {"ATC-01": "1 open review note(s)"}
    signoff.respond_note(e, n["id"], "Agreed to the BC agreement, schedule 2", "SR")
    signoff.clear_note(e, n["id"], "AK")
    (note,) = signoff.notes(e)
    assert note["status"] == "cleared" and note["response"].startswith("Agreed")
    assert signoff.sign(e, ["ATC-01"], "reviewer", "AK", "run1")["signed"] == ["ATC-01"]
    with pytest.raises(KeyError):
        signoff.clear_note(e, "nope", "AK")
    with pytest.raises(ValueError):
        signoff.raise_note(e, "ATC-01", "   ", "AK", "run1")


def test_the_trail_is_append_only_and_survives_a_torn_line(engagement):
    e = engagement
    signoff.log(e, "exported", kind="xlsx")
    with signoff.trail_path(e).open("a", encoding="utf-8") as f:
        f.write('{"id": "torn", "at"')  # a power cut mid-write
    signoff.log(e, "settings_saved")
    evs = signoff.events(e)
    assert [x["event"] for x in evs] == ["exported", "settings_saved"]
    assert all(x["id"] and x["at"] for x in evs)
