"""Local JSON API for the desktop app (``python -m bcfee desktop``).

A small HTTP server on ``127.0.0.1`` that serves the built React app (``desktop/dist``)
and a JSON API over :mod:`bcfee.workflow`, the check engine, the review log and the
exports, so the desktop screens show the engagement's real data. It uses only the
standard library (plus pandas, already needed by the portfolio queries).

Security: the server binds to localhost only, rejects requests whose ``Host`` is not
localhost (DNS rebinding), and every ``/api/`` call must carry the random token of this
server run in ``X-Bcfee-Token``. The token is never served: the launcher opens the
browser at ``/?t=<token>`` and the page keeps it in session storage, so another local user
who can reach the port gets only the static files. A second launch by the same user reads
the token from a file in that user's own app-data folder (:func:`token_file`). A custom
header cannot be sent cross-origin without a CORS preflight, which this server never grants.
The PII key travels in ``X-Bcfee-Key`` on the calls that load or rebuild data; it is never
stored.

Long tasks (synthetic demo, check runs) run as jobs in a background thread; the screens
poll ``GET /api/jobs/<id>`` for progress. One task changes an engagement at a time.
"""

from __future__ import annotations

import contextlib
import json
import math
import mimetypes
import os
import re
import secrets
import socket
import sys
import threading
import time
import urllib.request
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import duckdb

from bcfee import limits, review, workflow
from bcfee.categories import norm as categories_norm
from bcfee.checks.sql import prepare
from bcfee.dictionary import load_dictionary
from bcfee.intake.mapping import loaded_columns, map_headers, read_confirmed, read_own
from bcfee.intake.pipeline import WAITING
from bcfee.schemas import Disposition
from bcfee.storage import Engagement, Manifest, files, refresh_catalog
from bcfee.types import clean_sql, quote_ident

DEFAULT_PORT = 8512  # Loans Analytics uses 8502: both apps can run side by side
STATIC_DIR = Path(__file__).resolve().parents[2] / "desktop" / "dist"
MAX_EXCEPTION_ROWS = 2000
MAX_BODY_BYTES = 1024**3  # an upload is held in memory; bigger files load from a folder
TO_REVIEW = ("fuzzy", "conflict", "unmapped")


class ApiError(Exception):
    def __init__(self, status: int, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.extra = extra


# --------------------------------------------------------------------------- JSON


def jsonable(v: Any) -> Any:
    """Plain JSON values: dates as ISO text, money (Decimal) as text, NaN as null."""
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, int):
        return int(v)
    if isinstance(v, float):
        return None if math.isnan(v) or math.isinf(v) else v
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, datetime) and hasattr(v, "normalize"):
        # pandas Timestamp: DuckDB DATE columns come back as midnight timestamps.
        if v.tzinfo is None and v == v.normalize():
            return v.date().isoformat()
        return v.isoformat()
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, Path):
        return str(v)
    if isinstance(v, dict):
        return {str(k): jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [jsonable(x) for x in v]
    if hasattr(v, "isoformat"):  # pandas NaT and other date-likes
        try:
            import pandas as pd

            if pd.isna(v):
                return None
        except (ImportError, TypeError, ValueError):
            pass
        return v.isoformat()
    if hasattr(v, "item"):  # numpy scalar
        return jsonable(v.item())
    try:
        import pandas as pd

        if pd.isna(v):
            return None
    except (ImportError, TypeError, ValueError):
        pass
    return str(v)


def records(df) -> list[dict[str, Any]]:
    """A DataFrame as JSON-ready records."""
    return [jsonable(r) for r in df.to_dict(orient="records")]


def _parse_date(v: Any, what: str) -> date | None:
    if v in (None, ""):
        return None
    try:
        return date.fromisoformat(str(v))
    except ValueError as exc:
        raise ApiError(400, f"{what}: use YYYY-MM-DD") from exc


# --------------------------------------------------------------------------- jobs


@dataclass
class Job:
    id: str
    kind: str
    engagement: str
    state: str = "running"  # queued (loads only) | running | done | failed
    files: list[str] = field(default_factory=list)  # a load's files
    done: int = 0
    total: int = 0
    current: str = ""
    stage: str = ""
    share: float = 0.0  # 0 to 1: work done, for the progress bar
    started: float = field(default_factory=time.monotonic)
    ended: float | None = None
    messages: list[str] = field(default_factory=list)
    result: Any = None
    error: str | None = None

    def view(self) -> dict[str, Any]:
        return jsonable(
            {
                "id": self.id,
                "kind": self.kind,
                "engagement": self.engagement,
                "state": self.state,
                "done": self.done,
                "total": self.total,
                "files": self.files,
                "current": self.current,
                "stage": self.stage,
                # 100% only when it has really finished
                "percent": 100 if self.state == "done" else min(99, int(self.share * 100)),
                "seconds": int((self.ended or time.monotonic()) - self.started),
                "messages": self.messages[-20:],
                "result": self.result,
                "error": self.error,
            }
        )


LOAD_JOB = "Load files"
#: The part of a load's percentage for the files; the rest is for the fee tables.
LOAD_SHARE = 0.6
EXPORT_JOB = "Write outputs"


#: After a load that outlived its window, a call this recent means the app is open again
#: (an open page calls at least once a minute, even minimised).
REOPEN_SECONDS = 90


def _unconfirmed(e: Engagement) -> bool:
    """Whether a file the fee tables are made from has headings that wait for the auditor."""
    return any(
        w.startswith(WAITING)
        for rep in ("portfolio", "disbursements")
        for r in Manifest.read(e).current_loads(rep)
        for w in r.warnings
    )


def _personal(d, column: str) -> bool:
    c = d.standard_columns.get(column)
    return bool(c and c.pii)


def _samples(e: Engagement, rec, hide: set[str]) -> dict[str, list[str]]:
    """Up to three different values of each heading from the first rows of the file, so the
    auditor can see what they are confirming. Personal data is not shown."""
    heads = [m.source for m in rec.mapping if m.source not in hide]
    path = e.absolute(rec.bronze_path)
    if not heads or not path.exists():
        return {}
    with duckdb.connect() as con:
        cols = ", ".join(
            f"list_slice(list(DISTINCT left(trim({quote_ident(h)}), 40)) FILTER (WHERE "
            f"{clean_sql(quote_ident(h))} IS NOT NULL), 1, 3)"
            for h in heads
        )
        try:
            row = con.execute(
                f"SELECT {cols} FROM (SELECT * FROM read_parquet(?, hive_partitioning=false) "
                "LIMIT 2000)",
                [str(path)],
            ).fetchall()[0]
        except duckdb.Error:
            return {}
    return {h: list(v or []) for h, v in zip(heads, row, strict=True)}


@contextmanager
def keep_awake():
    """Ask Windows not to sleep by itself, and to run the engine at full speed, while this
    thread works (a load, a test run, an export); the screen may still turn off. Windows slows
    programs whose window is not in use, the engine's among them. No effect elsewhere."""
    if sys.platform != "win32":
        yield
        return
    import ctypes

    continuous, system_required = 0x80000000, 0x00000001
    _full_speed()
    ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(continuous | system_required))
    try:
        yield
    finally:
        ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(continuous))


def _full_speed() -> None:
    """Opt this process out of Windows' power throttling (EcoQoS). It uses no more
    power when idle, so it is never turned back."""
    import ctypes

    class State(ctypes.Structure):  # PROCESS_POWER_THROTTLING_STATE
        _fields_ = [(n, ctypes.c_ulong) for n in ("Version", "ControlMask", "StateMask")]

    state, power_throttling = State(1, 1, 0), 4
    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    with contextlib.suppress(OSError, AttributeError):  # Windows before 10
        kernel.SetProcessInformation(
            ctypes.c_void_p(kernel.GetCurrentProcess()),
            power_throttling, ctypes.byref(state), ctypes.sizeof(state),
        )  # fmt: skip


# --------------------------------------------------------------------------- service


