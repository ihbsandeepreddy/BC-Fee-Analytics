"""Working-paper sign-offs, review notes and the engagement audit trail.

Everything is an event appended to ``review/audit_trail.jsonl`` (one JSON object a line,
never rewritten), so the file is the audit trail: who prepared and reviewed each analytic,
the review notes raised and cleared, and the engagement actions logged by the app (runs,
exports, settings and configuration changes).

Sign-off rules (SQC 1 / SA 220 review hierarchy):

* An analytic is signed off by a **preparer**, then a **reviewer** who is a different person.
* The reviewer cannot sign while the analytic has an open review note.
* A sign-off applies to the run it was given on; a later run makes it *stale* until signed
  again.
* Withdrawing a sign-off is an event too; nothing is deleted.
"""

from __future__ import annotations

import getpass
import json
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bcfee.storage import Engagement

ROLES = ("preparer", "reviewer")
_LOCK = threading.Lock()


def trail_path(e: Engagement) -> Path:
    return e.root / "review" / "audit_trail.jsonl"


def _now() -> str:
    return datetime.now(UTC).replace(tzinfo=None).isoformat(timespec="seconds")


def _user() -> str:
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001 - no login name on some systems
        return ""


def log(e: Engagement, event: str, **fields: Any) -> dict[str, Any]:
    """Append one event and return it. ``fields`` must be JSON-serialisable."""
    rec = {"id": uuid.uuid4().hex[:12], "at": _now(), "event": event, "os_user": _user(), **fields}
    p = trail_path(e)
    p.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(rec, ensure_ascii=False, default=str)
    with _LOCK:
        torn = False
        if p.exists() and p.stat().st_size:
            with p.open("rb") as f:
                f.seek(-1, 2)
                torn = f.read(1) != b"\n"
        with p.open("a", encoding="utf-8") as f:
            f.write(("\n" if torn else "") + line + "\n")  # never append to a torn line
    return rec


def events(e: Engagement) -> list[dict[str, Any]]:
    p = trail_path(e)
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue  # a torn last line (power cut) is skipped, not fatal
    return out


def _name(name: str | None) -> str:
    n = (name or "").strip()
    if not n:
        raise ValueError("enter your name or initials")
    return n


def notes(e: Engagement, evs: list[dict] | None = None) -> list[dict[str, Any]]:
    """Review notes with their current state (open or cleared), oldest first."""
    out: dict[str, dict[str, Any]] = {}
    for ev in evs if evs is not None else events(e):
        if ev["event"] == "note_raised":
            out[ev["id"]] = {
                "id": ev["id"],
                "ref": ev.get("ref"),
                "text": ev.get("text"),
                "raised_by": ev.get("name"),
                "raised_at": ev["at"],
                "run_id": ev.get("run_id"),
                "status": "open",
                "response": None,
                "cleared_by": None,
                "cleared_at": None,
            }
        elif ev["event"] in ("note_cleared", "note_responded") and ev.get("note_id") in out:
            n = out[ev["note_id"]]
            if ev.get("response"):
                n["response"] = ev["response"]
            if ev["event"] == "note_cleared":
                n.update(status="cleared", cleared_by=ev.get("name"), cleared_at=ev["at"])
    return list(out.values())


def state(e: Engagement, run_id: str | None = None) -> dict[str, dict[str, Any]]:
    """Current sign-offs by analytic ref: ``{ref: {preparer: {...}, reviewer: {...}, ...}}``.

    Each role holds the latest sign-off (name, at, run_id, stale) or ``None``; ``open_notes``
    counts open review notes on the ref.
    """
    evs = events(e)
    out: dict[str, dict[str, Any]] = {}
    for ev in evs:
        if ev["event"] not in ("signed", "unsigned"):
            continue
        for ref in ev.get("refs") or []:
            s = out.setdefault(ref, {"preparer": None, "reviewer": None})
            if ev["event"] == "signed":
                s[ev["role"]] = {"name": ev.get("name"), "at": ev["at"], "run_id": ev.get("run_id")}
            else:
                s[ev["role"]] = None
                if ev["role"] == "preparer":
                    s["reviewer"] = None
    for n in notes(e, evs):
        if n["status"] == "open" and n["ref"]:
            s = out.setdefault(n["ref"], {"preparer": None, "reviewer": None})
            s["open_notes"] = s.get("open_notes", 0) + 1
    for s in out.values():
        s.setdefault("open_notes", 0)
        for role in ROLES:
            if s[role] is not None:
                s[role]["stale"] = bool(
                    run_id and s[role]["run_id"] and s[role]["run_id"] != run_id
                )
    return out


