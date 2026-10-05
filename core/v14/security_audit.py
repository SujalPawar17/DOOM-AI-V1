"""V14.1 security audit trail: bounded, in-process, secret-free.

Records allow/deny decisions at the security boundary (HTTP routes, legacy tool
quarantine, legacy approvals). Field names that look like credentials are dropped and
values are truncated, so cookies, CSRF tokens, passwords and command text never reach
the trail or the log. The V8 audit recorder is not reused because its event/reason codes
are frozen V8 enums.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections import deque
from typing import Any, Deque, Dict, List

MAX_EVENTS = 512
MAX_VALUE_CHARS = 120
_SECRET_FIELD = re.compile(r"pass|secret|token|cookie|csrf|session|auth|key|command|content|body", re.I)

_LOCK = threading.Lock()
_EVENTS: Deque[Dict[str, Any]] = deque(maxlen=MAX_EVENTS)
_LOG = logging.getLogger("doom.security")


def _clean(fields: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, value in fields.items():
        if _SECRET_FIELD.search(str(key)):
            continue
        if isinstance(value, (bool, int, float)) or value is None:
            out[str(key)] = value
        else:
            out[str(key)] = str(value)[:MAX_VALUE_CHARS]
    return out


def record(event: str, decision: str, reason: str = "", **fields: Any) -> Dict[str, Any]:
    """Record one security decision (decision: ALLOW | DENY). Never raises."""
    entry = {"ts": round(time.time(), 3), "event": str(event)[:48], "decision": str(decision)[:8],
             "reason": str(reason)[:48], **_clean(fields)}
    try:
        with _LOCK:
            _EVENTS.append(entry)
        _LOG.info(json.dumps(entry, sort_keys=True))
    except Exception:
        pass
    return entry


def recent(limit: int = MAX_EVENTS) -> List[Dict[str, Any]]:
    with _LOCK:
        return list(_EVENTS)[-max(0, limit):]


def clear_for_tests() -> None:
    with _LOCK:
        _EVENTS.clear()