class Service:
    """The API's actions, independent of HTTP (tests call these directly)."""

    def __init__(self, workspace: str | Path) -> None:
        self.workspace = Path(workspace).expanduser()
        self.lock = threading.Lock()  # one change at a time
        self.picker = threading.Lock()  # one file or folder dialog at a time
        self.jobs: dict[str, Job] = {}
        self.busy: Job | None = None
        self.loads_due: list[Job] = []  # loads waiting or running, in the order asked for
        self._turn = threading.Condition()
        self._run_cache: dict[tuple, Any] = {}
        self._labels: tuple[str, list] = ("", [])  # the last category listing, and its key
        self.last_seen = time.monotonic()  # last API call: an app window is still open
        self.last_used = self.last_seen  # last call other than the window's own polling

    def ping(self) -> dict[str, Any]:
        """The page calls this every half minute, so the engine knows a window is open."""
        idle = round(time.monotonic() - self.last_used)  # since a screen last asked for something
        return {"ok": True, "busy": self.busy is not None, "idle": idle}

    # -- helpers

    def eng(self, name: str, must_exist: bool = True) -> Engagement:
        name = unquote(name)
        if not workflow._NAME.match(name):
            raise ApiError(400, "not an engagement name")
        root = self.workspace / name
        if must_exist and root not in workflow.list_engagements(self.workspace):
            raise ApiError(404, f"no engagement {name!r} in {self.workspace}")
        return Engagement.create(root)

    def _acquire(self) -> None:
        if not self.lock.acquire(timeout=2):
            job = self.busy.kind if self.busy else "another task"
            if job == LOAD_JOB:
                raise ApiError(409, "Busy: files are still loading. Try again when they finish.")
            raise ApiError(409, f"Busy: {job} is still running. Try again when it finishes.")

    @contextmanager
    def _locked(self):
        """Hold the change lock for a short task (409 if a long task holds it)."""
        self._acquire()
        try:
            yield
        finally:
            self.lock.release()

    @staticmethod
    def _key(key: str | None) -> bytes | None:
        return workflow.key_bytes(key) if key and key.strip() else None

    def _need_key(self, e: Engagement, key: bytes | None) -> None:
        if key and not workflow.check_pii_key(e, key):
            raise ApiError(
                400, "The PII key does not match this engagement. Check the key and try again."
            )

    # -- workspace and engagements

    def state(self) -> dict[str, Any]:
        from bcfee.checks import load_catalog

        cat = load_catalog(sheets=("a4a", "a4b"))
        counts = {
            sheet: {
                "total": sum(1 for s in cat.values() if s.sheet.lower() == sheet),
                "implemented": sum(
                    1
                    for s in cat.values()
                    if s.sheet.lower() == sheet and s.impl_status == "implemented"
                ),
            }
            for sheet in ("a4a", "a4b")
        }
        engs = workflow.list_engagements(self.workspace)

        def touched(p: Path) -> float:
            m = p / "manifest.json"
            return (m if m.exists() else p).stat().st_mtime

        recent = max(engs, key=touched).name if engs else None
        return {
            "workspace": str(self.workspace),
            "engagements": [p.name for p in engs],
            # The engagement worked on last, to reopen it: the desktop window gets a new
            # address (port) at every start, so the page's own memory of it is lost.
            "recent": recent,
            "catalog": counts,
            "reports": [{"slug": r.slug, "name": r.name} for r in load_dictionary().reports],
            "dispositions": [d.value for d in Disposition],
            "busy": self.busy.view() if self.busy else None,
        }

    def set_workspace(self, path: str) -> dict[str, Any]:
        if not path or not path.strip():
            raise ApiError(400, "enter a folder")
        with self._locked():
            self.workspace = Path(path.strip()).expanduser()
            self._run_cache.clear()
        return self.state()

    def create(self, name: str, body: dict | None = None) -> dict[str, Any]:
        """A new engagement; ``firm``, ``frn`` and ``client`` (optional) go to its
        settings, so the workbook and PDF carry the audit firm from the start."""
        from bcfee import settings as cfg

        body = body or {}
        with self._locked():
            try:
                e = workflow.create_engagement(self.workspace, name or "")
            except ValueError as exc:
                raise ApiError(400, str(exc)) from exc
            team = {k: str(body.get(k) or "").strip() for k in ("firm", "frn")}
            client = str(body.get("client") or "").strip()
            if any(team.values()) or client:
                st = cfg.load_settings(e)
                st["team"].update({k: v for k, v in team.items() if v})
                if client:
                    st["client"] = client
                cfg.save_settings(e, st)
        return {"name": e.root.name}

    def overview(self, name: str, key: str | None = None) -> dict[str, Any]:
        """Everything the pipeline home needs: loads, runs, step status, folders."""
        from bcfee.categories import changed
        from bcfee.reporting import list_runs
        from bcfee.reporting.summary import has_working_papers

        e = self.eng(name)
        loads = Manifest.read(e).kept_loads()
        runs = list_runs(e) if e.manifest_path.exists() else []
        latest = runs[0]["run_id"] if runs else None
        needs_mapping = [r.report for r in loads if r.status == "needs_mapping"]
        to_review = sum(1 for r in loads for m in r.mapping if m.method in ("fuzzy", "conflict"))
        silver = [r for r in loads if r.status == "silver"]
        open_ = None
        reviewed = False
        if latest:
            run = self._run(e, latest)
            open_ = sum(1 for s in run.exceptions.column("status").to_pylist() if s == "Open")
            from bcfee import signoff
            from bcfee.reporting import check_table

            ran = [c["ref"] for c in check_table(run) if c["status"] != "Not started"]
            sm = signoff.summary(e, ran, latest)
            reviewed = bool(ran) and sm["reviewed"] == len(ran) and not sm["open_notes"]
        exports = workflow.list_exports(e)
        steps = {
            "start": True,
            "load": bool(loads),
            "mapping": bool(loads) and all(r.columns_checked_at for r in loads),
            "readiness": bool(silver),
            "find": bool(silver),
            "settings": (e.root / "settings.yaml").exists(),
            "run": latest is not None,
            "exceptions": latest is not None and open_ == 0,
            "analytics": any(r.report == "portfolio" for r in silver),
            "review": latest is not None and reviewed,
            "outputs": latest is not None and has_working_papers(e.root, latest),
        }
        return {
            "name": e.root.name,
            "root": str(e.root),
            "key_status": workflow.key_status(e, self._key(key)),
            "loads": len(loads),
            "reports_received": len({r.report for r in silver}),
            "needs_mapping": sorted(set(needs_mapping)),
            "headers_to_review": to_review,
            "runs": [
                jsonable(
                    {
                        **r,
                        "categories_changed": changed(e, r.get("categories")),
                        "files_changed": files.changed(e, r),
                    }
                )
                for r in runs
            ],
            "latest_run": latest,
            "open_exceptions": open_,
            "exports": len(exports),
            "steps": steps,
            "folders": [
                ["Engagement folder", str(e.root)],
                ["Client files as received", str(e.root / "landing")],
                ["Standardised tables", str(e.root / "silver")],
                ["Header mappings", str(e.mappings_dir)],
                ["Check results", str(e.root / "results")],
                ["Exports (Excel, CSV, PDF)", str(e.root / "exports")],
            ],
        }

    # -- loading

    def _load_opts(self, q: dict[str, Any]) -> dict[str, Any]:
        tape = _parse_date(q.get("tape"), "as-on date")
        if tape is None:
            raise ApiError(400, "Enter the as-on date of these files (the month or period end).")
        first = _parse_date(q.get("from_month"), "first month")
        if first and first.replace(day=1) > tape:
            raise ApiError(400, "The first month of the file is after its last month.")
        hdr = q.get("header_row") or None
        try:
            hdr = int(hdr) if hdr else None
        except ValueError as exc:
            raise ApiError(400, "header row must be a whole number") from exc
        return {
            "as_on_date": tape,
            "report": q.get("report") or None,
            "sheet": q.get("sheet") or None,
            "header_row": hdr,
            "force": str(q.get("force", "")).lower() in ("1", "true", "yes"),
            "from_month": first,
        }

    @staticmethod
    def _outcome(o: workflow.LoadOutcome) -> dict[str, Any]:
        r = o.record
        return jsonable(
            {
                "file": o.file,
                "ok": o.ok,
                "error": o.error,
                "candidates": o.candidates,
                "load_id": r.load_id if r else None,
                "report": r.report if r else None,
                "tape": r.as_on_date if r else None,
                "status": r.status if r else None,
                "rows": r.rows_silver if r else None,
                "rejected": r.rows_rejected if r else None,
                "warnings": r.warnings if r else [],
                "months": list(r.months.items()) if r else [],
            }
        )

    def upload(self, name: str, file_name: str, data: bytes, q: dict, key: str | None):
        e = self.eng(name)
        file_name = Path(file_name or "").name
        if Path(file_name).suffix.lower() not in workflow.SUPPORTED_SUFFIXES:
            raise ApiError(400, f"{file_name}: use CSV, TXT, TSV or XLSX (save .xls as .xlsx)")
        opts = self._load_opts(q)
        k = self._key(key)
        tape = opts.pop("as_on_date")
        if q.get("background"):

            def work(job: Job) -> list[dict[str, Any]]:
                self._need_key(e, k)
                job.total, job.current = 1, file_name

                def follow(share: float, stage: str) -> None:
                    job.share, job.stage = share * LOAD_SHARE, stage

                outs = workflow.ingest_uploads(
                    e, [(file_name, data)], tape, pii_key=k, on_progress=follow, **opts
                )
                job.done = 1
                return [self._outcome(o) for o in outs]

            return self._queue_load(e, [file_name], work)
        with self._locked():
            self._need_key(e, k)
            (out,) = workflow.ingest_uploads(e, [(file_name, data)], tape, pii_key=k, **opts)
            self._run_cache.clear()
        return self._outcome(out)

    def folder(self, path: str, recursive: bool = False) -> dict[str, Any]:
        """Files in a folder, named by their path under it (``Dec/Portfolio.csv``) so files of
        the same name in different subfolders stay apart."""
        files = workflow.folder_files(path, recursive) if path else []
        exists = bool(path) and Path(path).expanduser().is_dir()
        base = Path(path).expanduser()
        out: dict[str, Any] = {
            "files": [p.relative_to(base).as_posix() for p in files],
            "exists": exists,
        }
        if files:
            out["preview"] = jsonable(workflow.preview_files(base, recursive))
        return out

    def pick_folder(self, initial: str = "") -> dict[str, Any]:
        """Open the computer's own folder picker (the engine runs on the auditor's PC) and
        return the folder chosen, or ``None`` if cancelled."""
        try:
            import tkinter as tk
            from tkinter import filedialog
        except ImportError as exc:
            raise ApiError(501, "No folder picker on this computer: type the folder path.") from exc
        try:
            root = tk.Tk()
        except Exception as exc:  # noqa: BLE001 - no display (a server)
            raise ApiError(501, "No folder picker on this computer: type the folder path.") from exc
        try:
            root.withdraw()
            root.attributes("-topmost", True)  # above the app window
            start = Path(initial).expanduser() if initial else Path.home()
            chosen = filedialog.askdirectory(
                parent=root,
                initialdir=str(start if start.is_dir() else Path.home()),
                title="Choose a folder",
                mustexist=True,
            )
        finally:
            root.destroy()
        return {"path": str(Path(chosen)) if chosen else None}

    def pick_files(self, initial: str = "") -> dict[str, Any]:
        """Open the computer's own file picker and return the files chosen (with their
        sizes): the engine then reads them from disk, so a file of any size loads, which
        the app window cannot do when it has to read the file itself."""
        try:
            import tkinter as tk
            from tkinter import filedialog
        except ImportError as exc:
            raise ApiError(501, "No file picker on this computer.") from exc
        try:
            root = tk.Tk()
        except Exception as exc:  # noqa: BLE001 - no display (a server)
            raise ApiError(501, "No file picker on this computer.") from exc
        try:
            root.withdraw()
            root.attributes("-topmost", True)
            start = Path(initial).expanduser() if initial else Path.home()
            chosen = filedialog.askopenfilenames(
                parent=root,
                initialdir=str(start if start.is_dir() else Path.home()),
                title="Choose the report files",
                filetypes=[("Reports", "*.csv *.txt *.tsv *.xlsx *.xlsm"), ("All files", "*.*")],
            )
        finally:
            root.destroy()
        files = [Path(c) for c in chosen or ()]
        return {
            "files": [
                {"path": str(f), "name": f.name, "size": f.stat().st_size if f.exists() else 0}
                for f in files
            ]
        }

    def load_paths(self, name: str, body: dict, key: str | None) -> Any:
        """Load files the auditor chose on this computer, read by the engine from disk."""
        e = self.eng(name)
        paths = [Path(str(p)).expanduser() for p in body.get("paths") or []]
        bad = [p for p in paths if p.suffix.lower() not in workflow.SUPPORTED_SUFFIXES]
        if bad:
            raise ApiError(400, f"{bad[0].name}: use CSV, TXT, TSV or XLSX (save .xls as .xlsx)")
        missing = [p for p in paths if not p.is_file()]
        if missing:
            raise ApiError(400, f"{missing[0]}: file not found on this computer.")
        if not paths:
            raise ApiError(400, "No files chosen.")
        return self._load_files(e, paths, body, key)

    def _load_files(self, e: Engagement, paths: list[Path], body: dict, key, **kw) -> Any:
        """Load ``paths``: the outcomes, or with ``background`` in the body a task that the
        screen polls for its percentage (``GET /jobs/<id>``; its result is the outcomes)."""
        opts = self._load_opts(body)
        k = self._key(key)
        tape = opts.pop("as_on_date")
        if not body.get("background"):
            with self._locked():
                self._need_key(e, k)
                outs = workflow.ingest_paths(e, paths, tape, pii_key=k, **kw, **opts)
                self._run_cache.clear()
            return [self._outcome(o) for o in outs]

        def work(job: Job) -> list[dict[str, Any]]:
            self._need_key(e, k)
            job.total = len(paths)

            def follow(done: int, file: str, share: float, stage: str) -> None:
                job.done, job.current = done, file
                job.share, job.stage = share * LOAD_SHARE, stage

            outs = workflow.ingest_paths(
                e, paths, tape, pii_key=k, on_progress=follow, **kw, **opts
            )
            job.done = len(paths)
            return [self._outcome(o) for o in outs]

        return self._queue_load(e, [p.name for p in paths], work)

    def load_folder(self, name: str, body: dict, key: str | None) -> Any:
        e = self.eng(name)
        base = Path(body.get("folder") or "").expanduser()
        found = (
            workflow.folder_files(base, bool(body.get("recursive"))) if body.get("folder") else []
        )
        rel = {p: p.relative_to(base).as_posix() for p in found}
        picked = set(body.get("files") or rel.values())
        paths = [p for p in found if rel[p] in picked]
        chosen = body.get("reports") or {}
        reports = {p: chosen[rel[p]] for p in paths if chosen.get(rel[p])}
        if not paths:
            raise ApiError(400, "No CSV, TXT, TSV or XLSX files chosen in that folder.")
        return self._load_files(e, paths, body, key, base=base, reports=reports)

    def loads(self, name: str) -> list[dict[str, Any]]:
        e = self.eng(name)
        rows = [
            {
                "load_id": r.load_id,
                "report": r.report,
                "tape": r.as_on_date,
                "file": r.source_name,
                "status": r.status,
                "rows": r.rows_silver,
                "rejected": r.rows_rejected,
                "duplicate_keys": r.duplicate_keys,
                "missing_required": r.missing_required,
                "warnings": r.warnings,
                "loaded_at": r.loaded_at,
                "months": files.main_months(e, r),
            }
            for r in sorted(Manifest.read(e).kept_loads(), key=lambda x: (x.report, x.as_on_date))
        ]
        return jsonable(rows)

    def files(self, name: str) -> dict[str, Any]:
        """The files the tests can use, with what the auditor needs to choose between them
        (month, rows, main amount, time loaded, disk space), the pairs that would count the
        same rows twice, and the space of replaced files."""
        e = self.eng(name)
        d = load_dictionary()
        m = Manifest.read(e)
        order = {s.slug: i for i, s in enumerate(d.reports)}
        kept = sorted(m.kept_loads(), key=lambda r: (order[r.report], r.as_on_date))
        # While a load runs its new files are not recorded yet: they are not unused.
        spare = [] if self.working else files.unused(e)
        return jsonable(
            {
                "files": [
                    {
                        "load_id": r.load_id,
                        "report": r.report,
                        "name": d.report(r.report).name,
                        "file": r.source_name,
                        "as_on": r.as_on_date,
                        "months": list(files.main_months(e, r)),
                        "rows": r.rows_silver,
                        "amount": r.control_totals.get("closing_pos"),
                        "loaded_at": r.loaded_at,
                        "version": r.silver_version,
                        "size": files.size(e, r),
                        "ready": r.status == "silver",
                        "included": r.included,
                        "columns_checked": r.columns_checked_at is not None,
                    }
                    for r in kept
                ],
                "clashes": files.clashes(e, [r for r in kept if r.status == "silver"]),
                "replaced": [
                    {
                        "report": d.report(r.report).name,
                        "file": r.source_name,
                        "as_on": r.as_on_date,
                        "loaded_at": r.loaded_at,
                    }
                    for r in m.loads
                    if not r.current and r.removed_at is None
                ],
                "unused": sum(p.stat().st_size for p in spare if p.exists()),
            }
        )

    def free_space(self, name: str, body: dict) -> dict[str, Any]:
        """Delete the files of replaced loads (asked for by the auditor)."""
        from bcfee import signoff

        e = self.eng(name)
        if self.loads_due:
            raise ApiError(409, "Busy: files are still loading. Try again when they finish.")
        with self._locked():
            freed = files.free_space(e)
            signoff.log(e, "replaced_files_removed", bytes=freed)
        return {"freed": freed, **self.files(name)}

    # -- mapping

    def mapping(self, name: str) -> list[dict[str, Any]]:
        """Per loaded report: every client header of its latest file, how it maps, and the
        A25 columns to choose from. Reports needing attention come first."""
        e = self.eng(name)
        d = load_dictionary()
        by_report: dict[str, list] = {}
        for r in Manifest.read(e).kept_loads():
            by_report.setdefault(r.report, []).append(r)
        out = []
        for slug, recs in by_report.items():
            spec = d.report(slug)
            recs = sorted(recs, key=lambda x: x.loaded_at, reverse=True)
            # Mapped afresh: the engine may know more headings than when the file was loaded.
            path = e.mapping_path(slug)
            fresh = {
                r.load_id: map_headers(
                    d, spec, [m.source for m in r.mapping], read_confirmed(path, r.as_on_date)
                )
                for r in recs
            }
            views = [
                self._file_mapping(e, d, spec, r, fresh[r.load_id], before)
                for r, before in zip(recs, [*recs[1:], None], strict=True)
            ]
            out.append(
                {
                    **views[0],  # the latest file
                    "report": slug,
                    "name": spec.name,
                    "files": views,
                    "needs_mapping": any(x.status == "needs_mapping" for x in recs),
                    "key_columns": list(spec.key_columns),
                    "columns": [
                        {
                            "name": c.name,
                            "type": c.data_type.value,
                            "required": c.required.value,
                            "about": c.description,
                        }
                        for c in spec.columns
                    ],
                }
            )
        # The newest file still to confirm comes first, whatever its report.
        newest = {
            r["report"]: max((f["load_id"] for f in r["files"] if not f["checked_at"]), default="")
            for r in out
        }
        out.sort(key=lambda r: (r["needs_mapping"], newest[r["report"]]), reverse=True)
        return jsonable(out)

    def _file_mapping(self, e, d, spec, rec, now: list, before) -> dict[str, Any]:
        """One file's own headings and examples, and how its headings differ from the file of
        the report loaded ``before`` it."""
        mapped = set(loaded_columns(now))
        hide = {m.source for m in now if m.standard and _personal(d, m.standard)}
        samples = _samples(e, rec, hide)
        own = read_own(e.mapping_path(spec.slug), rec.as_on_date)

        def method(m) -> str:
            """``carried``: chosen for another file, so still to confirm for this one."""
            taken = m.method in ("confirmed", "ignored")
            return (
                "carried"
                if taken and m.source not in own and not rec.columns_checked_at
                else m.method
            )

        headers = [
            {
                "header": m.source,
                "method": method(m),
                "standard": m.standard,
                "score": round(m.score, 3) if m.score is not None else None,
                "review": m.method in TO_REVIEW,
                "samples": samples.get(m.source, []),
            }
            for m in now
        ]
        heads = [m.source for m in now]
        old = [m.source for m in before.mapping] if before else []
        return {
            "load_id": rec.load_id,
            "file": rec.source_name,
            "tape": rec.as_on_date,
            "checked_at": rec.columns_checked_at,
            "rebuild": loaded_columns(now) != loaded_columns(rec.mapping),
            "no_key": sorted(c for c in rec.blank_columns if _personal(d, c)),
            "headers": headers,
            "to_review": sum(h["review"] for h in headers),
            "missing_required": [c for c in spec.required_columns if c not in mapped],
            "not_in_file": [
                c.name for c in spec.columns if c.name not in mapped and not c.additional
            ],
            "previous": {
                "file": before.source_name,
                "tape": before.as_on_date,
                "new": [h for h in heads if h not in old],
                "gone": [h for h in old if h not in heads],
            }
            if before
            else None,
        }

    def save_mapping(self, name: str, body: dict, key: str | None) -> Any:
        """Save confirmed headings and rebuild the files whose data they change. With
        ``background`` in the body: a load task (percentage, queue), whose result is one
        outcome per file. ``load_id``, ``confirm`` and ``force`` as in
        :func:`bcfee.workflow.confirm_mappings`. No updates: ``rebuild``, ``confirm`` or
        ``force`` is needed."""
        e = self.eng(name)
        slug = body.get("report") or ""
        updates = body.get("updates") or {}
        if not isinstance(updates, dict) or not (
            updates or any(body.get(x) for x in ("rebuild", "confirm", "force"))
        ):
            raise ApiError(400, "No changes to save.")
        k = self._key(key)
        seen = body.get("load_id")
        how = {
            "load_id": seen,
            "confirm": bool(body.get("confirm")),
            "force": bool(body.get("force")),
        }
        if seen and seen not in {r.load_id for r in Manifest.read(e).kept_loads(slug)}:
            raise ApiError(400, "This file was replaced or removed. Open Column mapping again.")
        if body.get("background"):
            try:
                files = [r.source_name for r in Manifest.read(e).kept_loads(slug)]
            except KeyError as exc:
                raise ApiError(400, str(exc).strip("'\"")) from exc

            def work(job: Job) -> list[dict[str, Any]]:
                self._need_key(e, k)

                def follow(done: int, file: str, share: float, stage: str) -> None:
                    job.done, job.current = done, file
                    job.share, job.stage = share * LOAD_SHARE, stage

                try:
                    recs = workflow.confirm_mappings(
                        e, slug, updates, pii_key=k, on_progress=follow, **how
                    )
                except (KeyError, ValueError) as exc:
                    raise ApiError(400, str(exc).strip("'\"")) from exc
                job.done = len(recs)
                return [self._outcome(workflow.LoadOutcome(r.source_name, r)) for r in recs]

            return self._queue_load(e, files, work)
        with self._locked():
            self._need_key(e, k)
            try:
                recs = workflow.confirm_mappings(e, slug, updates, pii_key=k, **how)
            except (KeyError, ValueError) as exc:
                raise ApiError(400, str(exc).strip("'\"")) from exc
            self._run_cache.clear()
        return jsonable(
            [{"tape": r.as_on_date, "status": r.status, "rows": r.rows_silver} for r in recs]
        )

    def categories(self, name: str) -> list[dict[str, Any]]:
        """The categories in the loaded files and the standard category of each (the *Map
        categories* window). See :func:`bcfee.categories.listing`."""
        from bcfee import categories

        e = self.eng(name)
        # Counting the labels of a full book takes seconds, and several screens ask.
        made_from = [r.silver_path for r in Manifest.read(e).current_loads()]
        key = json.dumps([str(e.root), made_from, categories.saved(e)], sort_keys=True)
        if self._labels[0] != key:
            with duckdb.connect(config=limits.config()) as con:
                self._labels = (key, jsonable(categories.listing(e, con)))
        return self._labels[1]

    def save_categories(self, name: str, body: dict) -> list[dict[str, Any]]:
        """``{maps: {"portfolio.asset_class": {"SUB": "NPA", "DB1": ""}}}`` ("" = not mapped)."""
        from bcfee import settings as cfg
        from bcfee import signoff

        e = self.eng(name)
        with self._locked():
            st = cfg.load_settings(e)
            for key, values in (body.get("maps") or {}).items():
                new = {categories_norm(v): std for v, std in (values or {}).items()}
                st["categories"][key] = {**st["categories"].get(key, {}), **new}
            try:
                cfg.save_settings(e, st)
            except ValueError as exc:
                raise ApiError(400, str(exc)) from exc
            refresh_catalog(e)
            self._run_cache.clear()
        signoff.log(e, "categories_saved", categories=cfg.load_settings(e)["categories"])
        threading.Thread(target=self._prepare, args=(e,), name="bcfee-prepare", daemon=True).start()
        return self.categories(name)

    # -- readiness and portfolio

    def readiness(self, name: str) -> list[dict[str, Any]]:
        from bcfee.reporting import portfolio as pf

        return records(pf.readiness(self.eng(name)))

    def fee_tranches(self, name: str, q: dict[str, str] | None = None) -> dict[str, Any]:
        """The BC fee computation by tranche (branch x disbursement month) for one month
        (default: the latest): the month's totals, and the first ``limit`` tranches whose
        product, branch or month contains ``q`` (a full book has lakhs of tranches).
        ``version=once`` counts each loan once; the default counts every row and describes
        the exact repeated rows. ``fees`` has the month's fee both ways."""
        from bcfee.reporting import portfolio as pf

        e = self.eng(name)
        prepare(e)
        with self._locked():
            con = pf.connect(e, refresh=False)
        try:
            try:
                months = [
                    m
                    for (m,) in con.execute(
                        "SELECT DISTINCT month FROM v_tranche ORDER BY 1"
                    ).fetchall()
                ]
            except Exception:  # noqa: BLE001 - no portfolio loaded
                return {"months": [], "month": None, "rows": [], "totals": {}}
            month = (q or {}).get("month") or (str(months[-1]) if months else None)
            once = (q or {}).get("version") == "once"
            df = pf.fee_by_tranche(con, month, once=once) if month else None
            if df is None:
                return {"months": [], "month": None, "rows": [], "totals": {}}
            keys = ("loans", "disbursed", "opening_std", "closing_std", "avg_std", "gnpa_pos",
                    "wo_pos", "pos_90", "base_fee", "perf_fee", "total_fee")  # fmt: skip
            totals = {k: float(df[k].sum()) for k in keys}
            other = con.execute(
                "SELECT CAST(sum(total_fee) AS DOUBLE), "
                "CAST(sum(base_fee_once + perf_fee_once) AS DOUBLE), sum(dup_loans), "
                "sum(dup_rows), CAST(sum(dup_pos) AS DOUBLE) FROM v_fee_tranche WHERE month = ?",
                [month],
            ).fetchall()[0]
            count, text = len(df), ((q or {}).get("q") or "").strip()
            if text:
                hit = [
                    df[k].astype(str).str.contains(text, case=False, regex=False)
                    for k in ("product_type", "branch_code", "disb_month")
                ]
                df = df[hit[0] | hit[1] | hit[2]]
            rows = records(df.head(int((q or {}).get("limit") or 500)))
            return {"months": jsonable(months), "month": month, "rows": rows, "totals": totals,
                    "count": count, "matching": len(df),
                    "columns": [{"key": k, "label": v} for k, v in
                                pf.TRANCHE_COLUMNS + (() if once else pf.DUPLICATE_COLUMNS)],
                    "version": "once" if once else "every",
                    "fees": {"every": other[0], "once": other[1]},
                    "duplicates": {"loans": int(other[2] or 0), "rows": int(other[3] or 0),
                                   "pos": other[4]}}  # fmt: skip
        finally:
            con.close()

    def moves(self, name: str) -> dict[str, Any]:
        """The Month on month tab: ``{months, tables: [{key, title, note, cols, rows}]}``, the
        tables of the workbook's Month on month sheet."""
        from bcfee.reporting import month_on_month as mom
        from bcfee.reporting import portfolio as pf

        e = self.eng(name)
        prepare(e)
        with self._locked():
            con = pf.connect(e, refresh=False)
        try:
            try:
                months = mom.months(con)
            except duckdb.Error:  # no portfolio file loaded
                return {"months": [], "tables": []}
            return jsonable({"months": months, "tables": [vars(t) for t in mom.tables(con)]})
        finally:
            con.close()

    def portfolio(self, name: str) -> dict[str, Any]:
        """The MIS and Charts page: fee recomputed vs booked by stream and month, the
        Standard AUM behind F1 / F3 / F7, DPD mix, 90+ % (performance slabs), receipts over
        90 DPD (F2), the complaint rate (F9 clawback) and the run's results by type."""
        from bcfee.reporting import portfolio as pf

        e = self.eng(name)
        prepare(e)
        with self._locked():
            con = pf.connect(e, refresh=True)
        try:
            try:
                months = pf.months(con)
            except Exception:  # noqa: BLE001 - no portfolio file loaded
                months = []
            if not months:
                return {"months": [], "aum": [], "fees": [], "fee_months": []}
            out: dict[str, Any] = {"months": jsonable(months), "latest_month": jsonable(months[-1])}

            def safe(fn, *a):
                try:
                    return records(fn(con, *a))
                except Exception:  # noqa: BLE001 - that report is not loaded
                    return []

            out["fees"] = safe(pf.fee_summary)
            out["fee_months"] = safe(pf.fee_comparison)
            out["aum"] = safe(pf.aum_trend)
            dpd = pf.dpd_mix(con)
            out["dpd"] = (
                records(dpd[dpd.month == dpd.month.max()].drop(columns="order")) if len(dpd) else []
            )
            out["dpd_all"] = records(dpd.drop(columns="order")) if len(dpd) else []
            out["npa"] = safe(pf.npa_trend)
            out["coll90"] = safe(pf.collections_90)
            out["complaints"] = safe(pf.complaint_rate)
            last = [r for r in out["aum"] if r["month"] == out["latest_month"]]
            total_pos = sum(float(r["closing_pos"] or 0) for r in last)
            out["products"] = sorted(
                (
                    {
                        "product": r["product"],
                        "pos": r["closing_pos"],
                        "std_aum": r["avg_std_aum"],
                        "loans": r["loans"],
                        "share_pct": float(r["closing_pos"] or 0) / (total_pos or 1) * 100,
                    }
                    for r in last
                ),
                key=lambda r: -float(r["pos"] or 0),
            )
            rec = sum(float(r["recomputed"] or 0) for r in out["fees"])
            bok = sum(float(r["booked"] or 0) for r in out["fees"])
            ledger = any(r["booked"] is not None for r in out["fees"])
            npa_last = [r for r in out["npa"] if r["month"] == out["latest_month"]]
            out["kpis"] = {
                "recomputed": rec,
                "recomputed_once": sum(float(r["recomputed_once"] or 0) for r in out["fees"]),
                "dup_rows": sum(int(r["dup_rows"] or 0) for r in out["fees"]),
                "booked": bok if ledger else None,
                "difference": bok - rec if ledger else None,
                "difference_pct": (bok - rec) / bok * 100 if bok else None,
                "pos": total_pos,
                "std_aum": sum(float(r["avg_std_aum"] or 0) for r in last),
                "loans": sum(int(r["loans"] or 0) for r in last),
                "npa_pct": max((float(r["npa_pct"] or 0) for r in npa_last), default=None),
            }
            from bcfee.reporting import by_type
            from bcfee.reporting.results import list_runs

            runs = list_runs(e)
            out["by_type"] = jsonable(by_type(self._run(e, runs[0]["run_id"]))) if runs else []
            return out
        finally:
            con.close()

    def lan(self, name: str, lan: str) -> dict[str, Any]:
        from bcfee.reporting import portfolio as pf

        e = self.eng(name)
        prepare(e)
        with self._locked():
            con = pf.connect(e, refresh=True)
        try:

            def safe(fn):
                try:
                    return fn(con, lan)
                except Exception:  # noqa: BLE001 - that report is not loaded
                    return None

            prof = safe(pf.loan_profile) or {}
            hist = safe(pf.loan_history)
            rec = safe(pf.loan_receipts)
            return {
                "profile": jsonable(prof) or None,
                "history": records(hist) if hist is not None else [],
                "receipts": records(rec) if rec is not None else [],
            }
        finally:
            con.close()

    # -- checks

    def _run(self, e: Engagement, run_id: str):
        from bcfee.reporting import load_run

        d = review.dispositions_dir(e)
        stamp = max((p.stat().st_mtime for p in d.glob("*.parquet")), default=0.0)
        ck = (str(e.root), run_id, stamp)
        if ck not in self._run_cache:
            self._run_cache.clear()
            try:
                self._run_cache[ck] = load_run(e, run_id)
            except FileNotFoundError as exc:
                raise ApiError(404, f"no run {run_id}") from exc
        return self._run_cache[ck]

    def start_run(self, name: str, body: dict) -> dict[str, Any]:
        from bcfee import settings as cfg
        from bcfee.checks import load_catalog, run_checks

        e = self.eng(name)
        sheets = tuple(s for s in (body.get("sheets") or ["a4a", "a4b"]) if s in ("a4a", "a4b"))
        sheets = sheets or ("a4a", "a4b")
        st = cfg.load_settings(e)
        ps = _parse_date(body.get("period_start") or st["review"]["period_start"], "period start")
        pe = _parse_date(body.get("period_end") or st["review"]["period_end"], "period end")
        loads = Manifest.read(e).kept_loads()
        if not any(r.status == "silver" for r in loads):
            if any(r.status == "needs_mapping" for r in loads):
                raise ApiError(
                    400,
                    "The file is loaded but not ready for the tests: check the headings on "
                    "Column mapping and press the rebuild button at the top.",
                )
            raise ApiError(400, "Load data first: no report is loaded yet.")
        params = cfg.check_params(e, load_catalog(sheets=sheets))
        ready = {r.load_id: r for r in loads if r.status == "silver"}
        chosen = body.get("load_ids")
        if chosen is None:
            chosen = [i for i, r in ready.items() if r.included]
        if not chosen:
            raise ApiError(400, "Choose at least one file for this run.")
        if set(chosen) - set(ready):
            raise ApiError(409, "A chosen file was replaced since. Check the files again.")
        for c in files.clashes(e, [ready[i] for i in ready if i in chosen]):
            names = " and ".join(ready[i].source_name for i in c["load_ids"])
            what = (
                f"both cover {files.month_name(c['month'])}" if c["month"] else "are the same file"
            )
            raise ApiError(
                409, f"{names} {what}: their rows would count twice. Leave one out of this run."
            )
        waiting = [r.load_id for r in loads if r.status != "silver" and r.included]

        def work(job: Job):
            files.drop_old_versions(e)
            if files.use_only(e, [*chosen, *waiting]):
                refresh_catalog(e)

            def tick(done: int, total: int, ref: str) -> None:
                job.done, job.total, job.current = done, total, ref

            s = run_checks(
                e, sheets=sheets, period_start=ps, period_end=pe, params=params, progress=tick
            )
            job.done = job.total
            from bcfee import signoff

            signoff.log(
                e, "run_completed", run_id=s.run_id, sheets=list(sheets),
                period_start=ps, period_end=pe, by_status=s.by_status(),
            )  # fmt: skip
            return {"run_id": s.run_id, "by_status": s.by_status()}

        return self._start_job("Run tests", e.root.name, work)

    # -- review: sign-offs, review notes, audit trail, fee schedule

    def review_state(self, name: str, q: dict[str, str]) -> dict[str, Any]:
        from bcfee import settings as cfg
        from bcfee import signoff
        from bcfee.reporting import check_table, list_runs

        e = self.eng(name)
        st = cfg.load_settings(e)
        run_id = q.get("run") or None
        rows: list[dict] = []
        runs = list_runs(e) if e.manifest_path.exists() else []
        if run_id or runs:
            run = self._run(e, run_id or runs[0]["run_id"])
            run_id = run.run_id
            keep = ("ref", "sheet", "group", "title", "status", "review_status", "high", "medium",
                    "low", "open")  # fmt: skip
            rows = [{k: c.get(k) for k in keep} for c in check_table(run)]
        so = signoff.state(e, run_id)
        for r in rows:
            s = so.get(r["ref"]) or {}
            r["preparer"] = s.get("preparer")
            r["reviewer"] = s.get("reviewer")
            r["open_notes"] = s.get("open_notes", 0)
        evs = signoff.events(e)
        refs = [r["ref"] for r in rows if r["status"] != "Not started"]
        return jsonable(
            {
                "run_id": run_id,
                "checks": rows,
                "notes": signoff.notes(e, evs),
                "summary": signoff.summary(e, refs, run_id),
                "team": st.get("team") or {},
                "threshold": st["threshold"],
                "trail": list(reversed(evs))[: int(q.get("limit") or 500)],
                "trail_total": len(evs),
            }
        )

    def review_sign(self, name: str, body: dict) -> dict[str, Any]:
        from bcfee import signoff

        e = self.eng(name)
        refs, role, who = body.get("refs") or [], body.get("role") or "", body.get("name") or ""
        try:
            with self._locked():
                if body.get("withdraw"):
                    return signoff.unsign(e, refs, role, who, body.get("comment"))
                return signoff.sign(e, refs, role, who, body.get("run_id"), body.get("comment"))
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc

    def review_note(self, name: str, body: dict) -> dict[str, Any]:
        from bcfee import signoff

        e = self.eng(name)
        action = body.get("action") or "raise"
        who = body.get("name") or ""
        try:
            with self._locked():
                if action == "raise":
                    return signoff.raise_note(
                        e, body.get("ref"), body.get("text") or "", who, body.get("run_id")
                    )
                if action == "respond":
                    return signoff.respond_note(
                        e, body.get("id") or "", body.get("response") or "", who
                    )
                if action == "clear":
                    return signoff.clear_note(e, body.get("id") or "", who, body.get("response"))
        except KeyError as exc:
            raise ApiError(404, "no such review note") from exc
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        raise ApiError(400, "action must be raise, respond or clear")

    def schedules(self, name: str, q: dict[str, str] | None = None) -> dict[str, Any]:
        """The BC fee schedule of a run: per fee stream F1 to F9, the tests intended for it
        and their results with the fee recomputed vs booked over the period; per Type of
        Analytics, the tests and exceptions."""
        from bcfee import settings as cfg
        from bcfee.reporting import by_fee, by_type, list_runs
        from bcfee.reporting.portfolio import connect

        e = self.eng(name)
        runs = list_runs(e) if e.manifest_path.exists() else []
        run_id = (q or {}).get("run") or (runs[0]["run_id"] if runs else None)
        if not run_id:
            raise ApiError(400, "Run the tests first.")
        run = self._run(e, run_id)
        st = cfg.load_settings(e)
        start = st["review"].get("period_start") or st["fy_start"]
        end = st["review"].get("period_end") or st["fy_end"]
        try:
            con = connect(e, refresh=False)
        except Exception:  # noqa: BLE001 - nothing loaded
            con = None
        try:
            try:
                fees = by_fee(run, con, start, end)
            except Exception:  # noqa: BLE001 - fee reports not loaded
                fees = by_fee(run)
            return jsonable(
                {
                    "run_id": run_id,
                    "period_start": start,
                    "period_end": end,
                    "threshold": st["threshold"],
                    "by_fee": fees,
                    "by_type": by_type(run),
                }
            )
        finally:
            if con is not None:
                con.close()

    # -- analytics settings (engagement values, test parameters, team)

    def settings(self, name: str) -> dict[str, Any]:
        from bcfee import settings as cfg
        from bcfee.checks import load_catalog

        e = self.eng(name)
        st = cfg.load_settings(e)
        params = cfg.parameter_catalog(load_catalog(sheets=("a4a", "a4b")))
        for p in params:
            p["value"] = st["params"].get(p["key"])
        sections: list[str] = []
        for p in params:
            if p["section"] not in sections:
                sections.append(p["section"])
        # From the load records: the catalog may be busy for minutes with a run.
        loads = [r for r in Manifest.read(e).current_loads("portfolio") if r.silver_path]
        months = sorted({m for r in loads for m in files.months(e, r)})
        return jsonable(
            {
                "settings": st,
                "defaults": cfg.DEFAULTS,
                "sections": [{"id": t, "title": t} for t in sections],
                "parameters": params,
                "months": months,
            }
        )

    def save_settings(self, name: str, body: dict) -> dict[str, Any]:
        from bcfee import settings as cfg

        e = self.eng(name)
        try:
            # Categories are saved in their own window only: this screen shows no categories, so
            # what it sends (its copy may be old, or the defaults) must not replace them.
            with self._locked():
                kept = {"categories": cfg.load_settings(e)["categories"]}
                cfg.save_settings(e, {**(body.get("settings") or {}), **kept})
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        from bcfee import signoff

        signoff.log(e, "settings_saved")
        return self.settings(name)

    def export_config(self, name: str) -> dict[str, Any]:
        """Write the engagement's configuration (settings and mappings, no data) to
        ``exports/config/`` and return it, with its path for open / reveal."""
        from bcfee import config_io

        e = self.eng(name)
        out = config_io.write_config_file(e)
        return jsonable(
            {
                "file": out.name,
                "path": out.relative_to(e.root / "exports").as_posix(),
                "config": json.loads(out.read_text(encoding="utf-8")),
            }
        )

    def import_config(self, name: str, body: dict, key: str | None) -> dict[str, Any]:
        """Apply a configuration file's settings and column mappings to this engagement."""
        from bcfee import config_io

        e = self.eng(name)
        k = self._key(key)
        with self._locked():
            self._need_key(e, k)
            try:
                out = config_io.import_config(
                    e,
                    body.get("config") or {},
                    settings=bool(body.get("settings", True)),
                    mappings=bool(body.get("mappings", True)),
                    review_dates=bool(body.get("review_dates", False)),
                    pii_key=k,
                )
            except (KeyError, ValueError) as exc:
                raise ApiError(400, str(exc).strip("'\"")) from exc
            self._run_cache.clear()
            from bcfee import signoff

            signoff.log(e, "config_imported", **{k: v for k, v in out.items() if k != "config"})
        return {**out, **self.settings(name)}

    # -- tools: find records, SQL, system

    def sources(self, name: str) -> dict[str, Any]:
        from bcfee import tools

        return tools.sources(self.eng(name))

    def find(self, name: str, body: dict) -> dict[str, Any]:
        from bcfee import tools

        try:
            return tools.find_records(
                self.eng(name),
                body.get("table") or "*",
                body.get("column") or "",
                body.get("op") or "equals",
                str(body.get("value") or ""),
            )
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc

    def sql_schema(self, name: str) -> dict[str, Any]:
        from bcfee import tools

        return tools.sql_schema(self.eng(name))

    def sql(self, name: str, body: dict) -> dict[str, Any]:
        from bcfee import tools

        e = self.eng(name)
        try:
            if body.get("export"):
                p = tools.export_sql(e, body.get("query") or "")
                return {"file": p.name, "folder": str(p.parent), "path": str(p)}
            return tools.run_sql(e, body.get("query") or "")
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc

    def system(self) -> dict[str, Any]:
        from bcfee import tools

        out = tools.system_status(self.workspace)
        out["busy"] = self.busy.view() if self.busy else None
        return out

    def system_limits(self, body: dict) -> dict[str, Any]:
        from bcfee import tools

        try:
            tools.set_engine_limits(body)
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        return self.system()

    def system_clear(self, body: dict) -> dict[str, Any]:
        from bcfee import tools

        if self.busy:
            raise ApiError(409, "Wait for the running task to finish first.")
        return {"freed": tools.clear_spill(self.workspace), **self.system()}

    def start_demo(self, body: dict) -> dict[str, Any]:
        name = (body.get("name") or "demo").strip()
        if not workflow._NAME.match(name):
            raise ApiError(400, "use letters, digits, spaces, '_', '.' or '-' (up to 80)")
        try:
            loans = max(1000, min(int(body.get("loans") or 1000), 20000))
        except ValueError as exc:
            raise ApiError(400, "loans must be a number") from exc

        def work(job: Job):
            from bcfee.reporting import write_working_papers

            def say(msg: str) -> None:
                job.messages.append(msg)
                job.current = msg

            e, s = workflow.run_demo(self.workspace, name, loans, progress=say)
            from bcfee import signoff

            signoff.log(e, "demo_created", run_id=s.run_id, loans=loans)
            say("Writing the analytics workbook")
            write_working_papers(e, s.run_id)
            try:
                from bcfee.reporting import write_summary_pdf

                say("Writing the PDF summary")
                write_summary_pdf(e, s.run_id)
            except RuntimeError as exc:  # ReportLab not installed
                say(f"PDF skipped: {exc}")
            return {"name": e.root.name, "run_id": s.run_id, "by_status": s.by_status()}

        return self._start_job("Synthetic demo", name, work)

    def _queue_load(self, e: Engagement, files: list[str], work) -> dict[str, Any]:
        """Load files in the background. Loads run one after another in the order asked
        for (each also waits for a test run or export in progress), so more files can be
        added while one is loading. They go on whatever the window does."""
        job = Job(uuid.uuid4().hex[:12], LOAD_JOB, e.root.name, state="queued", files=files)
        job.total = len(files)
        self.jobs[job.id] = job
        with self._turn:
            self.loads_due.append(job)

        def runner() -> None:
            with self._turn:
                self._turn.wait_for(lambda: self.loads_due[0] is job)
            with self.lock:
                self.busy, job.state, job.started = job, "running", time.monotonic()
                try:
                    with keep_awake():
                        job.result = work(job)
                        # The last one waiting makes the fee tables, unless columns are
                        # still to be confirmed: confirming them changes the tables again.
                        if self.loads_due[-1] is job and not _unconfirmed(e):

                            def follow(share: float, stage: str) -> None:
                                job.share, job.stage = LOAD_SHARE + (1 - LOAD_SHARE) * share, stage

                            follow(0.0, "Preparing the fee tables")
                            self._prepare(e, follow)
                    job.state = "done"
                except Exception as exc:  # noqa: BLE001 - shown to the auditor
                    known = isinstance(exc, ApiError)
                    job.error = str(exc) if known else f"{type(exc).__name__}: {exc}"
                    job.state = "failed"
                finally:
                    job.ended = time.monotonic()
                    self._run_cache.clear()
                    self.busy = None
            with self._turn:
                self.loads_due.remove(job)
                self._turn.notify_all()

        threading.Thread(target=runner, name="bcfee-load", daemon=True).start()
        return job.view()

    @staticmethod
    def _prepare(e: Engagement, on_progress=None) -> None:
        """Make a large book's fee tables ready before a screen asks for them. A failure is
        left for that screen, which tries again and shows it."""
        try:
            with keep_awake():
                prepare(e, on_progress)
        except Exception:  # noqa: BLE001
            pass

    def load_tasks(self, name: str) -> list[dict[str, Any]]:
        """This engagement's loads since the app started, oldest first: waiting, running
        (with their percentage) and finished (with their outcomes)."""
        return [j.view() for j in self.jobs.values() if j.kind == LOAD_JOB and j.engagement == name]

    @property
    def working(self) -> bool:
        """Whether anything is running or waiting: the engine must not stop."""
        return self.busy is not None or bool(self.loads_due) or self.lock.locked()

    def _start_job(self, kind: str, engagement: str, work) -> dict[str, Any]:
        if self.loads_due:
            raise ApiError(409, "Busy: files are still loading. Try again when they finish.")
        self._acquire()  # a plain Lock: the job thread releases it when done
        lock = self.lock
        job = Job(uuid.uuid4().hex[:12], kind, engagement)
        self.jobs[job.id] = job
        self.busy = job

        def runner() -> None:
            try:
                with keep_awake():
                    job.result = work(job)
                job.state = "done"
            except Exception as exc:  # noqa: BLE001 - shown to the auditor
                plain = isinstance(exc, ApiError)
                job.error = exc.message if plain else f"{type(exc).__name__}: {exc}"
                job.state = "failed"
            finally:
                job.ended = time.monotonic()
                self._run_cache.clear()
                self.busy = None
                lock.release()

        try:
            threading.Thread(target=runner, name=f"bcfee-{kind}", daemon=True).start()
        except BaseException:
            self.busy = None
            lock.release()
            raise
        return job.view()

    def job(self, job_id: str) -> dict[str, Any]:
        job = self.jobs.get(job_id)
        if job is None:
            raise ApiError(404, "no such task")
        return job.view()

    def runs(self, name: str) -> list[dict[str, Any]]:
        from bcfee.reporting import list_runs

        return jsonable(list_runs(self.eng(name)))

    def checks(self, name: str, run_id: str) -> dict[str, Any]:
        from bcfee.reporting import check_table

        e = self.eng(name)
        run = self._run(e, run_id)
        from bcfee.categories import changed

        return {
            "manifest": jsonable(run.manifest),
            "checks": jsonable(check_table(run)),
            "categories_changed": changed(e, run.manifest.get("categories")),
            "files_changed": files.changed(e, run.manifest),
        }

    def exceptions(self, name: str, run_id: str, q: dict[str, str]) -> dict[str, Any]:
        e = self.eng(name)
        run = self._run(e, run_id)
        rows = run.exceptions.to_pylist()
        lan_of: dict[str, str | None] = {}
        for r in rows:
            lan = r["entity_id"] if r.get("entity_type") == "lan" else None
            if lan is None and r.get("details"):
                try:
                    lan = json.loads(r["details"]).get("lan")
                except (ValueError, AttributeError):
                    lan = None
            r["lan"] = lan
            lan_of[r["entity_id"]] = lan
        counts = {
            "total": len(rows),
            "open": sum(1 for r in rows if r["status"] == Disposition.OPEN.value),
        }
        check = q.get("check") or ""
        sev = q.get("severity") or ""
        status = q.get("status") or ""
        text = (q.get("q") or "").strip().upper()
        if check:
            rows = [r for r in rows if r["check_ref"] == check]
        if sev:
            rows = [r for r in rows if r["severity"] == sev]
        if status == "open":
            rows = [r for r in rows if r["status"] == Disposition.OPEN.value]
        elif status == "closed":
            rows = [r for r in rows if r["status"] != Disposition.OPEN.value]
        elif status:
            rows = [r for r in rows if r["status"] == status]
        if text:
            rows = [
                r
                for r in rows
                if text in str(r["entity_id"]).upper() or text in str(r.get("lan") or "").upper()
            ]
        sev_order = {"High": 0, "Medium": 1, "Low": 2}
        rows.sort(
            key=lambda r: (
                r["status"] != Disposition.OPEN.value,
                sev_order.get(r["severity"], 3),
                -float(r["amount_at_risk"] or 0),
            )
        )
        titles = {ref: s.title for ref, s in run.specs.items()}
        shown = rows[: int(q.get("limit") or MAX_EXCEPTION_ROWS)]
        for r in shown:
            r["title"] = titles.get(r["check_ref"], "")
        return {
            "counts": counts,
            "matching": len(rows),
            "rows": jsonable(shown),
            "check_refs": sorted({r["check_ref"] for r in run.exceptions.to_pylist()}),
        }

    def dispose(self, name: str, body: dict) -> dict[str, Any]:
        e = self.eng(name)
        items = [(str(a), str(b)) for a, b in (body.get("items") or [])]
        if not items:
            raise ApiError(400, "Select at least one exception first.")
        try:
            status = Disposition(body.get("status") or "")
        except ValueError as exc:
            raise ApiError(400, "choose a disposition") from exc
        reviewer = (body.get("reviewer") or "").strip()
        if not reviewer:
            raise ApiError(400, "Reviewer initials are required.")
        with self._locked():
            review.record(
                e, items, status, reviewer, body.get("comment") or None, body.get("run_id")
            )
            from bcfee import signoff

            signoff.log(
                e, "dispositions", status=status.value, name=reviewer, count=len(items),
                refs=sorted({a for a, _ in items}), run_id=body.get("run_id"),
            )  # fmt: skip
        return {"saved": len(items)}

    # -- exports

    def exports(self, name: str) -> list[dict[str, Any]]:
        e = self.eng(name)

        def kind(f: Path) -> str:
            if f.is_dir():
                return "Exception lists (CSV folder)"
            return "PDF summary" if f.suffix.lower() == ".pdf" else "Analytics workbook (Excel)"

        def size(f: Path) -> int:
            if f.is_dir():
                return round(sum(c.stat().st_size for c in f.rglob("*.csv")) / 1024)
            return round(f.stat().st_size / 1024)

        full = {p.name[7:15]: p.name[7:] for p in (e.root / "results").glob("run_id=*")}

        def run_of(f: Path) -> str:
            tag = f.parent.name.split("=", 1)[-1]
            return full.get(tag, tag)

        return [
            {
                "file": f.name,
                "run_id": run_of(f),
                "kind": kind(f),
                "folder": f.is_dir(),
                "size_kb": size(f),
                "modified": datetime.fromtimestamp(f.stat().st_mtime, UTC)
                .replace(tzinfo=None)
                .isoformat(timespec="seconds"),
                "path": str(f.relative_to(e.root / "exports")).replace("\\", "/"),
            }
            for f in workflow.list_exports(e)
        ]

    def export(self, name: str, body: dict) -> dict[str, Any]:
        """Write the workbook or the PDF. With ``background``: a task with a percentage."""
        if not body.get("background"):
            with self._locked():
                return self._export(name, body)
        e = self.eng(name)
        from bcfee.reporting import list_runs

        if not list_runs(e):
            raise ApiError(400, "No test run yet: run the tests first.")

        def work(job: Job) -> dict[str, Any]:
            def follow(share: float, stage: str) -> None:
                job.share, job.stage = share, stage

            return self._export(name, body, follow)

        return self._start_job(EXPORT_JOB, name, work)

    def _export(self, name: str, body: dict, on_progress=None) -> dict[str, Any]:
        from bcfee.reporting import write_summary_pdf, write_working_papers
        from bcfee.reporting.workbook import Steps

        e = self.eng(name)
        run_id = body.get("run_id") or None
        kind = body.get("kind")
        steps = Steps(on_progress)
        prepare(e)
        try:
            if kind == "xlsx":
                out = write_working_papers(e, run_id, steps=steps)
            elif kind == "pdf":
                out = write_summary_pdf(e, run_id)
            else:
                raise ApiError(400, "kind must be xlsx or pdf")
        except FileNotFoundError as exc:
            from bcfee.reporting import list_runs

            if not list_runs(e):
                raise ApiError(400, "No test run yet: run the tests first.") from exc
            path = str(exc.filename or exc)
            raise ApiError(
                500,
                f"The export stopped: Windows could not write {Path(path).name} (its full "
                f"path has {len(path)} characters; Windows allows 259). Nothing was saved.",
            ) from exc
        except RuntimeError as exc:  # ReportLab missing
            raise ApiError(400, str(exc)) from exc
        from bcfee import signoff

        signoff.log(e, "exported", kind=kind, file=out.name, run_id=run_id, seconds=steps.seconds)
        return {"file": out.name, "folder": str(out.parent)}

    def open_export(self, name: str, body: dict) -> dict[str, Any]:
        """Open an export with its default program, or show it in its folder (reveal).
        The engine runs on the reviewer's own computer, so this opens it there."""
        p = self.export_file(name, body.get("path") or "", folders=True)
        reveal = bool(body.get("reveal"))
        try:
            if sys.platform == "win32":
                if reveal:
                    import subprocess

                    # One quoted argument: Explorer misreads a path holding "=" or ","
                    # (run_id=...) when it is passed separately, and opens Desktop.
                    subprocess.Popen(f'explorer /select,"{p}"')  # noqa: S602,S603,S607
                else:
                    os.startfile(str(p))  # type: ignore[attr-defined]  # noqa: S606
                from bcfee.window import bring_to_front

                # Explorer titles a folder window with the folder's name; Excel and PDF
                # readers put the file name in theirs.
                title = p.parent.name if reveal else (p.name if p.is_dir() else p.stem)
                threading.Thread(target=bring_to_front, args=(title,), daemon=True).start()
            else:
                import subprocess

                opener = "open" if sys.platform == "darwin" else "xdg-open"
                target = p.parent if reveal and opener == "xdg-open" else p
                args = (
                    [opener, "-R", str(p)] if reveal and opener == "open" else [opener, str(target)]
                )
                subprocess.Popen(args)  # noqa: S603
        except OSError as exc:
            raise ApiError(400, f"Could not open {p.name}: {exc}") from exc
        return {"opened": p.name, "reveal": reveal}

    def export_file(self, name: str, rel: str, folders: bool = False) -> Path:
        e = self.eng(name)
        base = (e.root / "exports").resolve()
        p = (base / rel).resolve()
        if base in p.parents and folders and p.is_dir() and p.name.endswith("_csv"):
            return p
        if (
            base not in p.parents
            or not p.is_file()
            or p.suffix.lower() not in (".xlsx", ".pdf", ".json")
        ):
            raise ApiError(404, "no such export")
        return p


