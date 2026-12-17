"""Intake: load client reports, detect the report, map headers to standard, type to Silver.

Main entry points: :func:`ingest_file` and :func:`restandardise`.
"""

from bcfee.intake.detect import Detection, DetectionError, detect_report
from bcfee.intake.mapping import map_headers
from bcfee.intake.pipeline import ingest_file, pii_key_from_env, restandardise
from bcfee.intake.readers import RawTable, UnsupportedFileError, read_file
from bcfee.intake.standardise import PiiKeyMissing, make_token

__all__ = [
    "Detection",
    "DetectionError",
    "PiiKeyMissing",
    "RawTable",
    "UnsupportedFileError",
    "detect_report",
    "ingest_file",
    "make_token",
    "map_headers",
    "pii_key_from_env",
    "read_file",
    "restandardise",
]
