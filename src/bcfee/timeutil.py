"""Times are stored in UTC (no offset) and shown in India Standard Time."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), "IST")


def ist_text(ts: str | datetime | None, seconds: bool = False) -> str:
    """'2026-12-18 16:40 IST' for a stored UTC time ('2026-12-18T11:10:00'); '' if blank."""
    if ts in (None, ""):
        return ""
    try:
        dt = ts if isinstance(ts, datetime) else datetime.fromisoformat(str(ts))
    except ValueError:
        return str(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(IST).strftime("%Y-%m-%d %H:%M" + (":%S" if seconds else "")) + " IST"
