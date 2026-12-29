"""Engagement settings: the yellow cells of the A4A / A4B sheets, test parameters and team.

Kept in ``<engagement>/settings.yaml`` (a configuration file, rewritten on save; the data
layers stay immutable) and edited on the Analytics settings screen. Everything has a
default, so an engagement with no file runs as before.

* engagement values - ``client``, ``period``, ``fy_start``, ``fy_end``, ``threshold``
  (rupees) and ``holidays``. Every one of :data:`SQL_KEYS` is also a placeholder in the
  tests' SQL (``{{threshold}}``, ``{{fy_start}}``, ``{{holidays}}`` ...).
* ``params`` - values for the tests' parameters, by ``"<ref>:<name>"`` (``"CTT-01:sd_limit"``).
  A value set here replaces the default in that test's SQL. :func:`parameter_catalog` lists
  every parameter, grouped by type of analytics for the settings screen.
* ``product_tags`` - what each business vertical of the client's portfolio file is for the
  fee: ``{"RLMS": "MFI"}`` (:data:`PRODUCTS`). The catalog fills a blank product type from
  it, so a change applies at once, with nothing to reload.
* ``review`` - the review period (blank = the financial year).
* ``team`` - the engagement team shown on the working papers and offered on sign-offs.

:func:`read` / :func:`write` work on the flat engagement values; :func:`load_settings` /
:func:`save_settings` on the whole document.
"""

from __future__ import annotations

import copy
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from bcfee.storage import Engagement

FILE = "settings.yaml"

_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

#: The engagement values (top level of the file).
ENGAGEMENT: dict[str, Any] = {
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

#: The fee's products: MFI and BMS (F1), BSS (F3), OTHER (F7, other loan products).
PRODUCTS = ("MFI", "BMS", "BSS", "OTHER")

DEFAULTS: dict[str, Any] = {
    **ENGAGEMENT,
    "review": {"period_start": None, "period_end": None},
    "params": {},
    "product_tags": {},
    "team": {"firm": "", "frn": "", "partner": "", "preparer": "", "reviewer": ""},
    # The analytics workbook: the sheet password (cells other than the team's inputs are
    # locked; Excel's sheet protection stops edits, it is not encryption), how many
    # high-risk samples and customers to list, and the tolerable deviation for the
    # Input reports reconciliation (variance % above it is highlighted).
    "workbook": {
        "password": "Brahma@1953",
        "risk_samples": 25,
        "risk_customers": 25,
        "tolerable_deviation_pct": 0,
    },
}

#: Settings that are placeholders in SQL (the rest are labels for the papers).
SQL_KEYS = ("threshold", "fy_start", "fy_end", "holidays")


def _eng(e: Engagement | str | Path) -> Engagement:
    return e if isinstance(e, Engagement) else Engagement(Path(e).resolve())


def settings_path(e: Engagement | str | Path) -> Path:
    return _eng(e).root / FILE


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if (
            isinstance(v, dict)
            and isinstance(out.get(k), dict)
            and k not in ("params", "product_tags")
        ):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _as_date(v: Any, what: str) -> date:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v).strip())
    except ValueError as exc:
        raise ValueError(f"{what} must be a date (YYYY-MM-DD)") from exc


def load_settings(e: Engagement | str | Path) -> dict[str, Any]:
    """The whole settings document, with defaults for anything not set."""
    p = settings_path(e)
    doc = yaml.load(p.read_text(encoding="utf-8"), Loader=_YAML_LOADER) if p.exists() else {}
    doc = {k: v for k, v in (doc or {}).items() if k in DEFAULTS}
    s = _merge(DEFAULTS, doc)
    s["holidays"] = sorted(_as_date(d, "holiday") for d in s["holidays"] or [])
    for k in ("fy_start", "fy_end"):
        s[k] = _as_date(s[k], k.replace("_", " "))
    return s


