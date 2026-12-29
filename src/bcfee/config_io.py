"""Export and import an engagement's configuration, never its data.

A configuration file (JSON) carries the analytics settings (``settings.yaml``: parameters,
review periods, outputs, risk scoring) and the confirmed column mappings (client header ->
standard column, per report). It holds no client rows, no file names, no load history and
no PII key, so it can be handed to a colleague or reused for the next quarter or client.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bcfee import __version__
from bcfee import settings as cfg
from bcfee.dictionary import load_dictionary
from bcfee.intake.mapping import read_confirmed
from bcfee.storage import Engagement, Manifest, refresh_catalog

FORMAT = "bcfee-config"
FORMAT_VERSION = 1


def export_config(e: Engagement) -> dict[str, Any]:
    """The configuration of ``e`` as a JSON-ready document."""
    mappings: dict[str, dict[str, str | None]] = {}
    if e.mappings_dir.is_dir():
        for p in sorted(e.mappings_dir.glob("*.yaml")):
            confirmed = read_confirmed(p)
            if confirmed:
                mappings[p.stem] = dict(sorted(confirmed.items()))
    return {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "app_version": __version__,
        "exported_at": datetime.now(UTC).replace(tzinfo=None).isoformat(timespec="seconds"),
        "exported_from": e.root.name,
        "contains": "Analytics settings and confirmed column mappings only. No client data.",
        "settings": cfg.load_settings(e),
        "mappings": mappings,
    }


def write_config_file(e: Engagement, out: Path | None = None) -> Path:
    """Write :func:`export_config` to ``exports/config/BCFee_config_<engagement>_<stamp>.json``
    (or ``out``); never overwrites."""
    if out is None:
        stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
        base = e.root / "exports" / "config" / f"BCFee_config_{e.root.name}_{stamp}"
        out, n = base.with_suffix(".json"), 1
        while out.exists():
            n += 1
            out = base.with_name(f"{base.name}-{n}.json")
    if out.exists():
        raise FileExistsError(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(export_config(e), indent=2, ensure_ascii=False, default=str)
    out.write_text(text, encoding="utf-8")
    return out


def read_config(doc: dict[str, Any] | str | bytes) -> dict[str, Any]:
    """Parse and check a configuration document; raises ValueError when it is not one."""
    if isinstance(doc, str | bytes):
        try:
            doc = json.loads(doc)
        except ValueError as exc:
            raise ValueError(
                "This file is not a BC Fee Analytics configuration file (not JSON)."
            ) from exc
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise ValueError("This file is not a BC Fee Analytics configuration file.")
    if int(doc.get("format_version") or 0) > FORMAT_VERSION:
        raise ValueError(
            "This configuration was made by a newer version of the app. Update the app first."
        )
    if not isinstance(doc.get("settings") or {}, dict):
        raise ValueError("The configuration's settings are not readable.")
    if not isinstance(doc.get("mappings") or {}, dict):
        raise ValueError("The configuration's column mappings are not readable.")
    return doc


def import_config(
    e: Engagement,
    doc: dict[str, Any] | str | bytes,
    *,
    settings: bool = True,
    mappings: bool = True,
    review_dates: bool = False,
    pii_key: bytes | None = None,
) -> dict[str, Any]:
    """Apply a configuration to ``e``.

    ``settings`` replaces the analytics settings, keeping this engagement's own review
    period unless ``review_dates``. ``mappings`` adds the confirmed column mappings; a
    report already loaded is rebuilt with them (which needs ``pii_key`` when its files
    hold PII). Returns what changed."""
    from bcfee import workflow

    doc = read_config(doc)
    out: dict[str, Any] = {"settings": False, "reports": [], "rebuilt": [], "skipped": []}
    if settings and doc.get("settings"):
        new = dict(doc["settings"])
        if not review_dates:
            new["review"] = cfg.load_settings(e)["review"]
        cfg.save_settings(e, new)
        refresh_catalog(e)  # the product tags are part of the portfolio view
        out["settings"] = True
    if mappings:
        dic = load_dictionary()
        current = {r.report for r in Manifest.read(e).current_loads()}
        for slug, confirmed in (doc.get("mappings") or {}).items():
            try:
                spec = dic.report(slug)
            except KeyError:
                out["skipped"].append(f"{slug}: not a report this app knows")
                continue
            ok = {
                str(h): std
                for h, std in (confirmed or {}).items()
                if std is None or spec.has_column(std)
            }
            bad = len(confirmed or {}) - len(ok)
            if bad:
                out["skipped"].append(f"{spec.name}: {bad} mapping(s) to unknown columns")
            changed = {
                h: s for h, s in ok.items() if read_confirmed(e.mapping_path(slug)).get(h, ...) != s
            }
            if not changed:
                continue
            if slug in current:
                workflow.confirm_mappings(e, slug, changed, pii_key=pii_key)
                out["rebuilt"].append(spec.name)
            else:
                _write_confirmed(e, slug, changed)
            out["reports"].append(spec.name)
    return out


def _write_confirmed(e: Engagement, slug: str, updates: dict[str, str | None]) -> None:
    """Add confirmed mappings for a report with no data loaded yet (nothing to rebuild)."""
    import yaml

    path = e.mapping_path(slug)
    confirmed = read_confirmed(path)
    confirmed.update(updates)
    pending = {}
    if path.exists():
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        pending = {k: v for k, v in (doc.get("pending") or {}).items() if k not in confirmed}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "# Header mapping for this report (confirmed in the dashboards or by hand).\n"
        + yaml.safe_dump(
            {"report": slug, "confirmed": confirmed, "pending": pending},
            sort_keys=False,
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