def sign(
    e: Engagement,
    refs: list[str],
    role: str,
    name: str,
    run_id: str | None,
    comment: str | None = None,
) -> dict[str, Any]:
    """Sign ``refs`` off as preparer or reviewer.

    Returns ``{signed: [...], refused: {ref: why}}``.
    """
    if role not in ROLES:
        raise ValueError("role must be preparer or reviewer")
    who = _name(name)
    refs = [str(r) for r in refs if r]
    if not refs:
        raise ValueError("select at least one analytic")
    cur = state(e, run_id)
    ok, refused = [], {}
    for ref in refs:
        s = cur.get(ref, {"preparer": None, "reviewer": None, "open_notes": 0})
        if role == "reviewer":
            p = s["preparer"]
            if p is None or p.get("stale"):
                refused[ref] = "needs the preparer's sign-off on this run first"
                continue
            if p["name"].strip().lower() == who.lower():
                refused[ref] = "the reviewer must be a different person from the preparer"
                continue
            if s.get("open_notes"):
                refused[ref] = f"{s['open_notes']} open review note(s)"
                continue
        ok.append(ref)
    if ok:
        log(e, "signed", role=role, name=who, refs=ok, run_id=run_id, comment=comment or None)
    return {"signed": ok, "refused": refused}


def unsign(e: Engagement, refs: list[str], role: str, name: str, reason: str | None = None) -> dict:
    if role not in ROLES:
        raise ValueError("role must be preparer or reviewer")
    who = _name(name)
    refs = [str(r) for r in refs if r]
    if not refs:
        raise ValueError("select at least one analytic")
    log(e, "unsigned", role=role, name=who, refs=refs, reason=reason or None)
    return {"unsigned": refs}


def raise_note(e: Engagement, ref: str | None, text: str, name: str, run_id: str | None) -> dict:
    if not (text or "").strip():
        raise ValueError("write the review note")
    return log(
        e, "note_raised", ref=ref or None, text=text.strip(), name=_name(name), run_id=run_id
    )


def respond_note(e: Engagement, note_id: str, response: str, name: str) -> dict:
    if not any(n["id"] == note_id for n in notes(e)):
        raise KeyError(note_id)
    return log(
        e, "note_responded", note_id=note_id, response=(response or "").strip(), name=_name(name)
    )


def clear_note(e: Engagement, note_id: str, name: str, response: str | None = None) -> dict:
    n = next((n for n in notes(e) if n["id"] == note_id), None)
    if n is None:
        raise KeyError(note_id)
    if n["status"] == "cleared":
        raise ValueError("that note is already cleared")
    return log(
        e,
        "note_cleared",
        note_id=note_id,
        response=(response or "").strip() or None,
        name=_name(name),
    )


def summary(e: Engagement, refs: list[str], run_id: str | None) -> dict[str, Any]:
    """Counts for the engagement home and the closure checklist."""
    cur = state(e, run_id)
    prepared = sum(
        1 for r in refs if (s := cur.get(r)) and s["preparer"] and not s["preparer"]["stale"]
    )
    reviewed = sum(
        1 for r in refs if (s := cur.get(r)) and s["reviewer"] and not s["reviewer"]["stale"]
    )
    open_notes = sum(1 for n in notes(e) if n["status"] == "open")
    return {
        "analytics": len(refs),
        "prepared": prepared,
        "reviewed": reviewed,
        "open_notes": open_notes,
    }