# --------------------------------------------------------------------------- HTTP


_ROUTES: list[tuple[str, re.Pattern, str]] = [
    (m, re.compile("^/api" + p + "$"), fn)
    for m, p, fn in [
        ("GET", r"/state", "state"),
        ("GET", r"/ping", "ping"),
        ("POST", r"/workspace", "set_workspace"),
        ("POST", r"/engagements", "create"),
        ("POST", r"/demo", "start_demo"),
        ("GET", r"/jobs/(?P<job_id>[0-9a-f]+)", "job"),
        ("GET", r"/folder", "folder"),
        ("POST", r"/pick-folder", "pick_folder"),
        ("POST", r"/pick-files", "pick_files"),
        ("GET", r"/e/(?P<name>[^/]+)", "overview"),
        ("GET", r"/e/(?P<name>[^/]+)/loads", "loads"),
        ("GET", r"/e/(?P<name>[^/]+)/files", "files"),
        ("POST", r"/e/(?P<name>[^/]+)/free-space", "free_space"),
        ("GET", r"/e/(?P<name>[^/]+)/load-tasks", "load_tasks"),
        ("POST", r"/e/(?P<name>[^/]+)/upload", "upload"),
        ("POST", r"/e/(?P<name>[^/]+)/load-folder", "load_folder"),
        ("POST", r"/e/(?P<name>[^/]+)/load-paths", "load_paths"),
        ("GET", r"/e/(?P<name>[^/]+)/mapping", "mapping"),
        ("POST", r"/e/(?P<name>[^/]+)/mapping", "save_mapping"),
        ("GET", r"/e/(?P<name>[^/]+)/categories", "categories"),
        ("POST", r"/e/(?P<name>[^/]+)/categories", "save_categories"),
        ("GET", r"/e/(?P<name>[^/]+)/readiness", "readiness"),
        ("GET", r"/e/(?P<name>[^/]+)/portfolio", "portfolio"),
        ("GET", r"/e/(?P<name>[^/]+)/moves", "moves"),
        ("GET", r"/e/(?P<name>[^/]+)/fee-tranches", "fee_tranches"),
        ("GET", r"/e/(?P<name>[^/]+)/lan/(?P<lan>[^/]+)", "lan"),
        ("GET", r"/e/(?P<name>[^/]+)/runs", "runs"),
        ("POST", r"/e/(?P<name>[^/]+)/runs", "start_run"),
        ("GET", r"/e/(?P<name>[^/]+)/runs/(?P<run_id>[^/]+)/checks", "checks"),
        ("GET", r"/e/(?P<name>[^/]+)/runs/(?P<run_id>[^/]+)/exceptions", "exceptions"),
        ("POST", r"/e/(?P<name>[^/]+)/dispositions", "dispose"),
        ("GET", r"/e/(?P<name>[^/]+)/review", "review_state"),
        ("GET", r"/e/(?P<name>[^/]+)/schedules", "schedules"),
        ("POST", r"/e/(?P<name>[^/]+)/review/sign", "review_sign"),
        ("POST", r"/e/(?P<name>[^/]+)/review/notes", "review_note"),
        ("GET", r"/e/(?P<name>[^/]+)/exports", "exports"),
        ("POST", r"/e/(?P<name>[^/]+)/exports", "export"),
        ("GET", r"/e/(?P<name>[^/]+)/exports/file", "export_file"),
        ("POST", r"/e/(?P<name>[^/]+)/exports/open", "open_export"),
        ("GET", r"/e/(?P<name>[^/]+)/settings", "settings"),
        ("POST", r"/e/(?P<name>[^/]+)/settings", "save_settings"),
        ("POST", r"/e/(?P<name>[^/]+)/config/export", "export_config"),
        ("POST", r"/e/(?P<name>[^/]+)/config/import", "import_config"),
        ("GET", r"/e/(?P<name>[^/]+)/sources", "sources"),
        ("POST", r"/e/(?P<name>[^/]+)/find", "find"),
        ("GET", r"/e/(?P<name>[^/]+)/sql", "sql_schema"),
        ("POST", r"/e/(?P<name>[^/]+)/sql", "sql"),
        ("GET", r"/system", "system"),
        ("POST", r"/system/limits", "system_limits"),
        ("POST", r"/system/clear", "system_clear"),
    ]
]


