"""Deterministic, deliberately small natural-reminder parsing.

This module never performs storage or authorization.  Its output is suitable
only for the authenticated private conversation route, which supplies the
owner's already-saved timezone and calls the existing reminder repository.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_TOMORROW = re.compile(
    r"^(?:remind me|create a reminder)\s+tomorrow\s+at\s+"
    r"(?P<hour>1[0-2]|0?[1-9])(?::(?P<minute>[0-5]\d))?\s*(?P<ampm>am|pm)\s+to\s+(?P<title>.+)$",
    re.IGNORECASE,
)
_ON_DATE = re.compile(
    r"^(?:remind me|create a reminder)\s+on\s+(?P<date>\d{4}-\d{2}-\d{2})\s+at\s+"
    r"(?P<hour>1[0-2]|0?[1-9])(?::(?P<minute>[0-5]\d))?\s*(?P<ampm>am|pm)\s+to\s+(?P<title>.+)$",
    re.IGNORECASE,
)
_ACTION = re.compile(r"^(complete|cancel) (?:my )?reminder\s+(rem_[a-f0-9]+)\.?$", re.IGNORECASE)


@dataclass(frozen=True)
class NaturalReminder:
    title: str
    due_at_iso: str
    timezone_name: str


def parse_tomorrow_reminder(text: str, timezone_name: str, *, now: datetime | None = None) -> tuple[NaturalReminder | None, str]:
    """Parse the supported unambiguous phrase, without guessing a timezone."""
    zone_name = str(timezone_name or "").strip()
    if not zone_name:
        return None, "TIMEZONE_REQUIRED"
    try:
        zone = ZoneInfo(zone_name)
    except ZoneInfoNotFoundError:
        return None, "INVALID_TIMEZONE"
    match = _TOMORROW.fullmatch(" ".join(str(text or "").split()))
    if not match:
        return None, "UNSUPPORTED_OR_AMBIGUOUS"
    title = " ".join(match.group("title").split())[:280]
    if not title:
        return None, "TITLE_REQUIRED"
    hour = int(match.group("hour"))
    if match.group("ampm").casefold() == "pm" and hour != 12:
        hour += 12
    elif match.group("ampm").casefold() == "am" and hour == 12:
        hour = 0
    minute = int(match.group("minute") or "0")
    local_now = (now or datetime.now(zone)).astimezone(zone)
    due = (local_now + timedelta(days=1)).replace(hour=hour, minute=minute, second=0, microsecond=0)
    return NaturalReminder(title, due.isoformat(), zone_name), "OK"


def parse_scheduled_reminder(text: str, timezone_name: str, *, now: datetime | None = None) -> tuple[NaturalReminder | None, str]:
    """Parse one of the deliberately unambiguous, owner-timezone forms."""
    zone_name = str(timezone_name or "").strip()
    if not zone_name:
        return None, "TIMEZONE_REQUIRED"
    try:
        zone = ZoneInfo(zone_name)
    except ZoneInfoNotFoundError:
        return None, "INVALID_TIMEZONE"
    clean = " ".join(str(text or "").split())
    match = _ON_DATE.fullmatch(clean)
    if match is None:
        return parse_tomorrow_reminder(clean, zone_name, now=now)
    title = " ".join(match.group("title").split())[:280]
    if not title:
        return None, "TITLE_REQUIRED"
    try:
        local_date = datetime.strptime(match.group("date"), "%Y-%m-%d").date()
    except ValueError:
        return None, "INVALID_DATE"
    hour = int(match.group("hour"))
    if match.group("ampm").casefold() == "pm" and hour != 12:
        hour += 12
    elif match.group("ampm").casefold() == "am" and hour == 12:
        hour = 0
    minute = int(match.group("minute") or "0")
    due = datetime(local_date.year, local_date.month, local_date.day, hour, minute, tzinfo=zone)
    local_now = (now or datetime.now(zone)).astimezone(zone)
    if due <= local_now:
        return None, "PAST_DUE"
    return NaturalReminder(title, due.isoformat(), zone_name), "OK"


def parse_reminder_action(text: str) -> tuple[str, str]:
    """Return an explicit-ID mutation only; names and pronouns stay ambiguous."""
    match = _ACTION.fullmatch(" ".join(str(text or "").split()))
    return (match.group(1).upper(), match.group(2)) if match else ("", "")