def _validate(s: dict[str, Any]) -> dict[str, Any]:
    for k in ("fy_start", "fy_end"):
        s[k] = _as_date(s[k], k.replace("_", " "))
    if s["fy_start"] > s["fy_end"]:
        raise ValueError("the financial year ends before it starts")
    hol = s.get("holidays") or []
    if isinstance(hol, str):
        hol = [h for h in hol.replace(",", "\n").splitlines() if h.strip()]
    s["holidays"] = sorted({_as_date(h, "holiday") for h in hol})
    try:
        s["threshold"] = float(s["threshold"])
    except (TypeError, ValueError) as exc:
        raise ValueError("the threshold must be an amount in rupees") from exc
    if s["threshold"] < 0:
        raise ValueError("the threshold cannot be negative")
    if s["threshold"] == int(s["threshold"]):
        s["threshold"] = int(s["threshold"])
    for k in ("client", "period", "prepared_by", "reviewed_by"):
        s[k] = str(s.get(k) or "").strip()
    for k in ("period_start", "period_end"):
        v = s["review"].get(k)
        s["review"][k] = None if v in ("", None) else _as_date(v, k.replace("_", " ")).isoformat()
    r = s["review"]
    if r["period_start"] and r["period_end"] and r["period_start"] > r["period_end"]:
        raise ValueError("the review period ends before it starts")
    s["team"] = {k: str(v or "").strip() for k, v in (s.get("team") or {}).items()}
    wb = s["workbook"]
    wb["password"] = str(wb.get("password") or "")
    for k, lo, hi in (("risk_samples", 0, 5000), ("risk_customers", 0, 5000)):
        try:
            wb[k] = int(wb.get(k) or 0)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{k.replace('_', ' ')} must be a whole number") from exc
        if not lo <= wb[k] <= hi:
            raise ValueError(f"{k.replace('_', ' ')} must be between {lo} and {hi}")
    try:
        wb["tolerable_deviation_pct"] = float(wb.get("tolerable_deviation_pct") or 0)
    except (TypeError, ValueError) as exc:
        raise ValueError("the tolerable deviation must be a percentage") from exc
    tags = {" ".join(str(k).upper().split()): v for k, v in (s.get("product_tags") or {}).items()}
    s["product_tags"] = {k: str(v).upper() for k, v in tags.items() if v not in ("", None)}
    if bad := sorted({v for v in s["product_tags"].values() if v not in PRODUCTS}):
        raise ValueError(f"a product must be one of {', '.join(PRODUCTS)}, not {', '.join(bad)}")
    s["params"] = {k: v for k, v in (s.get("params") or {}).items() if v not in ("", None)}
    return s


def save_settings(e: Engagement | str | Path, doc: dict[str, Any]) -> dict[str, Any]:
    """Validate, merge over the defaults and write; returns the stored settings."""
    s = _validate(_merge(DEFAULTS, {k: v for k, v in (doc or {}).items() if k in DEFAULTS}))
    settings_path(e).write_text(
        "# Engagement settings (the yellow cells of A4A / A4B). Edited in the app.\n"
        + yaml.safe_dump(s, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    return load_settings(e)


def read(e: Engagement | str | Path) -> dict[str, Any]:
    """The engagement values (flat), with defaults for anything not set."""
    s = load_settings(e)
    return {k: s[k] for k in ENGAGEMENT}


def write(e: Engagement | str | Path, values: dict[str, Any]) -> Path:
    """Save engagement values (unknown keys are ignored), keeping the rest. Returns the file."""
    cur = load_settings(e)
    cur.update({k: v for k, v in values.items() if k in ENGAGEMENT})
    save_settings(e, cur)
    return settings_path(e)


def sql_params(e: Engagement | str | Path) -> dict[str, Any]:
    s = read(e)
    return {k: s[k] for k in SQL_KEYS}


# --- test parameters ---------------------------------------------------------------------

_WORDS = {
    "pct": "%",
    "sd": "SD",
    "dpd": "DPD",
    "lpf": "LPF",
    "qe": "quarter-end",
    "wo": "write-off",
    "n": "N",
}


def _label(name: str) -> str:
    out = " ".join(_WORDS.get(w, w) for w in name.split("_")).replace(" %", " (%)")
    return out[:1].upper() + out[1:]


def _unit(name: str) -> str:
    if name.endswith("_pct"):
        return "%"
    if name.endswith("_days"):
        return "days"
    if name.endswith("_months"):
        return "months"
    if name in ("min_deposit", "tolerance"):
        return "₹"
    return ""


def parameter_catalog(catalog: dict) -> list[dict[str, Any]]:
    """Every parameter of the tests in ``catalog`` (``{ref: CheckSpec}``), one row per test
    and parameter: key (``ref:name``), label, unit, default, the test and its section (the
    type of analytics), in program order."""
    from bcfee.checks.catalog import load_implementation

    out: list[dict[str, Any]] = []
    for ref, spec in catalog.items():
        impl = load_implementation(spec)
        defaults = {**(impl.params if impl else {}), **spec.param_defaults()}
        for name, default in defaults.items():
            out.append(
                {
                    "key": f"{ref}:{name}",
                    "name": name,
                    "label": _label(name),
                    "unit_label": _unit(name),
                    "default": default,
                    "ref": ref,
                    "title": spec.title,
                    "section": spec.group or spec.sheet,
                    "sheet": spec.sheet,
                }
            )
    return out


def check_params(e: Engagement | str | Path, catalog: dict) -> dict[str, dict[str, Any]]:
    """Per-test overrides for :func:`bcfee.checks.run_checks` from the saved settings."""
    out: dict[str, dict[str, Any]] = {}
    for key, v in load_settings(e)["params"].items():
        ref, _, name = str(key).partition(":")
        if ref in catalog and name:
            out.setdefault(ref, {})[name] = v
    return out