def make_handler(svc: Service, token: str, static_dir: Path | None, port: int):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    class Handler(BaseHTTPRequestHandler):
        server_version = "bcfee"

        def log_message(self, fmt, *args):  # quiet; no client data in logs
            pass

        def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, obj: Any):
            self._send(status, json.dumps(obj).encode("utf-8"), "application/json")

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def _handle(self, method: str):
            if self.headers.get("Host") not in hosts:
                return self._json(403, {"error": "localhost only"})
            url = urlparse(self.path)
            if not url.path.startswith("/api/"):
                return self._static(url.path) if method == "GET" else self._json(405, {})
            if not secrets.compare_digest(self.headers.get("X-Bcfee-Token", ""), token):
                msg = (
                    "This page is not connected to the running app (missing or old token). "
                    "Open BC Fee Analytics again from its desktop shortcut."
                )
                return self._json(403, {"error": msg})
            svc.last_seen = time.monotonic()
            q = {k: v[-1] for k, v in parse_qs(url.query).items()}
            for m, pat, fn in _ROUTES:
                hit = pat.match(url.path)
                if m == method and hit:
                    if fn not in ("state", "ping", "load_tasks", "job"):  # the window's own
                        svc.last_used = time.monotonic()
                    try:
                        return self._call(fn, hit.groupdict(), q)
                    except ApiError as exc:
                        return self._json(exc.status, {"error": exc.message, **exc.extra})
                    except Exception as exc:  # noqa: BLE001 - reported to the screen
                        return self._json(500, {"error": f"{type(exc).__name__}: {exc}"})
            return self._json(404, {"error": "no such API call"})

        def _body(self) -> bytes:
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if not 0 <= n <= MAX_BODY_BYTES:
                # A negative length would make read() wait for the connection to close.
                self.close_connection = True
                raise ApiError(
                    413, "File too large or request malformed. Load large files from a folder."
                )
            return self.rfile.read(n) if n else b""

        def _call(self, fn: str, args: dict[str, str], q: dict[str, str]):
            key = self.headers.get("X-Bcfee-Key")
            args = {k: unquote(v) for k, v in args.items()}
            if fn == "upload":
                out = svc.upload(args["name"], q.get("file", ""), self._body(), q, key)
            elif fn == "export_file":
                p = svc.export_file(args["name"], q.get("path", ""))
                ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
                disp = f'attachment; filename="{p.name}"'
                return self._send(200, p.read_bytes(), ctype, {"Content-Disposition": disp})
            elif fn in ("state", "system", "ping"):
                out = getattr(svc, fn)()
            elif fn == "job":
                out = svc.job(args["job_id"])
            elif fn == "folder":
                out = svc.folder(q.get("path", ""), q.get("recursive", "") in ("1", "true"))
            elif fn in ("exceptions",):
                out = svc.exceptions(args["name"], args["run_id"], q)
            elif fn in ("review_state", "schedules", "fee_tranches"):
                out = getattr(svc, fn)(args["name"], q)
            elif fn == "overview":
                out = svc.overview(args["name"], key)
            elif self.command == "POST":
                raw = self._body()
                try:
                    body = json.loads(raw or b"{}")
                except ValueError as exc:
                    raise ApiError(400, "body must be JSON") from exc
                if not isinstance(body, dict):
                    raise ApiError(400, "body must be a JSON object")
                if fn in ("system_limits", "system_clear"):
                    out = getattr(svc, fn)(body)
                elif fn == "set_workspace":
                    out = svc.set_workspace(body.get("path", ""))
                elif fn in ("pick_folder", "pick_files"):
                    if not svc.picker.acquire(blocking=False):
                        raise ApiError(409, "A file window is already open: look behind this one.")
                    try:
                        out = getattr(svc, fn)(str(body.get("initial") or ""))
                    finally:
                        svc.picker.release()
                elif fn == "create":
                    out = svc.create(body.get("name", ""), body)
                elif fn == "start_demo":
                    out = svc.start_demo(body)
                elif fn == "export_config":
                    out = svc.export_config(args["name"])
                elif fn in ("load_folder", "load_paths", "save_mapping", "import_config"):
                    out = getattr(svc, fn)(args["name"], body, key)
                else:
                    out = getattr(svc, fn)(args["name"], body)
            else:
                out = getattr(svc, fn)(**args)
            return self._json(200, out)

        def _static(self, path: str):
            if static_dir is None or not (static_dir / "index.html").exists():
                msg = (
                    "<h1>Lekhāparīkṣā desktop</h1><p>The app is not built yet. Run "
                    "<code>npm install</code> and <code>npm run build</code> in the "
                    "<code>desktop</code> folder, then restart.</p>"
                )
                return self._send(200, msg.encode("utf-8"), "text/html; charset=utf-8")
            root = static_dir.resolve()
            p = (root / unquote(path).lstrip("/")).resolve()
            if path in ("", "/") or root not in p.parents or not p.is_file():
                p = root / "index.html"
            body = p.read_bytes()  # never the token: any local user can fetch these files
            ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            if ctype.startswith("text/") or p.suffix in (".js", ".css", ".svg"):
                ctype += "; charset=utf-8" if "charset" not in ctype else ""
            csp = (
                "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
                "font-src 'self' data:; connect-src 'self'; frame-ancestors 'none'"
            )
            return self._send(200, body, ctype, {"Content-Security-Policy": csp})

    return Handler


