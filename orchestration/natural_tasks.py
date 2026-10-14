"""Narrow deterministic parsing for non-executing natural task queries."""
from __future__ import annotations

import re

_STATUS = re.compile(r"^(?:what is )?(?:the )?status of (?:task )?(task_[a-z0-9_]+)\??$", re.IGNORECASE)
_CREATE = re.compile(r"^create a task to\s+(.+)$", re.IGNORECASE)
_CANCEL = re.compile(r"^cancel (?:my )?task\s+(task_[a-z0-9_]+)\.?$", re.IGNORECASE)


def parse_task_query(text: str) -> tuple[str, str]:
    normalized = " ".join(str(text or "").split())
    if normalized.casefold() in {"show my tasks", "list my tasks", "show tasks"}:
        return "LIST", ""
    match = _STATUS.fullmatch(normalized)
    if match:
        return "STATUS", match.group(1)
    match = _CREATE.fullmatch(normalized)
    if match and match.group(1).strip():
        return "CREATE", match.group(1).strip()[:500]
    match = _CANCEL.fullmatch(normalized)
    if match:
        return "CANCEL", match.group(1)
    return "", ""
