"""Time helpers: UTC storage format and parsing of the `--at` option."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

UTC = timezone.utc
_DB_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_RELATIVE_RE = re.compile(r"^\+(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?$")


def utc_now() -> datetime:
    return datetime.now(UTC)


def to_db(dt: datetime) -> str:
    """Serialise an aware datetime as a fixed-width UTC string (sorts correctly as text)."""
    if dt.tzinfo is None:
        raise ValueError("refusing to store a naive datetime")
    return dt.astimezone(UTC).strftime(_DB_FORMAT)


def from_db(value: str | None) -> datetime | None:
    if value is None:
        return None
    return datetime.strptime(value, _DB_FORMAT).replace(tzinfo=UTC)


def format_local(dt: datetime | None) -> str:
    return dt.astimezone().strftime("%Y-%m-%d %H:%M") if dt else "-"


def parse_when(value: str, now: datetime | None = None) -> datetime:
    """Parse `--at`: a relative offset (+2h, +30m, +1d2h30m) or a local wall-clock time.

    Absolute times without an explicit offset are interpreted in this machine's
    local timezone. Returns an aware UTC datetime. Absolute times in the past
    are rejected.
    """
    now = now or utc_now()
    raw = value.strip()

    match = _RELATIVE_RE.match(raw.lower())
    if match and any(match.groups()):
        days, hours, minutes = (int(g) if g else 0 for g in match.groups())
        return (now + timedelta(days=days, hours=hours, minutes=minutes)).astimezone(UTC)

    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        raise ValueError(
            f"Can't parse --at {value!r}. Use an offset like +2h, +30m or +1d2h30m, "
            "or a local time like '2026-11-27 09:30'."
        ) from None

    if parsed.tzinfo is None:
        parsed = parsed.astimezone()  # naive -> this machine's local timezone
    parsed = parsed.astimezone(UTC)
    if parsed <= now:
        raise ValueError(f"--at {value!r} is in the past ({format_local(parsed)} local).")
    return parsed
