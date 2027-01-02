"""The auditor's workflow as plain functions, for the dashboards and scripts.

Everything the command line does, without the ``bcfee`` executable: create or open an
engagement in a workspace folder, check the engagement's PII key, load client files (from
uploads or a folder), confirm header mappings and rebuild Silver, and list exports.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

import yaml

from bcfee.dictionary import load_dictionary
from bcfee.intake import ingest_file, restandardise
from bcfee.intake.mapping import (
    LOADED_METHODS,
    map_headers,
    read_confirmed,
    read_own,
    write_confirmed,
)
from bcfee.intake.pipeline import WAITING, LoadRefused
from bcfee.intake.readers import CSV_SUFFIXES, XLSX_SUFFIXES
from bcfee.intake.standardise import make_token
from bcfee.storage import Engagement, Manifest
from bcfee.storage.catalog import refresh_catalog
from bcfee.storage.files import drop_old_versions
from bcfee.storage.manifest import LoadRecord

#: libyaml when available: about 5x faster on the large dictionary and catalog.
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

SUPPORTED_SUFFIXES = CSV_SUFFIXES | XLSX_SUFFIXES
KEY_CHECK_FILE = "pii_key_check.txt"
_KEY_CHECK_VALUE = "bcfee-engagement-key-check"
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,79}$")
_WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {
    f"{d}{i}" for d in ("COM", "LPT") for i in range(10)
}


def default_workspace() -> Path:
    """``BCFEE_HOME`` if set, else ``~/Lekha/bc-fee-engagements``."""
    env = os.environ.get("BCFEE_HOME")
    return Path(env).expanduser() if env else Path.home() / "Lekha" / "bc-fee-engagements"


def list_engagements(workspace: str | Path) -> list[Path]:
    """Engagement folders (those with the layer folders) in a workspace.

    A synthetic book folder (``<name>-synthetic-book``) also has a ``manifest.json`` but no
    ``landing`` folder, so it is not listed."""
    ws = Path(workspace).expanduser()
    if not ws.is_dir():
        return []
    return sorted(p for p in ws.iterdir() if p.is_dir() and (p / "landing").is_dir())


def create_engagement(workspace: str | Path, name: str) -> Engagement:
    """Create (or open) ``<workspace>/<name>``. Names: letters, digits, space, ``_ . -``."""
    name = name.strip()
    # Windows maps "CON", "nul.txt", "a." etc. to devices or other names, not to a folder.
    reserved = name.split(".")[0].strip().upper() in _WINDOWS_RESERVED or name.endswith(".")
    if not _NAME.match(name) or reserved:
        raise ValueError(
            "use letters, digits, spaces, '_', '.' or '-' (up to 80), starting with a letter "
            "or digit, not ending in '.' and not a Windows device name such as CON or NUL"
        )
    e = Engagement.create(Path(workspace).expanduser() / name)
    m = Manifest.read(e)
    if not e.manifest_path.exists():
        m.write(e)
    return e


def key_bytes(text: str) -> bytes:
    """The PII key as typed: hex if it parses as hex, else the UTF-8 text."""
    text = text.strip()
    try:
        return bytes.fromhex(text)
    except ValueError:
        return text.encode("utf-8")


def check_pii_key(e: Engagement, key: bytes) -> bool:
    """True if ``key`` is this engagement's key. The first key used is remembered as a
    keyed check value (the key itself is never stored), so a typo in a later session is
    caught before it tokenises data with a different key."""
    path = e.root / KEY_CHECK_FILE
    check = make_token(key, _KEY_CHECK_VALUE)
    if not path.exists():
        path.write_text(check + "\n", encoding="utf-8")
        return True
    return path.read_text(encoding="utf-8").strip() == check


def key_status(e: Engagement, key: bytes | None) -> str:
    """``none`` (no key typed), ``new`` (engagement has no key yet), ``match`` or ``mismatch``.
    Reads only; :func:`check_pii_key` records the first key."""
    if not key:
        return "none"
    path = e.root / KEY_CHECK_FILE
    if not path.exists():
        return "new"
    ok = path.read_text(encoding="utf-8").strip() == make_token(key, _KEY_CHECK_VALUE)
    return "match" if ok else "mismatch"


@dataclass
class LoadOutcome:
    file: str
    record: LoadRecord | None = None
    error: str | None = None
    candidates: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.record is not None


def _ingest_one(
    e,
    path: Path,
    as_on_date,
    report,
    sheet,
    header_row,
    key,
    force,
    label: str | None = None,
    on_progress: Callable[[float, str], None] | None = None,
    from_month: date | None = None,
) -> LoadOutcome:
    from bcfee.intake import DetectionError

    label = label or path.name
    try:
        rec = ingest_file(
            e,
            path,
            as_on_date,
            report=report or None,
            sheet=sheet or None,
            header_row=header_row or None,
            pii_key=key,
            force=force,
            on_progress=on_progress,
            refresh=False,  # the caller refreshes the catalog once for the whole batch
            from_month=from_month,
        )
        return LoadOutcome(label, rec)
    except DetectionError as exc:
        cands = [str(c[0]) for c in (exc.args[1] if len(exc.args) > 1 else [])]
        return LoadOutcome(label, error=str(exc.args[0]), candidates=cands)
    except LoadRefused as exc:
        return LoadOutcome(label, error=str(exc))
    except Exception as exc:  # noqa: BLE001 - shown to the auditor per file
        return LoadOutcome(label, error=f"{type(exc).__name__}: {exc}")


def ingest_uploads(
    e: Engagement,
    files: list[tuple[str, bytes]],
    as_on_date: date,
    *,
    report: str | None = None,
    sheet: str | None = None,
    header_row: int | None = None,
    pii_key: bytes | None = None,
    force: bool = False,
    on_progress: Callable[[float, str], None] | None = None,
    from_month: date | None = None,
) -> list[LoadOutcome]:
    """Load uploaded files (name, bytes). They are written to a temporary folder under
    their own names (detection uses the name), loaded, and the temporary copy is removed;
    the engagement keeps its own copy in Landing."""
    out = []
    tmp = Path(tempfile.mkdtemp(prefix="bcfee-upload-"))
    try:
        for name, data in files:
            p = tmp / Path(name).name
            p.write_bytes(data)
            out.append(
                _ingest_one(
                    e,
                    p,
                    as_on_date,
                    report,
                    sheet,
                    header_row,
                    pii_key,
                    force,
                    None,
                    on_progress,
                    from_month,
                )  # fmt: skip
            )
            p.unlink(missing_ok=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        refresh_catalog(e)
    return out


#: Folders never searched for client files (system and tool folders).
_SKIP_DIRS = {"__pycache__", "node_modules", "$recycle.bin", "system volume information"}


def folder_files(folder: str | Path, recursive: bool = False) -> list[Path]:
    """Supported client files inside ``folder``; with ``recursive`` also in its subfolders
    (hidden folders, ``~$`` Excel lock files and system folders are skipped)."""
    f = Path(folder).expanduser()
    if not f.is_dir():
        return []

    def ok(p: Path) -> bool:
        return p.suffix.lower() in SUPPORTED_SUFFIXES and not p.name.startswith(("~$", "."))

    if not recursive:
        return sorted(p for p in f.iterdir() if p.is_file() and ok(p))
    out: list[Path] = []
    for root, dirs, files in os.walk(f):
        dirs[:] = sorted(
            d for d in dirs if not d.startswith((".", "~")) and d.lower() not in _SKIP_DIRS
        )
        out += [Path(root) / n for n in files if ok(Path(n))]

    def order(p: Path) -> list[tuple[int, str]]:
        # A folder's own files before its subfolders, each in name order.
        *dirs, name = p.relative_to(f).parts
        return [(1, d.lower()) for d in dirs] + [(0, name.lower())]

    return sorted(out, key=order)


def preview_files(folder: str | Path, recursive: bool = False) -> list[dict]:
    """Which report each file in ``folder`` looks like, from its file name and header row,
    for the auditor to confirm before loading: ``file`` (path under the folder),
    ``report`` (suggested slug or None), ``method`` (filename | headers | none), ``score``
    (share of the report's columns found) and ``candidates``."""
    from bcfee.intake import DetectionError
    from bcfee.intake.detect import detect_report
    from bcfee.intake.readers import peek_headers

    d = load_dictionary()
    known = set(d.alias_index)
    base = Path(folder).expanduser()
    out = []
    for p in folder_files(base, recursive):
        row: dict = {"file": p.relative_to(base).as_posix(), "size": p.stat().st_size}
        try:
            headers = peek_headers(p, known)
            row["columns"] = len(headers)
            det = detect_report(d, p.name, headers)
            row.update(report=det.report, method=det.method, score=det.score,
                       candidates=[c for c, _ in det.candidates[:4]])  # fmt: skip
        except DetectionError as exc:
            cands = exc.args[1] if len(exc.args) > 1 else []
            row.update(report=None, method="none", score=0.0,
                       candidates=[c for c, _ in cands[:4]])  # fmt: skip
        except Exception as exc:  # noqa: BLE001 - shown per file
            row.update(report=None, method="none", score=0.0, candidates=[], error=str(exc))
        out.append(row)
    return out


def ingest_paths(
    e: Engagement,
    paths: list[Path],
    as_on_date: date,
    *,
    report: str | None = None,
    sheet: str | None = None,
    header_row: int | None = None,
    pii_key: bytes | None = None,
    force: bool = False,
    base: Path | None = None,
    reports: dict[Path, str] | None = None,
    on_progress: Callable[[int, str, float, str], None] | None = None,
    from_month: date | None = None,
) -> list[LoadOutcome]:
    """Load files from disk. With ``base`` the outcomes name each file by its path under
    ``base`` (``Dec/EAD.csv``), so files of the same name in different subfolders differ.
    ``reports`` names the report of each file the auditor confirmed (else detected).
    ``on_progress(files done, file, share of all bytes done, stage)`` follows the batch."""

    def label(p: Path) -> str:
        if base is not None:
            try:
                return p.relative_to(base).as_posix()
            except ValueError:
                pass
        return p.name

    paths = [Path(p) for p in paths]
    sizes = [max(p.stat().st_size, 1) if p.exists() else 1 for p in paths]

    def follow(i: int) -> Callable[[float, str], None] | None:
        if on_progress is None:
            return None
        before, name = sum(sizes[:i]), label(paths[i])
        return lambda f, stage: on_progress(i, name, (before + f * sizes[i]) / sum(sizes), stage)

    try:
        return [
            _ingest_one(
                e,
                p,
                as_on_date,
                (reports or {}).get(p) or report,
                sheet,
                header_row,
                pii_key,
                force,
                label(p),
                follow(i),
                from_month,
            )
            for i, p in enumerate(paths)
        ]
    finally:
        refresh_catalog(e)


def _same_columns(r: LoadRecord, spec, confirmed, pii_key: bytes | None) -> bool:
    """Whether the confirmed mappings load exactly what this load already holds."""
    from bcfee.intake.mapping import loaded_columns

    if r.status != "silver" or (pii_key and any(spec.column(c).pii for c in r.blank_columns)):
        return False
    new = map_headers(load_dictionary(), spec, [m.source for m in r.mapping], confirmed)
    return loaded_columns(new) == loaded_columns(r.mapping)


def _confirm_only(e: Engagement, r: LoadRecord, spec, confirmed) -> LoadRecord:
    """Record the confirmed mappings of a load whose data does not change."""
    m = Manifest.read(e)
    rec = m.get(r.load_id).model_copy(deep=True)
    rec.mapping = map_headers(load_dictionary(), spec, [x.source for x in r.mapping], confirmed)
    waiting = [x.source for x in rec.mapping if x.method in ("fuzzy", "conflict")]
    rec.warnings = [w for w in rec.warnings if not w.startswith(WAITING)]
    if waiting:
        rec.warnings.append(f"{WAITING}: {', '.join(waiting)}")
    m.replace(rec)
    m.write(e)
    return rec


def _mark_checked(e: Engagement, slug: str) -> None:
    """A file counts as confirmed once the auditor confirmed every heading of it."""
    m = Manifest.read(e)
    now = datetime.now(UTC).replace(tzinfo=None)
    for rec in m.kept_loads(slug):
        own = read_own(e.mapping_path(slug), rec.as_on_date)
        done = bool(own) and all(
            x.source in own if x.method in ("confirmed", "ignored") else x.method == "other_report"
            for x in rec.mapping
        )
        rec.columns_checked_at = (rec.columns_checked_at or now) if done else None
    m.write(e)


def confirm_mappings(
    e: Engagement,
    report_slug: str,
    updates: dict[str, str | None],
    pii_key: bytes | None = None,
    on_progress: Callable[[int, str, float, str], None] | None = None,
    load_id: str | None = None,
    confirm: bool = False,
    force: bool = False,
) -> list[LoadRecord]:
    """Save ``header -> standard name`` (``None`` = ignore) and rebuild Silver where that
    changes the data (a full file takes minutes); other files are only marked.

    ``load_id``: the choices are for that file. Files of the report not confirmed yet, and
    later ones, start from them too; files already confirmed stay as they are. ``confirm``:
    every other heading of that file is confirmed as it is used now. ``force``: rebuild that
    file even if nothing changed. Without ``load_id`` the choices go to every file of the
    report. No updates: only rebuild, where the dictionary gained columns or a PII key now
    fills blank ones. ``on_progress`` as in :func:`ingest_paths`."""
    d = load_dictionary()
    spec = d.report(report_slug)
    for h, std in updates.items():
        if std is not None and not spec.has_column(std):
            raise ValueError(f"{std!r} is not a {spec.name} column (header {h!r})")
    path = e.mapping_path(report_slug)
    loads = Manifest.read(e).kept_loads(report_slug)
    confirmed = read_confirmed(path)
    own = {str(r.as_on_date): read_own(path, r.as_on_date) for r in loads}
    for r in loads:  # confirmed before each file kept its own choices
        if r.columns_checked_at and not own[str(r.as_on_date)]:
            own[str(r.as_on_date)] = {
                x.source: x.standard if x.method in LOADED_METHODS else None
                for x in r.mapping
                if x.method in LOADED_METHODS or x.method == "ignored"
            }
    target = next((r for r in loads if r.load_id == load_id), None)
    if load_id and target is None:
        raise ValueError("This file was replaced or removed. Open Column mapping again.")
    if target:
        heads = [x.source for x in target.mapping]
        before = own[str(target.as_on_date)]
        if confirm:
            now = map_headers(d, spec, heads, read_confirmed(path, target.as_on_date))
            used = {
                x.source: x.standard if x.method in LOADED_METHODS else None
                for x in now
                if x.method in LOADED_METHODS or x.method == "ignored"
            }
            before = used | before
        chosen = before | updates
        map_headers(d, spec, heads, chosen, strict=True)  # one heading for each column
        own[str(target.as_on_date)] = chosen
        taken = set(chosen.values()) - {None}
        confirmed = {
            h: s for h, s in confirmed.items() if h in chosen or h not in heads or s not in taken
        } | chosen
    else:
        confirmed |= updates
        for mine in own.values():  # a file confirmed otherwise has to be confirmed again
            for h in [h for h, s in updates.items() if mine.get(h, s) != s]:
                del mine[h]
        for r in loads:
            map_headers(d, spec, [x.source for x in r.mapping], confirmed, strict=True)
    write_confirmed(path, report_slug, confirmed, {k: v for k, v in own.items() if v})

    try:
        sizes = [max(r.rows_bronze, 1) for r in loads]

        def follow(i: int) -> Callable[[float, str], None] | None:
            if on_progress is None:
                return None
            before, name = sum(sizes[:i]), loads[i].source_name
            return lambda f, stage: on_progress(
                i, name, (before + f * sizes[i]) / sum(sizes), stage
            )

        out = []
        for i, r in enumerate(loads):
            use = read_confirmed(path, r.as_on_date)
            again = force and (target is None or r.load_id == load_id)
            if not again and _same_columns(r, spec, use, pii_key):
                out.append(_confirm_only(e, r, spec, use))
            else:
                out.append(
                    restandardise(
                        e, r.load_id, pii_key=pii_key, refresh=False, on_progress=follow(i)
                    )
                )
        _mark_checked(e, report_slug)
        return out
    finally:
        refresh_catalog(e)
        drop_old_versions(e)


def list_exports(e: Engagement) -> list[Path]:
    """Every export (Excel, PDF, and the folders of exception CSVs), newest first."""
    d = e.root / "exports"
    if not d.is_dir():
        return []
    files = [
        p
        for p in d.glob("run_id=*/*")
        # "~$..." is the lock file Excel keeps beside a workbook while it is open.
        if not p.name.startswith("~$")
        and (
            p.suffix.lower() in (".xlsx", ".pdf")
            # the lists of a workbook; without one they are what a stopped export left
            or (p.name.endswith("_csv") and p.with_name(p.name[:-4] + ".xlsx").exists())
        )
    ]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def run_demo(
    workspace: str | Path,
    name: str = "demo",
    loans: int = 2000,
    seed: int = 2027,
    progress=None,
):
    """Generate a synthetic BC book (no client data) beside the engagement, load it, set the
    demo threshold, run the Basic Analytics and Fraud Risk Analytics tests and return
    ``(engagement, run summary)``."""
    from bcfee import settings
    from bcfee.checks import run_checks
    from bcfee.checks.golden import ingest_synthetic
    from bcfee.synthetic import Config, generate

    def say(msg):
        if progress:
            progress(msg)

    e = create_engagement(workspace, name)
    book = e.root.parent / f"{e.root.name}-synthetic-book"
    say(f"Generating a synthetic book of {loans:,} loans")
    generate(Config(loans, seed, True), book)
    say("Loading the 11 synthetic reports, the fee ledger and control totals")
    ingest_synthetic(book, e, b"synthetic-demo-key")
    settings.write(e, {**settings.read(e), "client": "Synthetic BC (demo)", "threshold": 25000})
    say("Running the Basic Analytics and Fraud Risk Analytics tests")
    s = run_checks(e, sheets=("a4a", "a4b"))
    return e, s
