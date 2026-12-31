"""Run summary in the programs' own terms: coverage by Type of Analytics and by fee stream.

* :func:`by_type` - one row per Type of Analytics (DCI, CRC ... FEF), in program order:
  tests, tests run, tests without data, tests with exceptions, exceptions, open items and
  amount at risk, with a Status of ``Done`` (every test ran and every exception has a
  decision) or ``Open``.
* :func:`by_fee` - one row per fee stream F1 to F9: the tests written for that stream, their
  exceptions and open items, and (when a catalog connection is given) the recomputed fee,
  the booked fee and the difference over the period.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from bcfee.reporting.results import RunData, check_table, program_name
from bcfee.schemas import CheckStatus

_NOT_RUN = {CheckStatus.NOT_RUN.value, CheckStatus.NOT_STARTED.value}
_BAD = _NOT_RUN | {CheckStatus.FAILED.value}


def has_working_papers(root: Path, run_id: str) -> bool:
    return any((root / "exports").glob(f"run_id={run_id[:8]}*/Analytics_Workbook_*.xlsx"))


def _tally(rows: list[dict]) -> dict[str, Any]:
    not_run = [c["ref"] for c in rows if c["run_status"] in _NOT_RUN]
    failed = [c["ref"] for c in rows if c["run_status"] == CheckStatus.FAILED.value]
    open_ = sum(int(c["open"] or 0) for c in rows)
    done = bool(rows) and not any(c["run_status"] in _BAD for c in rows) and open_ == 0
    return {
        "tests": len(rows),
        "run": len(rows) - len(not_run) - len(failed),
        "no_data": len(not_run),
        "with_exceptions": sum(1 for c in rows if c["exceptions"]),
        "exceptions": sum(int(c["exceptions"] or 0) for c in rows),
        "open": open_,
        "amount_at_risk": sum(float(c["amount_at_risk"] or 0) for c in rows),
        "status": "Done" if done else "Open",
        "not_run": ", ".join(not_run),
        "failed": ", ".join(failed),
    }


def _covers(fee_tests: str, code: str) -> bool:
    """True if a test's "Intended for which BC Fee test" names ``code`` (tests for "All fees"
    are counted under Types of Analytics, not under each stream)."""
    return code in [f.strip().split(" ", 1)[0] for f in fee_tests.split(",") if f.strip()]


def by_type(run: RunData) -> list[dict[str, Any]]:
    """One row per Type of Analytics, in program order (Basic Analytics, then Fraud Risk
    Analytics)."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for c in check_table(run):
        groups.setdefault((c["sheet"], c["group"]), []).append(c)
    return [
        {
            "sheet": sheet,
            "program": program_name(sheet),
            "type": group,
            "code": rows[0]["group_code"],
            **_tally(rows),
        }
        for (sheet, group), rows in groups.items()
    ]


def by_fee(run: RunData, con=None, start=None, end=None) -> list[dict[str, Any]]:
    """One row per fee stream F1 to F9: tests intended for it and their results; with a
    catalog connection (see :func:`bcfee.reporting.portfolio.connect`), also the recomputed
    and booked fee over the period and the difference."""
    from bcfee.feegrid import stream_names

    names = stream_names()
    checks = check_table(run)
    money: dict[str, dict] = {}
    if con is not None:
        from bcfee.reporting.portfolio import fee_summary

        df = fee_summary(con, start, end)
        money = {r["fee_code"]: r for r in df.to_dict("records")}
    out = []
    for code, name in names.items():
        rows = [c for c in checks if _covers(c["fee_tests"], code)]
        m = money.get(code, {})
        out.append(
            {
                "fee_code": code,
                "stream": name,
                **_tally(rows),
                "tests_list": ", ".join(c["ref"] for c in rows),
                "recomputed": m.get("recomputed"),
                "booked": m.get("booked"),
                "difference": m.get("difference"),
                **{
                    k: m.get(k)
                    for k in (
                        "recomputed_once",
                        "dup_loans",
                        "dup_rows",
                        "dup_pos",
                        "dup_fee",
                        "dup_note",
                    )
                },
            }
        )
    return out
