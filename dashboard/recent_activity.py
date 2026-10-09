"""V14.11 -- Recent Activity: a read-only, deduplicated, evidence-backed projection over existing
canonical records (task history, episodic memory, proactive approvals). Never a second source of
truth: every field here is read straight from an existing store, never computed, estimated, or
fabricated. Current Work (core/v14/work_context.py) is a completely separate concept and is never
consulted or represented here -- Work Context evidence is never treated as proof an action executed.

Single-owner caveat, inherited from the underlying stores (documented, not hidden): core.task_engine's
Task and the episodic_memory table have no owner_id column at all (same as their existing dashboard
routes /api/tasks and /api/memory/episodes) -- this projection cannot add owner isolation to data that
was never partitioned by owner in the first place. Only the proactive-approvals source is genuinely
owner-scoped at the SQL layer. The route this module feeds is still gated by the normal authenticated
session boundary like every other dashboard API; the caveat is about the underlying tables, not about
whether a request needs a session.
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional

from orchestration.conversation.context import exclude_sensitive_text

TITLE_MAX_CHARS = 90
DEDUPE_WINDOW_SECONDS = 10.0
DEFAULT_LIMIT = 10
MAX_LIMIT = 30
RAW_FETCH_LIMIT = 20

_TASK_STATUS_LABELS = {
    "COMPLETED": "Completed",
    "PARTIAL_SUCCESS": "Partially completed",
    "FAILED": "Failed",
    "CANCELLED": "Cancelled",
    "RECOVERY_REQUIRED": "Needs recovery",
}

_APPROVAL_STATUS_LABELS = {
    "PENDING": "Pending approval",
    "APPROVED": "Approved",
    "REJECTED": "Rejected",
    "REVOKED": "Revoked",
    "EXPIRED": "Expired",
    "CANCELLED": "Cancelled",
}


def _truncate(text: str, limit: int = TITLE_MAX_CHARS) -> str:
    text = str(text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _normalize_goal(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def _redact_if_sensitive(text: str) -> str:
    """V14.14: replaces a non-empty value with a visible placeholder if it matches the existing,
    already-tested keyword/pattern gate in orchestration/conversation/context.py
    (exclude_sensitive_text -- the same gate already used for conversation-context assembly, not a
    new redaction mechanism). Keyword/pattern-PROXIMITY, not a secret-VALUE-shape detector --
    documented limitation, not assumed complete. Blank text is left blank (exclude_sensitive_text()
    also treats blank as "excluded," but an empty field should not read as "[REDACTED]"). Callers
    must apply this only to display text (e.g. "title") -- _normalize_goal() dedup matching must
    always run on the original, pre-redaction goal, or two different sensitive goals would both
    normalize to the same placeholder and incorrectly collide as duplicates."""
    cleaned = str(text or "")
    if cleaned.strip() and exclude_sensitive_text(cleaned):
        return "[REDACTED]"
    return cleaned


def _task_items(history_dicts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Only a TERMINAL-status task is ever shown here. core.task_engine.TaskEngine.create_task()
    inserts a task into history immediately on creation (status=CREATED) and mutates the SAME
    object in place as it runs -- get_history_dicts() therefore also contains the current, still-
    active task (already shown separately by the existing Active Task card). Filtering to only the
    known terminal statuses is load-bearing, not cosmetic: without it this would duplicate the
    Active Task card and could show a stale mid-transition status."""
    out = []
    for t in history_dicts or ():
        label = _TASK_STATUS_LABELS.get(str(t.get("status") or ""))
        if not label:
            continue
        goal = str(t.get("goal") or "").strip()
        if not goal:
            continue
        # start_time is a real time.time() float. created_at/updated_at are deliberately NOT used:
        # they are formatted "%H:%M:%S" with no date component (core/task_engine.py Task dataclass)
        # and cannot be converted back into a genuine absolute timestamp without guessing the date.
        try:
            ts = float(t.get("start_time"))
        except (TypeError, ValueError):
            continue
        out.append({
            "id": f"task:{t.get('task_id') or ''}",
            "category": "task",
            "status": label,
            "title": _truncate(_redact_if_sensitive(goal)),
            "timestamp": ts,
            "source": "task_engine",
            "_goal_norm": _normalize_goal(goal),
        })
    return out


