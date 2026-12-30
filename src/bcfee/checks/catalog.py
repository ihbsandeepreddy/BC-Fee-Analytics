"""Read the check catalog (``checks/a20``, ``checks/a21``) and each check's implementation.

The YAML specs are owned by the catalog tooling in ``checks/tooling`` (which validates them
strictly). The engine only needs a few fields, so it reads them leniently here and ignores
the rest.

An implementation sits next to its spec (``impl.file``):

* ``.sql``: one DuckDB ``SELECT`` returning one row per exception (see :mod:`bcfee.checks.sql`
  for the output columns and the ``-- directive:`` header lines).
* ``.py``: a module with ``run(ctx) -> str | pyarrow.Table | duckdb.DuckDBPyRelation``.
  Returning a string runs it as SQL with the same contract. Module-level ``REQUIRES``,
  ``POPULATION`` and ``PARAMS`` play the role of the SQL header directives.
"""

from __future__ import annotations

import importlib.util
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

import yaml

#: libyaml when available: about 5x faster on the large dictionary and catalog.
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


#: Repository ``checks/`` folder; override with ``BCFEE_CHECKS_DIR``.
DEFAULT_CHECKS_DIR = Path(__file__).resolve().parents[3] / "checks"

_DIRECTIVE = re.compile(
    r"^--\s*(?:(requires|population|needs|partial|months)\s*:|(param|severity)\s)\s*(.*?)\s*$", re.I
)


def checks_dir() -> Path:
    return Path(os.environ.get("BCFEE_CHECKS_DIR", DEFAULT_CHECKS_DIR))


@dataclass
class Implementation:
    """A parsed implementation file."""

    kind: str  # "sql" | "python"
    path: Path
    sql: str | None = None
    module: ModuleType | None = None
    requires: list[str] | None = None  # report slugs; None = derive from the spec
    # Reports only a part of the test reads: without them that part is skipped and said so.
    partial: list[str] = field(default_factory=list)
    needs: list[str] = field(default_factory=list)  # "report.column": not run without it
    months: int = 1  # monthly portfolio files the test compares: not run with fewer
    population: str | None = None  # SQL returning one count
    params: dict[str, Any] = field(default_factory=dict)  # implementation defaults
    severity: dict[str, str] = field(default_factory=dict)  # level -> SQL condition


@dataclass
class CheckSpec:
    ref: str
    sheet: str
    group: str
    title: str
    priority: str
    entity: str
    amount_at_risk: str | None
    reports: list[dict]
    builds_on: list[str]
    params: dict[str, dict]
    severity: dict[str, str]
    judgment: dict
    impl_kind: str
    impl_file: str
    impl_status: str
    path: Path
    raw: dict

    @property
    def slug(self) -> str:
        return self.path.stem

    def impl_path(self, root: Path) -> Path:
        return root.parent / self.impl_file

    def param_defaults(self) -> dict[str, Any]:
        return {k: (v or {}).get("default") for k, v in self.params.items()}


def _spec_from(path: Path, d: dict) -> CheckSpec:
    impl = d.get("impl") or {}
    return CheckSpec(
        ref=d["ref"],
        sheet=d.get("source_sheet", path.parent.name.upper()),
        group=d.get("group", ""),
        title=d.get("title", ""),
        priority=d.get("priority", ""),
        entity=d.get("entity", "lan"),
        amount_at_risk=d.get("amount_at_risk"),
        reports=d.get("reports") or [],
        builds_on=d.get("builds_on") or [],
        params=d.get("params") or {},
        severity={k: v for k, v in (d.get("severity") or {}).items() if v},
        judgment=d.get("judgment") or {},
        impl_kind=impl.get("kind", "sql"),
        impl_file=impl.get("file", ""),
        impl_status=impl.get("status", "planned"),
        path=path,
        raw=d,
    )


def load_catalog(root: Path | None = None, sheets: tuple[str, ...] = ("a4a", "a4b")) -> dict:
    """Return ``{ref: CheckSpec}`` for every spec under ``root/<sheet>/*.yaml``, in the audit
    program's row order (the order of the process)."""
    root = Path(root or checks_dir())
    out: dict[str, CheckSpec] = {}
    for sheet in sheets:
        docs = []
        for p in sorted((root / sheet).glob("*.yaml")):
            d = yaml.load(p.read_text(encoding="utf-8"), Loader=_YAML_LOADER)
            docs.append((p, d))
        # The audit program lists analytics in the order the work is done (data integrity
        # first, trends last); keep that order, not the file names' alphabetical one.
        docs.sort(key=lambda x: (x[1].get("source_row") or 10**9, x[0].name))
        for p, d in docs:
            s = _spec_from(p, d)
            out[s.ref] = s
    return out


def _parse_value(text: str) -> Any:
    v = yaml.load(text, Loader=_YAML_LOADER)
    return v


def parse_sql(path: Path) -> Implementation:
    sql = path.read_text(encoding="utf-8")
    impl = Implementation(kind="sql", path=path, sql=sql)
    for line in sql.splitlines():
        m = _DIRECTIVE.match(line.strip())
        if not m:
            continue
        key, val = (m.group(1) or m.group(2)).lower(), m.group(3)
        if key == "needs":
            impl.needs = [s.strip() for s in val.split(",") if s.strip()]
        elif key == "months":
            impl.months = int(val)
        elif key == "partial":
            impl.partial = [s.strip() for s in val.split(",") if s.strip()]
        elif key == "requires":
            impl.requires = [s.strip() for s in val.split(",") if s.strip()]
        elif key == "population":
            impl.population = val
        elif key == "param":
            name, _, v = val.partition("=")
            impl.params[name.strip()] = _parse_value(v.strip())
        elif key == "severity":
            level, _, cond = val.partition("=")
            impl.severity[level.strip().lower()] = cond.strip()
    return impl


def load_python(path: Path) -> Implementation:
    name = "bcfee_check_" + re.sub(r"\W", "_", path.stem)
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot import {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not hasattr(mod, "run"):
        raise AttributeError(f"{path} has no run(ctx)")
    return Implementation(
        kind="python",
        path=path,
        module=mod,
        requires=getattr(mod, "REQUIRES", None),
        population=getattr(mod, "POPULATION", None),
        params=dict(getattr(mod, "PARAMS", {})),
        severity=dict(getattr(mod, "SEVERITY", {})),
    )


def load_implementation(spec: CheckSpec, root: Path | None = None) -> Implementation | None:
    """The implementation file of a spec, or ``None`` when it does not exist yet."""
    root = Path(root or checks_dir())
    p = spec.impl_path(root)
    if not p.exists():
        return None
    return parse_sql(p) if p.suffix == ".sql" else load_python(p)
