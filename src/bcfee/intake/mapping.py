"""Map client headers to standard column names.

For each header, in order:

1. **confirmed**  an auditor-confirmed entry in ``mappings/<report>.yaml`` (``null`` there
   means "ignore this header").
2. **exact**      the normalised header equals the standard name or an alias of a
   column of *this* report.
3. **other_report** it matches a standard column of a different report. Recorded, kept in
   Bronze, not loaded to Silver (the Silver schema is the report's standard columns).
4. **fuzzy**      close to one of this report's names/aliases (difflib ratio >=
   ``FUZZY_CUTOFF``). A suggestion only: it is not loaded until an auditor confirms it.
   A header listed as a suggestion for a column (``suggestions:`` in aliases.yaml, such as
   UCID for the customer ID) is always a suggestion, never matched by itself.
5. **unmapped**   none of the above.

Two headers that land on the same standard column are both marked **conflict** and neither
is loaded until one is confirmed.

Mapping file format (``mappings/<report>.yaml``)::

    report: loan_master
    confirmed:            # edited by the auditor; wins over everything
      "Loan A/c":  lan
      "Remarks":   null   # ignore
    files:                # confirmed for one file, by as-on date; wins for that file
      2026-10-31: {"Loan No": lan}
    pending:              # rewritten on every load: suggestions and unmapped headers
      "Disbursmnt Dt": {suggestion: disbursement_date, score: 0.91}
"""

from __future__ import annotations

import difflib
from datetime import date
from pathlib import Path

import yaml

from bcfee.dictionary import Dictionary, ReportSpec, normalise_header, squash
from bcfee.storage.manifest import ColumnMapping

#: libyaml when available: about 5x faster on the large dictionary and catalog.
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

FUZZY_CUTOFF = 0.85

LOADED_METHODS = {"exact", "confirmed"}


def _read(path: Path) -> dict:
    if not path.exists():
        return {}
    return yaml.load(path.read_text(encoding="utf-8"), Loader=_YAML_LOADER) or {}


def read_confirmed(path: Path, tape: date | None = None) -> dict[str, str | None]:
    """The report's confirmed mappings. With ``tape``: as the file of that as-on date uses
    them, where its own choices win over the report's."""
    doc = _read(path)
    confirmed = dict(doc.get("confirmed") or {})
    own = read_own(path, tape, doc) if tape else {}
    if not own:
        return confirmed
    filled = set(own.values()) - {None}
    return {h: s for h, s in confirmed.items() if h not in own and s not in filled} | own


def read_own(path: Path, tape: date, doc: dict | None = None) -> dict[str, str | None]:
    """What the auditor confirmed for the file of one as-on date."""
    files = (_read(path) if doc is None else doc).get("files") or {}
    return dict(files.get(str(tape)) or {})


def write_confirmed(
    path: Path,
    report: str,
    confirmed: dict[str, str | None],
    files: dict[str, dict[str, str | None]] | None = None,
    pending: dict | None = None,
) -> None:
    """Write the mapping file. ``files`` / ``pending`` left out: kept as they are."""
    doc = _read(path)
    pending = (doc.get("pending") or {}) if pending is None else pending
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "# Header mapping for this report. Move an entry into `confirmed` (header: standard\n"
        "# name, or null to ignore) and re-run `bcfee standardise` to apply it. `files` holds\n"
        "# what was confirmed for the file of one as-on date: it wins for that file.\n"
        + yaml.safe_dump(
            {
                "report": report,
                "confirmed": confirmed,
                "files": (doc.get("files") or {}) if files is None else files,
                "pending": {k: v for k, v in pending.items() if k not in confirmed},
            },
            sort_keys=False,
            allow_unicode=True,
        ),
        encoding="utf-8",
    )


def write_mapping_file(path: Path, report: str, mappings: list[ColumnMapping]) -> None:
    """Rewrite ``pending`` from this load; keep what the auditor confirmed."""
    pending = {
        m.source: (
            {"suggestion": m.standard, "score": round(m.score, 3), "reason": m.method}
            if m.standard
            else {"suggestion": None, "reason": m.method}
        )
        for m in mappings
        if m.method not in LOADED_METHODS and m.method != "ignored"
    }
    write_confirmed(path, report, read_confirmed(path), pending=pending)


def map_headers(
    d: Dictionary,
    report: ReportSpec,
    headers: list[str],
    confirmed: dict[str, str | None] | None = None,
    strict: bool = False,
) -> list[ColumnMapping]:
    """``strict``: two headings confirmed for one column are an error, not a conflict."""
    confirmed = confirmed or {}
    local: dict[str, str] = {}
    for c in report.columns:
        for k in c.match_keys:
            local.setdefault(k, c.name)
    choices = list(local)
    hints = {squash(normalise_header(h)): c.name for c in report.columns for h in c.hints}

    out: list[ColumnMapping] = []
    for h in headers:
        if h in confirmed:
            std = confirmed[h]
            if std is not None and not report.has_column(std):
                raise ValueError(f"confirmed mapping {h!r} -> {std!r}: not a {report.name} column")
            out.append(
                ColumnMapping(source=h, standard=std, method="confirmed" if std else "ignored")
            )
            continue
        n = normalise_header(h)
        if squash(n) in hints:
            out.append(
                ColumnMapping(source=h, standard=hints[squash(n)], method="fuzzy", score=0.0)
            )
        elif n in local:
            out.append(ColumnMapping(source=h, standard=local[n], method="exact"))
        elif n in d.alias_index:
            out.append(ColumnMapping(source=h, standard=d.alias_index[n], method="other_report"))
        else:
            best = difflib.get_close_matches(n, choices, n=1, cutoff=FUZZY_CUTOFF)
            if best:
                score = difflib.SequenceMatcher(None, n, best[0]).ratio()
                out.append(
                    ColumnMapping(source=h, standard=local[best[0]], method="fuzzy", score=score)
                )
            else:
                out.append(ColumnMapping(source=h, standard=None, method="unmapped", score=0.0))

    # Conflicts: two loadable headers on one standard column.
    targets: dict[str, list[int]] = {}
    for i, m in enumerate(out):
        if m.method in LOADED_METHODS and m.standard:
            targets.setdefault(m.standard, []).append(i)
    for std, idx in targets.items():
        if len(idx) < 2:
            continue
        conf = [i for i in idx if out[i].method == "confirmed"]
        if len(conf) > 1 and strict:
            names = ", ".join(out[i].source for i in conf)
            raise ValueError(
                f"Two headings are set to {std}: {names}. Keep one and change the other."
            )
        for i in idx:
            if i not in conf or len(conf) > 1:
                out[i] = ColumnMapping(source=out[i].source, standard=std, method="conflict")
    return out


def loaded_columns(mappings: list[ColumnMapping]) -> dict[str, str]:
    """standard name -> source header, for the mappings that load into Silver."""
    return {m.standard: m.source for m in mappings if m.method in LOADED_METHODS and m.standard}