def _approval_items(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    now = time.time()
    for a in rows or ():
        try:
            ts = float(a.get("created_at"))
        except (TypeError, ValueError):
            continue  # no genuine creation timestamp on this row -- never invent one
        status = str(a.get("status") or "")
        if status == "PENDING":
            # A PENDING row whose own valid_until has already passed is stale -- the background
            # expiry sweep (proactive/store.py expire_pending_asks) may not have run yet. This
            # relabels from the record's OWN field; it never guesses or fabricates expiry.
            valid_until = a.get("valid_until")
            try:
                if valid_until is not None and float(valid_until) <= now:
                    status = "EXPIRED"
            except (TypeError, ValueError):
                pass
        label = _APPROVAL_STATUS_LABELS.get(status) or (status.title() if status else "Unknown")
        action = str(a.get("action_type") or "action").strip()
        risk = str(a.get("risk_class") or "").strip()
        title = f"{action} ({risk})" if risk else action
        out.append({
            "id": f"approval:{a.get('approval_id') or ''}",
            "category": "approval",
            "status": label,
            "title": _truncate(title),
            "timestamp": ts,
            "source": "proactive_approval",
        })
    return out


def _parse_iso_timestamp(value: Any) -> Optional[float]:
    if not value:
        return None
    try:
        import datetime
        return datetime.datetime.fromisoformat(str(value)).timestamp()
    except Exception:
        return None


def _episode_items(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for e in rows or ():
        goal = str(e.get("goal") or "").strip()
        if not goal:
            continue
        ts = _parse_iso_timestamp(e.get("timestamp"))
        if ts is None:
            continue
        out.append({
            "id": f"episode:{e.get('id') or ''}",
            "category": "episode",
            "status": "Completed" if e.get("success") else "Failed",
            "title": _truncate(_redact_if_sensitive(goal)),
            "timestamp": ts,
            "source": "episodic_memory",
            "_goal_norm": _normalize_goal(goal),
        })
    return out


def _dedupe_tasks_and_episodes(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """If a task and an episode share the same normalized goal text within DEDUPE_WINDOW_SECONDS,
    they are very likely the same real action recorded by two subsystems -- keep the task entry
    (richer, more precise status: COMPLETED/FAILED/CANCELLED/PARTIAL_SUCCESS/RECOVERY_REQUIRED vs.
    the episode's plain success/failure bool) and drop the episode. Deliberately conservative: a
    goal that merely looks similar but falls outside the time window is treated as a separate, real,
    repeated action and is never silently merged away."""
    tasks = [it for it in items if it["category"] == "task"]
    dropped_episode_ids = set()
    for ep in (it for it in items if it["category"] == "episode"):
        match = next((t for t in tasks if t.get("_goal_norm") == ep.get("_goal_norm")
                     and abs(t["timestamp"] - ep["timestamp"]) <= DEDUPE_WINDOW_SECONDS), None)
        if match:
            dropped_episode_ids.add(ep["id"])
    return [it for it in items if it["id"] not in dropped_episode_ids]


def build_recent_activity(owner_id: str, limit: int = DEFAULT_LIMIT) -> Dict[str, Any]:
    """Fetches from each canonical store defensively -- one failing source must never break the
    others (a try/except per source, reported honestly in `sources`, never silently merged into a
    generic empty result). Read-only throughout: no task/approval/execution mutation of any kind."""
    limit = max(0, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))
    sources_status: Dict[str, str] = {}
    all_items: List[Dict[str, Any]] = []

    try:
        from core.task_engine import task_engine
        history = task_engine.get_history_dicts(limit=RAW_FETCH_LIMIT)
        all_items.extend(_task_items(history))
        sources_status["tasks"] = "ok"
    except Exception:
        sources_status["tasks"] = "unavailable"

    try:
        from proactive.config import is_ask_enabled
        if is_ask_enabled():
            from proactive.store import proactive_store
            rows = proactive_store.list_recent_approvals_for_activity(owner_id, limit=RAW_FETCH_LIMIT)
            all_items.extend(_approval_items(rows))
            sources_status["approvals"] = "ok"
        else:
            sources_status["approvals"] = "disabled"
    except Exception:
        sources_status["approvals"] = "unavailable"

    try:
        from database.postgres_db import postgres_manager
        if postgres_manager.is_connected():
            rows = postgres_manager.get_recent_episodes(limit=RAW_FETCH_LIMIT)
            all_items.extend(_episode_items(rows))
            sources_status["episodes"] = "ok"
        else:
            sources_status["episodes"] = "unavailable"
    except Exception:
        sources_status["episodes"] = "unavailable"

    all_items = _dedupe_tasks_and_episodes(all_items)
    all_items.sort(key=lambda it: it["timestamp"], reverse=True)
    for it in all_items:
        it.pop("_goal_norm", None)
    return {"items": all_items[:limit], "sources": sources_status}
