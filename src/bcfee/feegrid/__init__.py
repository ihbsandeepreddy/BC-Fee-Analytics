"""The BC fee grid (effective 1 January 2026) as data, and as DuckDB macros for the tests.

``fee_grid.yaml`` holds every rate of the BC Commission Grids (Tables I to VII) in percent
and rupees. :func:`macros_sql` turns it into SQL macros, installed on every check run and
dashboard connection, so a test never hard-codes a rate:

=============================================  ==========================================
``base_rate_pct(product)``                     F1 / F3 / F7 base fee, % p.a.
``perf_fee_pct(ratio_pct)``                    Table I slab for a tranche's 90+DPD %
``perf_slab(ratio_pct)``                       Table I slab number (1-5; 6 = nil)
``coll_fee_pct(dpd_month_start, collected_by)``  Table II, with the Bank-agency 10%
``dpd_bucket_of(dpd)``                         0-60 / 61-90 / 91-180 / 181-360 / >360
``account_fee(account_type, opening_amount)``  Table III
``txn_fee(amount)``                            Table IV, with the minimum and maximum
``insurance_fee(insurance_type)``              Table V
``scheme_fee(scheme_type, scheme_date)``       Table VI, PMJJBY by season
``clawback_pct(complaints_pct)``               Table VII deduction %
``clawback_slab(complaints_pct)``              Table VII slab number (0 = no deduction)
``charges_share_pct()``, ``free_look_days()``  F4 share (50) and insurance free-look days
=============================================  ==========================================
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

GRID_PATH = Path(__file__).parent / "fee_grid.yaml"

FEE_CODES = ("F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9")


@lru_cache(maxsize=4)
def load_grid(path: str | Path = GRID_PATH) -> dict[str, Any]:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def stream_names(grid: dict[str, Any] | None = None) -> dict[str, str]:
    """``{"F1": "F1 MFI & BMS AUM fee", ...}``, as the programs write the fee tests."""
    g = grid or load_grid()
    return {k: f"{k} {v['name']}" for k, v in g["streams"].items()}


def _q(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def macros_sql(grid: dict[str, Any] | None = None) -> list[str]:
    """``CREATE MACRO`` statements for the grid (one statement per item)."""
    g = grid or load_grid()
    base = " ".join(f"WHEN {_q(k)} THEN {v}" for k, v in g["base_rate_pct"].items())
    perf = " ".join(
        f"WHEN r < {s['below_pct']} THEN {s['fee_pct']}" for s in g["performance_slabs"]
    )
    slab = " ".join(
        f"WHEN r < {s['below_pct']} THEN {i}" for i, s in enumerate(g["performance_slabs"], 1)
    )
    n_slabs = len(g["performance_slabs"]) + 1
    coll = " ".join(
        f"WHEN d BETWEEN {s['dpd_from']} AND {s['dpd_to']} THEN {s['fee_pct']}"
        for s in g["collection_slabs"]
    )
    acct = " ".join(f"WHEN {_q(k)} THEN {v}" for k, v in g["account_fee"].items())
    ins = " ".join(f"WHEN {_q(k)} THEN {v}" for k, v in g["insurance_fee"].items())
    sch = " ".join(f"WHEN {_q(k)} THEN {v}" for k, v in g["scheme_fee"].items())
    pmj = " ".join(f"WHEN {m} THEN {v}" for m, v in g["pmjjby_fee_by_month"].items())
    claw = " ".join(
        f"WHEN p > {s['above_pct']} THEN {s['deduction_pct']}" for s in g["clawback_slabs"]
    )
    claw_n = " ".join(
        f"WHEN p > {s['above_pct']} THEN {len(g['clawback_slabs']) - i}"
        for i, s in enumerate(g["clawback_slabs"])
    )
    lo, hi = g["transaction_fee_min"], g["transaction_fee_max"]
    return [
        f"CREATE OR REPLACE TEMP MACRO base_rate_pct(p) AS CASE p {base} ELSE NULL END",
        f"CREATE OR REPLACE TEMP MACRO perf_fee_pct(r) AS CASE {perf} ELSE 0 END",
        f"CREATE OR REPLACE TEMP MACRO perf_slab(r) AS CASE {slab} ELSE {n_slabs} END",
        "CREATE OR REPLACE TEMP MACRO coll_fee_pct(d, who) AS "
        f"CASE WHEN d IS NULL OR d <= 90 THEN 0 "
        f"WHEN who = 'BANK_AGENCY' THEN {g['bank_agency_fee_pct']} "
        f"ELSE CASE {coll} ELSE 0 END END",
        "CREATE OR REPLACE TEMP MACRO dpd_bucket_of(d) AS CASE WHEN d IS NULL THEN NULL "
        "WHEN d <= 60 THEN '0-60' WHEN d <= 90 THEN '61-90' WHEN d <= 180 THEN '91-180' "
        "WHEN d <= 360 THEN '181-360' ELSE '>360' END",
        "CREATE OR REPLACE TEMP MACRO account_fee(t, amt) AS CASE "
        f"WHEN t = 'FD' THEN least(coalesce(amt, 0) * {g['fd_fee_pct']} / 100, {g['fd_fee_cap']}) "
        f"ELSE CASE t {acct} ELSE 0 END END",
        "CREATE OR REPLACE TEMP MACRO txn_fee(amt) AS "
        f"least(greatest(coalesce(amt, 0) * {g['transaction_fee_pct']} / 100, {lo}), {hi})",
        f"CREATE OR REPLACE TEMP MACRO insurance_fee(t) AS CASE t {ins} ELSE 0 END",
        "CREATE OR REPLACE TEMP MACRO scheme_fee(t, d) AS CASE "
        f"WHEN t = 'PMJJBY' THEN CASE month(d) {pmj} ELSE 0 END "
        f"ELSE CASE t {sch} ELSE 0 END END",
        f"CREATE OR REPLACE TEMP MACRO clawback_pct(p) AS CASE {claw} ELSE 0 END",
        f"CREATE OR REPLACE TEMP MACRO clawback_slab(p) AS CASE {claw_n} ELSE 0 END",
        f"CREATE OR REPLACE TEMP MACRO charges_share_pct() AS {g['charges_share_pct']}",
        f"CREATE OR REPLACE TEMP MACRO free_look_days() AS {g['free_look_days']}",
    ]


__all__ = ["FEE_CODES", "GRID_PATH", "load_grid", "macros_sql", "stream_names"]
