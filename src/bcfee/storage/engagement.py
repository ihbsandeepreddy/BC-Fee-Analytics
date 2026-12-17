"""Engagement folder layout.

Every engagement is one self-contained folder that can be archived or deleted as a unit::

    <engagement>/
      landing/<report>/as_on_date=YYYY-MM-DD/<sha12>_<original name>   # read-only copies
      bronze/<report>/as_on_date=YYYY-MM-DD/part-<load_id>.parquet     # all VARCHAR + lineage
      silver/<report>/as_on_date=YYYY-MM-DD/part-<load_id>.parquet     # standard names, typed
      silver/_rejects/<report>/as_on_date=YYYY-MM-DD/part-<load_id>.parquet
      gold/<table>/as_on_date=YYYY-MM-DD/part-<n>.parquet              # built by the model module
      results/run_id=<uuid>/{check_runs,exceptions}.parquet            # written by checks (M6)
      mappings/<report>.yaml                                           # header -> standard name
      manifest.json                                                    # every load, hashes, totals
      catalog.duckdb                                                   # views over current files

Layers are written once. A re-load writes a new ``part-<load_id>`` file and the manifest
marks the older load as superseded; the catalog views only read current loads.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path

LAYERS = ("landing", "bronze", "silver", "gold", "results")


@dataclass(frozen=True)
class Engagement:
    """Paths inside one engagement folder."""

    root: Path

    @classmethod
    def create(cls, root: str | Path) -> Engagement:
        """Create (or open) the folder structure for an engagement."""
        e = cls(Path(root).resolve())
        for layer in LAYERS:
            (e.root / layer).mkdir(parents=True, exist_ok=True)
        e.mappings_dir.mkdir(exist_ok=True)
        return e

    @property
    def manifest_path(self) -> Path:
        return self.root / "manifest.json"

    @property
    def catalog_path(self) -> Path:
        return self.root / "catalog.duckdb"

    @property
    def mappings_dir(self) -> Path:
        return self.root / "mappings"

    def mapping_path(self, report_slug: str) -> Path:
        return self.mappings_dir / f"{report_slug}.yaml"

    def partition_dir(self, layer: str, table: str, as_on_date: date) -> Path:
        if layer not in LAYERS:
            raise ValueError(f"unknown layer {layer!r}")
        return self.root / layer / table / f"as_on_date={as_on_date.isoformat()}"

    def rejects_dir(self, report_slug: str, as_on_date: date) -> Path:
        return (
            self.root / "silver" / "_rejects" / report_slug / f"as_on_date={as_on_date.isoformat()}"
        )

    def results_dir(self, run_id: str) -> Path:
        return self.root / "results" / f"run_id={run_id}"

    def relative(self, path: Path) -> str:
        """Path relative to the engagement root, as stored in the manifest."""
        return Path(path).resolve().relative_to(self.root).as_posix()

    def absolute(self, rel: str) -> Path:
        return self.root / rel
