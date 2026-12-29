"""Work out which report a client file is.

1. **File name.** The normalised file name is searched for each report's standard name and
   report list client variants as whole words; the longest match wins (so "Repayment Schedule"
   beats "Repayment Report"). When several reports share the longest match (report list lists
   "Employee Master" for both Related Party List and HR Master), headers decide.
2. **Headers.** Otherwise each report is scored by the Jaccard overlap between its standard
   columns and the file's mapped headers. The best report must score at least
   ``MIN_HEADER_SCORE`` and beat the runner-up by ``MIN_MARGIN``; else detection fails and
   the user names the report explicitly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from bcfee.dictionary import Dictionary, ReportSpec, normalise_header

MIN_HEADER_SCORE = 0.2
MIN_MARGIN = 0.05


class DetectionError(ValueError):
    def __init__(self, message: str, candidates: list[tuple[str, float]]):
        super().__init__(message)
        self.candidates = candidates


@dataclass
class Detection:
    report: str  # slug
    method: str  # explicit | filename | headers
    score: float
    candidates: list[tuple[str, float]] = field(default_factory=list)


def header_score(report: ReportSpec, headers: list[str]) -> float:
    """Jaccard overlap of the report's columns and the headers that map to them. A client
    file's additional columns neither help nor hurt: they are not evidence of a report."""
    norm = {normalise_header(h) for h in headers}
    core = [c for c in report.columns if not c.additional]
    extra = sum(1 for c in report.columns if c.additional and norm.intersection(c.match_keys))
    matched = sum(1 for c in core if norm.intersection(c.match_keys))
    union = len(core) + len(headers) - extra - matched
    return matched / union if union else 0.0


def _filename_matches(d: Dictionary, filename: str) -> list[tuple[str, int]]:
    text = f" {normalise_header(Path(filename).stem)} "
    out: list[tuple[str, int]] = []
    for r in d.reports:
        names = (r.name, *r.name_variants)
        best = max(
            (len(n) for n in (normalise_header(x) for x in names) if n and f" {n} " in text),
            default=0,
        )
        if best:
            out.append((r.slug, best))
    return out


def detect_report(
    d: Dictionary, filename: str, headers: list[str], explicit: str | None = None
) -> Detection:
    if explicit:
        return Detection(report=d.report(explicit).slug, method="explicit", score=1.0)

    scored = sorted(
        ((r.slug, round(header_score(r, headers), 4)) for r in d.reports),
        key=lambda x: -x[1],
    )
    by_slug = dict(scored)

    fm = _filename_matches(d, filename)
    if fm:
        longest = max(n for _, n in fm)
        tied = [s for s, n in fm if n == longest]
        pick = max(tied, key=lambda s: by_slug[s])
        return Detection(report=pick, method="filename", score=by_slug[pick], candidates=scored[:5])

    top = scored[0]
    second = scored[1] if len(scored) > 1 else (None, 0.0)
    if top[1] >= MIN_HEADER_SCORE and top[1] - second[1] >= MIN_MARGIN:
        return Detection(report=top[0], method="headers", score=top[1], candidates=scored[:5])
    raise DetectionError(
        f"cannot tell which report {Path(filename).name} is; best matches "
        + ", ".join(f"{s} ({v:.2f})" for s, v in scored[:3])
        + ". Pass the report explicitly.",
        scored[:5],
    )
