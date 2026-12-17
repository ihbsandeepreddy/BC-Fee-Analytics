"""Check catalog runner (blueprint module M6): YAML specs + SQL/Python implementations,
run on DuckDB over the Silver layer, writing the Results layer."""

from bcfee.checks.catalog import CheckSpec, checks_dir, load_catalog, load_implementation
from bcfee.checks.engine import CheckResult, RunContext, RunSummary, plan, run_checks

__all__ = [
    "CheckResult",
    "CheckSpec",
    "RunContext",
    "RunSummary",
    "checks_dir",
    "load_catalog",
    "load_implementation",
    "plan",
    "run_checks",
]
