"""Load every library the app needs, once, before first use.

Windows Smart App Control can block a library the first time it sees it, while it looks the
file up online, and allow it a few seconds later. Installing runs this check with retries so
that happens here and not in the middle of a review.
"""

import importlib
import sys
import time

MODULES = (
    "duckdb",
    "numpy",
    "pandas",
    "pyarrow",
    "pyarrow.parquet",
    "pyarrow.compute",
    "pydantic",
    "yaml",
    "openpyxl",
    "reportlab.platypus",
    "bcfee.api",
    "bcfee.checks",
    "bcfee.intake",
    "bcfee.reporting",
    "bcfee.reporting.pdf",
    "bcfee.reporting.portfolio",
    "bcfee.reporting.workbook",
    "bcfee.config_io",
    "bcfee.settings",
    "bcfee.tools",
    "bcfee.window",
)


def missing() -> list[tuple[str, str]]:
    bad = []
    for name in MODULES:
        try:
            importlib.import_module(name)
        except ImportError as exc:
            bad.append((name, str(exc)))
    return bad


def main() -> int:
    # A failed import leaves half-loaded modules behind, so each retry is a new process:
    # the caller loops on the exit code.
    bad = missing()
    if not bad:
        print("Self-check passed.")
        return 0
    for name, why in bad[:3]:
        print(f"  could not load {name}: {why}")
    time.sleep(5)
    return 1


if __name__ == "__main__":
    sys.exit(main())
