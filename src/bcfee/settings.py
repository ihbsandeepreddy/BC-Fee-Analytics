"""Engagement settings: the yellow cells at the top of the A4A / A4B sheets.

Kept in ``<engagement>/settings.yaml`` and edited on the Start page. Every value is also
a placeholder in the tests' SQL (``{{threshold}}``, ``{{fy_start}}``, ``{{holidays}}`` ...).
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import yaml

from bcfee.storage import Engagement

FILE = "settings.yaml"

DEFAULTS: dict[str, Any] = {
    "client": "Bharat Financial Inclusion Limited",
    "period": "FY 2026-27 (1 Apr 2026 to 31 Mar 2027)",
    "fy_start": date(2026, 4, 1),
    "fy_end": date(2027, 3, 31),
    # Threshold in rupees: 50% of performance materiality is proposed; the partner approves
    # it before any comparison. This default only lets the tests run.
    "threshold": 100000,
    "prepared_by": "",
    "reviewed_by": "",
    # Bank holidays (Sundays are always odd days for DTL-02).
    "holidays": [],
}

#: Settings that are placeholders in SQL (the rest are labels for the papers).
SQL_KEYS = ("threshold", "fy_start", "fy_end", "holidays")


def _eng(e: Engagement | str | Path) -> Engagement:
    return e if isinstance(e, Engagement) else Engagement(Path(e).resolve())


def read(e: Engagement | str | Path) -> dict[str, Any]:
    """The engagement's settings, with defaults for anything not set."""
    p = _eng(e).root / FILE
    doc = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}
    out = {**DEFAULTS, **{k: v for k, v in doc.items() if k in DEFAULTS}}
    out["holidays"] = sorted(
        d if isinstance(d, date) else date.fromisoformat(str(d)) for d in out["holidays"] or []
    )
    for k in ("fy_start", "fy_end"):
        if not isinstance(out[k], date):
            out[k] = date.fromisoformat(str(out[k]))
    return out


def write(e: Engagement | str | Path, values: dict[str, Any]) -> Path:
    """Save settings (unknown keys are ignored). Returns the file."""
    e = _eng(e)
    cur = read(e)
    cur.update({k: v for k, v in values.items() if k in DEFAULTS})
    p = e.root / FILE
    p.write_text(
        "# Engagement settings (the yellow cells of A4A / A4B). Edited on the Start page.\n"
        + yaml.safe_dump(cur, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return p


def sql_params(e: Engagement | str | Path) -> dict[str, Any]:
    s = read(e)
    return {k: s[k] for k in SQL_KEYS}
