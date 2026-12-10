"""UTC timestamp helpers for database columns without timezone metadata."""

from datetime import datetime, timezone
from typing import Optional


def utc_now_naive() -> datetime:
    """Return the current UTC time in the format expected by TIMESTAMP columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def as_utc_naive(value: Optional[datetime]) -> Optional[datetime]:
    """Normalize aware datetimes to UTC while preserving existing naive values."""
    if value is None or value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)
