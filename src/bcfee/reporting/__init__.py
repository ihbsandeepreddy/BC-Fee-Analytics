"""Reporting (blueprint module M9): run results for screens and the audit file."""

from bcfee.reporting.results import RunData, check_table, list_runs, load_run, sample_size
from bcfee.reporting.summary import by_fee, by_type
from bcfee.reporting.workbook import write_working_papers

__all__ = [
    "RunData",
    "check_table",
    "by_fee",
    "by_type",
    "list_runs",
    "load_run",
    "sample_size",
    "write_summary_pdf",
    "write_working_papers",
]


def write_summary_pdf(*args, **kwargs):
    """See :func:`bcfee.reporting.pdf.write_summary_pdf` (needs the ``pdf`` extra)."""
    from bcfee.reporting.pdf import write_summary_pdf as _write

    return _write(*args, **kwargs)
