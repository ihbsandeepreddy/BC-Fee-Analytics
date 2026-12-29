"""How far one file's load has got, for the progress bar on the Load data screen.

A load runs through fixed stages. Each has a share of the bar (its share of the time on a
5.8 GB portfolio file) and moves by bytes, rows or DuckDB's own query progress, so the
percentage reflects work done, not a timer.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import duckdb

#: (stage, share of the bar, what the auditor sees)
STAGES: tuple[tuple[str, float, str], ...] = (
    ("hash", 5, "Checking the file"),
    ("count", 5, "Counting rows"),
    ("land", 7, "Keeping a copy of the original"),
    ("read", 33, "Reading rows"),
    ("type", 30, "Converting dates and amounts"),
    ("write", 15, "Saving the checked data"),
    ("total", 5, "Totals and duplicate checks"),
)
#: The stages left when a file must be read again, row by row (irregular rows).
_AGAIN: tuple[tuple[str, float, str], ...] = (
    ("again", 55, "Reading row by row (some rows are irregular)"),
    ("type", 28, "Converting dates and amounts"),
    ("write", 13, "Saving the checked data"),
    ("total", 4, "Totals and duplicate checks"),
)
#: A load rebuilt from the data already kept, after its column mapping changed.
REBUILD: tuple[tuple[str, float, str], ...] = (
    ("type", 60, "Converting dates and amounts"),
    ("write", 30, "Saving the checked data"),
    ("total", 10, "Totals and duplicate checks"),
)
_POLL_SECONDS = 0.5


class LoadProgress:
    """Calls ``report(fraction, label)`` as a file's load moves on; never goes back."""

    def __init__(
        self,
        report: Callable[[float, str], None] | None = None,
        plan: tuple[tuple[str, float, str], ...] = STAGES,
    ) -> None:
        self._report = report
        self._best = 0.0
        self._base, self._share, self._label = 0.0, 0.0, ""
        self._plan, self._start = plan, 0.0

    def stage(self, key: str) -> None:
        if key == "again":  # the slow read and what follows share what is left of the bar
            self._plan, self._start = _AGAIN, self._best
        scale = (1 - self._start) / sum(s for _, s, _ in self._plan)
        base = 0.0
        for k, share, label in self._plan:
            if k == key:
                self._base = self._start + base * scale
                self._share, self._label = share * scale, label
                self.at(0)
                return
            base += share
        raise KeyError(key)

    def at(self, fraction: float) -> None:
        """``fraction`` (0 to 1) of the current stage is done."""
        if self._report is None:
            return
        self._best = max(self._best, self._base + self._share * min(max(fraction, 0.0), 1.0))
        self._report(self._best, self._label)

    @contextmanager
    def watch(self, con: duckdb.DuckDBPyConnection) -> Iterator[None]:
        """Follow the DuckDB statement that runs inside the block."""
        if self._report is None:
            yield
            return
        con.execute("SET enable_progress_bar = true").fetchall()
        con.execute("SET enable_progress_bar_print = false").fetchall()
        stop = threading.Event()

        def poll() -> None:
            while not stop.wait(_POLL_SECONDS):
                pct = con.query_progress()
                if pct > 0:  # -1: nothing to report yet
                    self.at(pct / 100)

        t = threading.Thread(target=poll, name="bcfee-progress", daemon=True)
        t.start()
        try:
            yield
        finally:
            stop.set()
            t.join()
