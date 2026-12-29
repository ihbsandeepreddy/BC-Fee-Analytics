"""The BC fee report list and standard column names.

Typical use::

    from bcfee.dictionary import load_dictionary
    d = load_dictionary()                 # the committed dictionary.yaml
    lm = d.report("Loan Master")          # or d.report("loan_master")
    lm.key_columns                        # ('lan',)
    lm.arrow_schema()                     # Silver schema for the report
    d.alias_index["loan account no"]      # 'lan'
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

from bcfee.dictionary.models import (
    PII_COLUMNS,
    ColumnSpec,
    Dictionary,
    ReportSpec,
    Required,
    Scope,
    normalise_header,
    slugify,
    squash,
)

#: libyaml when available: about 5x faster on the large dictionary and catalog.
_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

DEFAULT_PATH = Path(__file__).parent / "data" / "dictionary.yaml"


def load_dictionary_file(path: str | Path) -> Dictionary:
    """Load a dictionary YAML (as written by :func:`bcfee.dictionary.builder.write_yaml`)."""
    doc = yaml.load(Path(path).read_text(encoding="utf-8"), Loader=_YAML_LOADER)
    for r in doc["reports"]:
        for c in r["columns"]:
            c.pop("physical_type", None)
    return Dictionary.model_validate(doc)


@lru_cache(maxsize=1)
def load_dictionary() -> Dictionary:
    """The committed dictionary, cached."""
    return load_dictionary_file(DEFAULT_PATH)


__all__ = [
    "PII_COLUMNS",
    "ColumnSpec",
    "Dictionary",
    "ReportSpec",
    "Required",
    "Scope",
    "load_dictionary",
    "load_dictionary_file",
    "normalise_header",
    "slugify",
    "squash",
]
