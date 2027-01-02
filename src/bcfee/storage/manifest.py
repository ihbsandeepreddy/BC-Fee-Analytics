"""``manifest.json``: one record per load of a client file, with hashes and control totals.

The manifest is the engagement's lineage record (DCI-00 / DCI-01 evidence). It is rewritten
atomically on every change; records are never deleted, only marked superseded.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from bcfee.storage.engagement import Engagement


class ColumnMapping(BaseModel):
    """How one client header was mapped (see :mod:`bcfee.intake.mapping`)."""

    source: str
    standard: str | None
    method: str  # exact | global | confirmed | fuzzy | unmapped | conflict | ignored
    score: float = 1.0


class LoadRecord(BaseModel):
    """One client file loaded into Landing, Bronze and (if mapped) Silver."""

    load_id: str
    report: str = Field(description="Report slug.")
    as_on_date: date
    source_name: str = Field(description="Original file name as received.")
    sha256: str
    size_bytes: int
    landing_path: str
    bronze_path: str
    silver_path: str | None = None
    rejects_path: str | None = None
    sheet: str | None = None
    header_row: int = Field(1, description="1-based row of the header in the source file.")
    rows_bronze: int = 0
    rows_silver: int = 0
    rows_rejected: int = 0
    duplicate_keys: int = Field(0, description="Rows sharing a Key with another row.")
    control_totals: dict[str, Decimal] = Field(
        default_factory=dict, description="Sum of each Amount column in Silver."
    )
    mapping: list[ColumnMapping] = Field(default_factory=list)
    date_formats: dict[str, str | None] = Field(
        default_factory=dict, description="Date format detected per Date column."
    )
    silver_version: int = Field(0, description="Bumped each time Silver is rebuilt.")
    missing_required: list[str] = Field(
        default_factory=list, description="Key/Y columns of the report not found in the file."
    )
    blank_columns: list[str] = Field(
        default_factory=list,
        description="Mapped columns left blank: personal data loaded without the PII key, and "
        "Key columns the file does not have.",
    )
    warnings: list[str] = Field(default_factory=list)
    status: str = Field("bronze", description="bronze | silver | needs_mapping")
    loaded_at: datetime
    superseded_by: str | None = None
    included: bool = Field(True, description="Whether the tests and outputs use this file.")
    months: dict[str, int] = Field(
        default_factory=dict, description="Rows per month end, by the date of each row."
    )
    from_month: date | None = Field(
        None,
        description="First month the auditor said the file holds (the last is that of "
        "as_on_date): the same month for a file of one month. None if not said.",
    )
    columns_checked_at: datetime | None = Field(
        None, description="When the auditor confirmed the columns of this file."
    )
    removed_at: datetime | None = Field(
        None, description="When the files of a replaced load were deleted to free space."
    )

    @property
    def current(self) -> bool:
        return self.superseded_by is None


class Manifest(BaseModel):
    loads: list[LoadRecord] = Field(default_factory=list)

    @classmethod
    def read(cls, e: Engagement) -> Manifest:
        if not e.manifest_path.exists():
            return cls()
        return cls.model_validate_json(e.manifest_path.read_text(encoding="utf-8"))

    def write(self, e: Engagement) -> None:
        tmp = e.manifest_path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(self.model_dump(mode="json"), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp, e.manifest_path)

    def find_hash(self, report: str, as_on_date: date, sha256: str) -> LoadRecord | None:
        for r in self.loads:
            if (
                r.current
                and r.report == report
                and r.as_on_date == as_on_date
                and r.sha256 == sha256
            ):
                return r
        return None

    def get(self, load_id: str) -> LoadRecord:
        for r in self.loads:
            if r.load_id == load_id:
                return r
        raise KeyError(load_id)

    def add(self, record: LoadRecord) -> None:
        """Add a load; earlier current loads of the same report and date are superseded."""
        for r in self.loads:
            if r.current and r.report == record.report and r.as_on_date == record.as_on_date:
                r.superseded_by = record.load_id
        self.loads.append(record)

    def replace(self, record: LoadRecord) -> None:
        for i, r in enumerate(self.loads):
            if r.load_id == record.load_id:
                self.loads[i] = record
                return
        raise KeyError(record.load_id)

    def find_same_file(self, report: str, sha256: str) -> LoadRecord | None:
        """A current load of these bytes, whatever its as-on date."""
        return next((r for r in self.kept_loads(report) if r.sha256 == sha256), None)

    def kept_loads(self, report: str | None = None) -> list[LoadRecord]:
        """Every load not replaced by a later one, used or left out."""
        return [r for r in self.loads if r.current and (report is None or r.report == report)]

    def current_loads(self, report: str | None = None) -> list[LoadRecord]:
        """The loads the tests and outputs use: kept and not left out by the auditor."""
        return [r for r in self.kept_loads(report) if r.included]