class LocalServer(ThreadingHTTPServer):
    """The app's HTTP server. The port is held exclusively: on Windows, Python's default
    ``SO_REUSEADDR`` lets a second process bind the same port, so a second launch (or another
    local program) would start beside the running app instead of failing."""

    daemon_threads = True
    allow_reuse_address = sys.platform != "win32"

    def server_bind(self) -> None:
        if sys.platform == "win32":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def token_file(port: int) -> Path:
    """Where a running server keeps its token for a second launch by the same user: the
    user's own local app-data folder, which other users of the computer cannot read."""
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / ".local" / "state"
    return root / "Lekha" / f"bcfee-desktop-{port}.token"


def _write_token(path: Path, token: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as f:
        f.write(token)
    os.replace(tmp, path)


def app_url(port: int, token: str) -> str:
    """The address that opens the app. The page takes the token from ``?t=`` and then
    removes it from the address bar; the server never puts it in a page."""
    return f"http://127.0.0.1:{port}/?t={token}"


def running_app(port: int) -> tuple[str, str] | None:
    """``(workspace, token)`` of a BC Fee Analytics desktop server this user started on
    ``port``, else None. Only the user who started it can read its token file."""
    try:
        token = token_file(port).read_text(encoding="ascii").strip()
    except OSError:
        return None
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never via a proxy
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/state", headers={"X-Bcfee-Token": token}
    )
    try:
        with opener.open(req, timeout=10) as r:
            return str(json.load(r)["workspace"]), token
    except (OSError, ValueError, KeyError):
        return None


def serve(
    workspace: str | Path | None = None,
    port: int = DEFAULT_PORT,
    static_dir: Path | None = STATIC_DIR,
    token: str | None = None,
    ready=None,
    idle_exit: float | None = None,
    stop: threading.Event | None = None,
    window_open=None,
) -> None:
    """Run the server until interrupted. ``ready(url)`` is called once it listens, with the
    address that opens the app (token included). With ``idle_exit`` (seconds) the server
    stops when no page has called it for that long and no task is running, which is how
    the app-window launcher ends when its window is closed (never while
    ``window_open()`` is true: Windows pauses the page of a minimised window or a sleeping
    computer, which then cannot call); setting ``stop`` stops it too."""
    from bcfee.tools import load_engine_limits

    load_engine_limits()  # memory / threads the auditor set on the System screen
    svc = Service(workspace or workflow.default_workspace())
    token = token or secrets.token_urlsafe(24)
    httpd = LocalServer(("127.0.0.1", port), None)
    port = httpd.server_address[1]  # port 0 picks a free one; the Host check needs the real one
    httpd.RequestHandlerClass = make_handler(svc, token, static_dir, port)
    tfile = token_file(port)
    try:
        _write_token(tfile, token)
    except OSError:
        tfile = None  # a second launch then cannot find this one; the app itself still works
    if ready:
        ready(app_url(port, token))
    if idle_exit or stop is not None:

        def watch() -> None:
            ev = stop or threading.Event()
            tick = time.monotonic()
            closed = False
            while True:
                if not closed and ev.wait(5):
                    closed = True
                    if not svc.working:
                        break
                if closed:
                    # The window was closed during a load: finish it first. If the app was
                    # opened again meanwhile (a page calls), carry on as usual.
                    time.sleep(1)
                    if not svc.working:
                        if time.monotonic() - svc.last_seen > REOPEN_SECONDS:
                            break
                        ev, closed = threading.Event(), False
                    tick = time.monotonic()
                    continue
                now = time.monotonic()
                if now - tick > 60:
                    # The computer slept (Windows' clock counts sleep). The open window
                    # has not had a chance to call yet: give it a fresh allowance.
                    svc.last_seen = now
                tick = now
                idle = now - svc.last_seen
                if idle_exit and idle > idle_exit and not svc.working:
                    if window_open is not None and window_open():
                        continue
                    break
            httpd.shutdown()

        threading.Thread(target=watch, name="bcfee-idle", daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        if tfile is not None:
            try:
                if tfile.read_text(encoding="ascii").strip() == token:
                    tfile.unlink()
            except OSError:
                pass


__all__ = [
    "DEFAULT_PORT",
    "ApiError",
    "LocalServer",
    "Service",
    "jsonable",
    "make_handler",
    "app_url",
    "running_app",
    "token_file",
    "serve",
]
