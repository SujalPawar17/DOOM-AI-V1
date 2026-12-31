"""
DOOM V17.0 — Advanced Reasoning & Decision Intelligence: context builder.

Builds ReasoningContext from V15/V16/V16.1 sources with owner isolation.
V18.2.0: goal progress & dependency intelligence, priority intelligence,
proactive insights, dependency/blocked analysis, goal completion tracking.
V18.2.1: proactive insight lifecycle, deduplication and V15 insight mapping.
V18.2.2: feedback-driven personalization, bounded adaptive priority,
preference learning, execution-outcome learning, transparency & corrections.
"""

from __future__ import annotations

import copy
import re
import time
import uuid
from dataclasses import asdict, is_dataclass
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from core.v15.models import (
    PersonalProfile, PersonalGoal, PersonalProject, PersonalTask,
    PersonalDecision, PersonalDate, ProactiveInsight,
    EvidenceSource, ItemStatus, ItemPriority, GoalType, TaskSource,
    DateType, DecisionStatus, InsightType, InsightCategory, InsightSeverity,
    InsightStatus, _now,
)
from core.v15.store import personal_store as v15_store
from core.v15.intelligence import PersonalIntelligenceEngine
from core.v16.models import (
    MemoryRecord, MemoryType, LearnedPreference, BehavioralPattern,
    UserCorrection, ExecutionLesson, MemoryFeedback, _now as _v16_now,
)
from core.v16.store import get_v16_store
from core.v16.adaptive_learning import (
    PatternDetectionEngine,
    BehavioralPattern as V16BehavioralPattern,
    PreferenceLearningEngine as V161PreferenceLearningEngine,
    FeedbackEngine,
    ExecutionLessonEngine,
    DecayValidationEngine,
)
from core.v17.models import ReasoningContext, ReasoningMode

# ============================================================================
# V18.2.2 Constants
# ============================================================================

RECOMMENDATION_FEEDBACK_TYPES = (
    "ACCEPTED",
    "REJECTED",
    "MODIFIED",
    "IGNORED",
    "CONFIRMED_USEFUL",
    "VERIFIED_SUCCESSFUL",
    "RESOLVED_WITHOUT_ACTION",
)

_RECOMMENDATION_FEEDBACK_ALIASES = {
    "ACCEPT": "ACCEPTED",
    "ACK": "ACCEPTED",
    "ACKNOWLEDGED": "ACCEPTED",
    "ACKNOWLEDGE": "ACCEPTED",
    "REJECT": "REJECTED",
    "DISMISS": "REJECTED",
    "DISMISSED": "REJECTED",
    "MODIFY": "MODIFIED",
    "EDITED": "MODIFIED",
    "EDIT": "MODIFIED",
    "CHANGED": "MODIFIED",
    "IGNORE": "IGNORED",
    "SKIP": "IGNORED",
    "SKIPPED": "IGNORED",
    "CONFIRM": "CONFIRMED_USEFUL",
    "CONFIRMED": "CONFIRMED_USEFUL",
    "USEFUL": "CONFIRMED_USEFUL",
    "VERIFIED": "VERIFIED_SUCCESSFUL",
    "VERIFIED_SUCCESS": "VERIFIED_SUCCESSFUL",
    "SUCCESSFUL": "VERIFIED_SUCCESSFUL",
    "SUCCEEDED": "VERIFIED_SUCCESSFUL",
    "RESOLVE": "RESOLVED_WITHOUT_ACTION",
    "RESOLVED": "RESOLVED_WITHOUT_ACTION",
    "COMPLETED_WITHOUT_ACTION": "RESOLVED_WITHOUT_ACTION",
}

_FEEDBACK_COUNTERS = {
    "ACCEPTED": "accept_count",
    "REJECTED": "reject_count",
    "MODIFIED": "modify_count",
    "IGNORED": "ignore_count",
    "CONFIRMED_USEFUL": "confirm_count",
    "VERIFIED_SUCCESSFUL": "verify_count",
    "RESOLVED_WITHOUT_ACTION": "resolved_count",
}

_ADAPTIVE_SIGNAL_WEIGHTS = {
    "accepted": 0.10,
    "rejected": -0.12,
    "modified": -0.04,
    "ignored": -0.05,
    "confirmed": 0.15,
    "verified": 0.15,
    "explicit": 0.10,
    "correction": 0.0,
}
_ADAPTIVE_MAX_ADJUSTMENT = 0.15
_ADAPTIVE_MIN_OBSERVATIONS = 2
_MIN_PREFERENCE_CONFIDENCE = 0.5

# V18.2.2: deterministic confidence/status thresholds for inferred preferences.
_CONFIDENCE_BASE = 0.4
_CONFIDENCE_STEP = 0.15
_CONFIDENCE_MIN = 0.1
_CONFIDENCE_MAX = 0.95
_REPEATED_MIN_OBSERVATIONS = 3
_REPEATED_MIN_CONFIDENCE = 0.6
_CONFIRMED_MIN_OBSERVATIONS = 4
_CONFIRMED_MIN_CONFIDENCE = 0.8
_CONFLICT_CONFIDENCE_PENALTY = 0.15

_SIGNAL_POLARITY = {
    "accepted": 1,
    "confirmed": 1,
    "verified": 1,
    "explicit": 1,
    "rejected": -1,
    "modified": -1,
    "ignored": -1,
    "correction": 0,
}

_PREFERENCE_TTL_DAYS = {
    "OBSERVED": 30,
    "REPEATED": 90,
    "CONFIRMED": 365,
    "EXPLICIT": 365,
    "SUPERSEDED": 30,
    "ARCHIVED": 90,
    "STALE": 14,
    "REJECTED": 7,
}
# V18.2.2: contextual preference TTLs (days). Explicit preferences are exempt.
_CONTEXTUAL_TTL_DAYS = {
    "SESSION": 1,
    "GOAL": 14,
    "PROJECT": 30,
}
_ACTIVE_PREFERENCE_STATUSES = {"OBSERVED", "REPEATED", "CONFIRMED", "EXPLICIT"}
_INACTIVE_PREFERENCE_STATUSES = {
    "SUPERSEDED", "ARCHIVED", "EXPIRED", "STALE", "REJECTED", "DELETED",
}
_SUPPRESSED_INSIGHT_STATUSES = {"DISMISSED", "RESOLVED", "EXPIRED"}

_INSIGHT_SIGNAL_HINTS = {
    ("TASK_BLOCKED", "accepted"): "prioritize blocked tasks and remove blockers",
    ("TASK_BLOCKED", "rejected"): "do not automatically prioritize blocked goals",
    ("TASK_BLOCKED", "modified"): "adjust how blocked-goal recommendations are prioritized",
    ("TASK_BLOCKED", "ignored"): "do not repeat ignored blocked-goal recommendations",
    ("TASK_BLOCKED", "confirmed"): "confirm surfacing blocked task follow-ups",
    ("TASK_BLOCKED", "verified"): "verified blocker review as useful guidance",
    ("GOAL_NO_NEXT_ACTION", "accepted"): "suggest concrete next actions for goals",
    ("GOAL_NO_NEXT_ACTION", "rejected"): "avoid unsolicited goal next-action suggestions",
    ("GOAL_NO_NEXT_ACTION", "modified"): "adjust goal next-action suggestion style",
    ("GOAL_NO_NEXT_ACTION", "ignored"): "do not repeat ignored goal next-action suggestions",
    ("GOAL_NO_NEXT_ACTION", "confirmed"): "confirm concrete next-action suggestions",
    ("GOAL_NO_NEXT_ACTION", "verified"): "verified next-action guidance as useful",
    ("PRIORITY_REVIEW", "accepted"): "surface priority review recommendations",
    ("PRIORITY_REVIEW", "rejected"): "reduce priority review recommendations",
    ("PRIORITY_REVIEW", "modified"): "adjust priority review recommendation cadence",
    ("PRIORITY_REVIEW", "ignored"): "do not repeat ignored priority review recommendations",
    ("PRIORITY_REVIEW", "confirmed"): "confirm periodic priority reviews",
    ("PRIORITY_REVIEW", "verified"): "verified priority review guidance as useful",
    ("COMMITMENT_CONFLICT", "accepted"): "highlight commitment conflicts",
    ("COMMITMENT_CONFLICT", "rejected"): "do not emphasize commitment conflict warnings",
    ("COMMITMENT_CONFLICT", "modified"): "adjust commitment conflict recommendations",
    ("COMMITMENT_CONFLICT", "ignored"): "do not repeat ignored commitment conflict warnings",
    ("COMMITMENT_CONFLICT", "confirmed"): "confirm commitment conflict warnings",
    ("COMMITMENT_CONFLICT", "verified"): "verified commitment conflict guidance as useful",
    ("DEADLINE_APPROACHING", "accepted"): "surface approaching deadline reminders",
    ("DEADLINE_APPROACHING", "rejected"): "reduce approaching deadline reminders",
    ("DEADLINE_APPROACHING", "modified"): "adjust approaching deadline reminder timing",
    ("DEADLINE_APPROACHING", "ignored"): "do not repeat ignored deadline reminders",
    ("DEADLINE_APPROACHING", "confirmed"): "confirm deadline reminders",
    ("DEADLINE_APPROACHING", "verified"): "verified deadline reminder as useful",
    ("PROJECT_STALE", "accepted"): "surface stalled project reviews",
    ("PROJECT_STALE", "rejected"): "reduce stalled project reviews",
    ("PROJECT_STALE", "modified"): "adjust stalled project review style",
    ("PROJECT_STALE", "ignored"): "do not repeat ignored stalled project reviews",
    ("PROJECT_STALE", "confirmed"): "confirm stalled project reviews",
    ("PROJECT_STALE", "verified"): "verified stalled project review as useful",
}

_SEVERITY_RANK = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}


# ============================================================================
# Helpers
# ============================================================================

def _enum_value(value: Any) -> Any:
    return value.value if isinstance(value, Enum) else value


def _field(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _to_plain(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        return _to_plain(asdict(value))
    if isinstance(value, dict):
        return {str(k): _to_plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_to_plain(v) for v in value]
    return value


def _parse_ts(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except (ValueError, TypeError):
        pass
    try:
        from datetime import datetime
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except Exception:
        pass
    try:
        return time.mktime(time.strptime(text[:10], "%Y-%m-%d"))
    except Exception:
        return None


def _days_until(value: Any) -> Optional[int]:
    ts = _parse_ts(value)
    if ts is None:
        return None
    return int((ts - time.time()) // 86400)


def _priority_base_score(priority: Any) -> float:
    value = str(_enum_value(priority) or "MEDIUM").upper()
    return {
        "LOW": 1.0,
        "MEDIUM": 2.0,
        "HIGH": 3.0,
        "CRITICAL": 4.0,
    }.get(value, 2.0)


def _deadline_bonus(days_until: Optional[int]) -> float:
    if days_until is None:
        return 0.0
    if days_until <= 0:
        return 2.5
    if days_until <= 1:
        return 2.0
    if days_until <= 3:
        return 1.5
    if days_until <= 7:
        return 1.0
    if days_until <= 14:
        return 0.5
    if days_until <= 30:
        return 0.25
    return 0.0


def _urgency_label(days_until: Optional[int], priority: Any = None) -> str:
    if days_until is None:
        return "normal"
    if days_until <= 1:
        return "critical"
    if days_until <= 3:
        return "high"
    if days_until <= 7:
        return "medium"
    return "normal"


def _canonical_feedback_type(feedback_type: Any) -> Optional[str]:
    raw = str(feedback_type or "").strip().upper().replace("-", "_").replace(" ", "_")
    if not raw:
        return None
    if raw in RECOMMENDATION_FEEDBACK_TYPES:
        return raw
    return _RECOMMENDATION_FEEDBACK_ALIASES.get(raw)


def _empty_effectiveness() -> Dict[str, Any]:
    return {
        "accept_count": 0,
        "reject_count": 0,
        "modify_count": 0,
        "ignore_count": 0,
        "confirm_count": 0,
        "verify_count": 0,
        "resolved_count": 0,
        "dismissal_count": 0,
        "event_log": [],
        "last_recorded": None,
    }


def _normalize_effectiveness(raw: Any) -> Dict[str, Any]:
    base = _empty_effectiveness()
    if isinstance(raw, dict):
        for key in base:
            if key == "event_log":
                events = raw.get("event_log", [])
                base["event_log"] = list(events)[-50:] if isinstance(events, list) else []
            elif key == "last_recorded":
                base["last_recorded"] = raw.get("last_recorded")
            else:
                try:
                    base[key] = int(raw.get(key, 0) or 0)
                except (TypeError, ValueError):
                    base[key] = 0
    return base


_SENSITIVE_TEXT_PATTERNS = (
    re.compile(r"(?i)\bauthorization\b\s*[:=]\s*(?:bearer\s+)?\S+"),
    re.compile(r"(?i)\bbearer\s+\S+"),
    re.compile(
        r"(?i)\b(?:password|passwd|pwd|api[_-]?key|secret|token|access[_-]?token|"
        r"refresh[_-]?token|cookie|csrf[_-]?token|session[_-]?id)\b\s*[:=]\s*\S+"
    ),
)


def _sanitize_personalization_text(value: Any, max_chars: int = 500) -> str:
    """Redact secret-like assignments and bound free text for persistence/display."""
    text = " ".join(str(value or "").split())
    for pattern in _SENSITIVE_TEXT_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    if max_chars and len(text) > max_chars:
        keep = max(0, int(max_chars) - 3)
        text = text[:keep].rstrip() + "..."
    return text


def _compute_preference_confidence(observations: int, penalty: float = 0.0) -> float:
    try:
        count = max(1, int(observations or 1))
    except (TypeError, ValueError):
        count = 1
    try:
        extra_penalty = max(0.0, float(penalty or 0.0))
    except (TypeError, ValueError):
        extra_penalty = 0.0
    confidence = _CONFIDENCE_BASE + _CONFIDENCE_STEP * (count - 1) - extra_penalty
    return round(max(_CONFIDENCE_MIN, min(_CONFIDENCE_MAX, confidence)), 4)


def _preference_status_for(
    observations: int,
    confidence: float,
    explicit: bool = False,
) -> str:
    if explicit:
        return "EXPLICIT"
    if (
        observations >= _CONFIRMED_MIN_OBSERVATIONS
        and confidence >= _CONFIRMED_MIN_CONFIDENCE
    ):
        return "CONFIRMED"
    if (
        observations >= _REPEATED_MIN_OBSERVATIONS
        and confidence >= _REPEATED_MIN_CONFIDENCE
    ):
        return "REPEATED"
    return "OBSERVED"


def _is_explicit_preference_record(pref: Dict[str, Any]) -> bool:
    if bool(pref.get("explicit_confirmation", False)):
        return True
    if str(pref.get("status") or "").upper() == "EXPLICIT":
        return True
    provenance = str(pref.get("provenance") or "").upper()
    return provenance in ("CORRECTION", "OWNER_EXPLICIT", "EXPLICIT_USER")


def _preference_polarity(pref: Dict[str, Any], signal: Optional[str] = None) -> int:
    if signal is not None:
        return int(_SIGNAL_POLARITY.get(str(signal or "").lower(), 0))
    meta = pref.get("metadata") if isinstance(pref.get("metadata"), dict) else {}
    polarity = meta.get("polarity")
    if isinstance(polarity, (int, float)) and polarity != 0:
        return 1 if polarity > 0 else -1
    signals = meta.get("signals") if isinstance(meta.get("signals"), list) else []
    for entry in reversed(signals):
        if isinstance(entry, dict):
            entry_signal = entry.get("signal")
            if entry_signal in _SIGNAL_POLARITY:
                return int(_SIGNAL_POLARITY[entry_signal])
            entry_polarity = entry.get("polarity")
            if isinstance(entry_polarity, (int, float)) and entry_polarity != 0:
                return 1 if entry_polarity > 0 else -1
        elif entry in _SIGNAL_POLARITY:
            return int(_SIGNAL_POLARITY[entry])
    lc = meta.get("learning_context") if isinstance(meta.get("learning_context"), dict) else {}
    lc_signal = lc.get("signal")
    if lc_signal in _SIGNAL_POLARITY:
        return int(_SIGNAL_POLARITY[lc_signal])
    return 0


def _preference_strength_class(pref: Dict[str, Any]) -> str:
    if _is_explicit_preference_record(pref):
        return "explicit_preference"
    status = str(pref.get("status") or "OBSERVED").upper()
    scope = str(pref.get("context_scope") or "GLOBAL").upper()
    confidence = float(pref.get("confidence", 0.0) or 0.0)
    if scope == "SESSION":
        return "temporary_contextual"
    if status in ("REPEATED", "CONFIRMED") and confidence >= _REPEATED_MIN_CONFIDENCE:
        return "strong_repeated_pattern"
    if scope in ("GOAL", "PROJECT") and status == "OBSERVED":
        return "temporary_contextual"
    return "weak_inference"


def _infer_preference_type(scope: str, status: str) -> str:
    if str(status or "").upper() == "EXPLICIT":
        return "EXPLICIT"
    if str(scope or "").upper() in ("GOAL", "PROJECT", "SESSION"):
        return "CONTEXTUAL"
    if str(status or "").upper() in ("REPEATED", "CONFIRMED"):
        return "BEHAVIORAL"
    return "INFERRED"


def _as_dict(obj: Any) -> Dict[str, Any]:
    return _to_plain(obj)


# Backward-compatible public helper (previous module exposed as_dict).
as_dict = _as_dict


# ============================================================================
# ContextBuilder
# ============================================================================

class ContextBuilder:
    """
    Builds a ReasoningContext by gathering data from V15 Personal Intelligence,
    V16 Advanced Memory Intelligence, and V16.1 Adaptive Learning engines.

    All data is owner-isolated. No cross-owner data is ever included.
    """

    def __init__(self, owner_id: str) -> None:
        self.owner_id = owner_id
        self.v15_store = v15_store
        self.v16_store = get_v16_store()
        self._preference_engine = V161PreferenceLearningEngine(store=self.v16_store)
        self._feedback_engine = FeedbackEngine(store=self.v16_store)
        self._lesson_engine = ExecutionLessonEngine(store=self.v16_store)
        self._decay_engine = DecayValidationEngine(store=self.v16_store)

    # -- Public entry point --

    def build_context(self, mode: str = "STANDARD") -> ReasoningContext:
        """Build and return the full reasoning context as a ReasoningContext instance."""
        mode_enum = self._mode_to_enum(mode)
        ctx_dict = self._collect_all_context(mode_enum)
        v15_ctx = ctx_dict.get("v15", {}) or {}
        v16_ctx = ctx_dict.get("v16", {}) or {}
        v161_ctx = ctx_dict.get("v161", {}) or {}
        return ReasoningContext(
            owner_id=self.owner_id,
            profile=v15_ctx.get("profile"),
            active_goals=v15_ctx.get("active_goals", []),
            active_projects=v15_ctx.get("active_projects", []),
            active_tasks=v15_ctx.get("active_tasks", []),
            upcoming_dates=v15_ctx.get("upcoming_dates", []),
            recent_decisions=v15_ctx.get("recent_decisions", []),
            v16_memories=v16_ctx.get("v16_memories", []),
            learned_preferences=v161_ctx.get("learned_preferences", []),
            behavioral_patterns=v161_ctx.get("behavioral_patterns", []),
            execution_lessons=v161_ctx.get("execution_lessons", []),
            entity_resolutions=v16_ctx.get("entity_resolutions", []),
            cross_session_syntheses=v16_ctx.get("cross_session_syntheses", []),
            facts=v15_ctx.get("facts", []),
            inferences=v15_ctx.get("inferences", []),
            unknowns=v15_ctx.get("unknowns", []),
            goal_progress=ctx_dict.get("v15_goal_progress", v15_ctx.get("goal_progress", {})),
            priority_intelligence=ctx_dict.get(
                "v15_priority_intelligence", v15_ctx.get("priority_intelligence", {})
            ),
            proactive_insights=ctx_dict.get(
                "v15_proactive_insights", v15_ctx.get("proactive_insights", [])
            ),
            conversation_history=None,
            mode=mode_enum,
        )

    def _mode_to_enum(self, mode: str) -> ReasoningMode:
        text = str(_enum_value(mode) or "STANDARD").upper()
        mapping = {
            "FAST": ReasoningMode.FAST,
            "STANDARD": ReasoningMode.STANDARD,
            "DEEP": ReasoningMode.DEEP,
        }
        return mapping.get(text, ReasoningMode.STANDARD)

    def _collect_all_context(self, mode: Any) -> Dict[str, Any]:
        """Collect consolidated context from V15/V16/V16.1 sources."""
        v15_ctx = self._collect_v15_context()
        v16_ctx = self._collect_v16_context()
        v161_ctx = self._collect_v161_context(mode)
        result = {
            "v15": v15_ctx,
            "v16": v16_ctx,
            "v161": v161_ctx,
            "v15_goal_progress": v15_ctx.get("goal_progress", {}),
            "v15_priority_intelligence": v15_ctx.get("priority_intelligence", {}),
            "v15_proactive_insights": v15_ctx.get("proactive_insights", []),
        }
        return result

    # -- V15 Personal Intelligence context --

    def _collect_v15_context(self) -> Dict[str, Any]:
        """Collect context from V15 Personal Intelligence and enrich it."""
        try:
            engine = PersonalIntelligenceEngine(store=self.v15_store)
            personal_ctx = engine.get_context(self.owner_id)
        except Exception:
            personal_ctx = None

        if personal_ctx is None:
            v15_ctx = self._empty_v15_context()
        elif isinstance(personal_ctx, dict):
            v15_ctx = dict(self._empty_v15_context())
            v15_ctx.update(personal_ctx)
        else:
            v15_ctx = {
                "profile": getattr(personal_ctx, "profile", None),
                "active_goals": list(getattr(personal_ctx, "active_goals", []) or []),
                "active_projects": list(getattr(personal_ctx, "active_projects", []) or []),
                "active_tasks": list(getattr(personal_ctx, "active_tasks", []) or []),
                "upcoming_dates": list(getattr(personal_ctx, "upcoming_dates", []) or []),
                "recent_decisions": list(getattr(personal_ctx, "recent_decisions", []) or []),
                "active_insights": list(getattr(personal_ctx, "active_insights", []) or []),
                "facts": list(getattr(personal_ctx, "facts", []) or []),
                "inferences": list(getattr(personal_ctx, "inferences", []) or []),
                "unknowns": list(getattr(personal_ctx, "unknowns", []) or []),
            }

        try:
            goal_progress = self._compute_goal_progress()
        except Exception:
            goal_progress = {}
        try:
            priority_intelligence = self._compute_priority_intelligence(
                goal_progress=goal_progress
            )
        except Exception:
            priority_intelligence = {}
        try:
            proactive_insights = self._compute_proactive_insights(
                goal_progress=goal_progress
            )
        except Exception:
            proactive_insights = []

        v15_ctx["goal_progress"] = goal_progress
        v15_ctx["priority_intelligence"] = priority_intelligence
        v15_ctx["proactive_insights"] = proactive_insights
        return v15_ctx

    def _empty_v15_context(self) -> Dict[str, Any]:
        """Return an empty V15 context structure."""
        return {
            "profile": None,
            "active_goals": [],
            "active_projects": [],
            "active_tasks": [],
            "upcoming_dates": [],
            "recent_decisions": [],
            "active_insights": [],
            "facts": [],
            "inferences": [],
            "unknowns": [],
            "goal_progress": {},
            "priority_intelligence": {},
            "proactive_insights": [],
        }

    # -- V18.2.0/V18.2.2: Goal progress & dependency intelligence --

    def _compute_goal_progress(self) -> Dict[str, Dict[str, Any]]:
        """Compute goal progress from goals and linked tasks/dependencies.

        Accepts both stored dicts and V15 model objects. Never invents
        progress: falls back to the goal's own recorded progress when no
        linked tasks exist.
        """
        goal_progress: Dict[str, Dict[str, Any]] = {}
        try:
            all_goals = self.v15_store.list_goals(self.owner_id) or []
        except Exception:
            return goal_progress
        try:
            all_tasks = self.v15_store.list_tasks(self.owner_id) or []
        except Exception:
            all_tasks = []

        task_by_id: Dict[str, Any] = {}
        for task in all_tasks:
            tid = _field(task, "task_id")
            if tid:
                task_by_id[str(tid)] = task

        def _is_completed(obj: Any) -> bool:
            return str(_enum_value(_field(obj, "status", "ACTIVE")) or "").upper() in (
                "COMPLETED", "DONE", "SUCCESS",
            )

        for goal in all_goals:
            gid = _field(goal, "goal_id")
            if not gid:
                continue
            gid = str(gid)

            raw_progress = _field(goal, "progress", 0.0)
            try:
                raw_progress = float(raw_progress or 0.0)
            except (TypeError, ValueError):
                raw_progress = 0.0
            base_progress_pct = round(raw_progress * 100.0 if raw_progress <= 1.0 else raw_progress, 1)
            base_progress_pct = max(0.0, min(100.0, base_progress_pct))

            related_task_ids = list(_field(goal, "related_task_ids", []) or [])
            related_tasks: List[Any] = []
            for task in all_tasks:
                tid = str(_field(task, "task_id") or "")
                task_goal = _field(task, "goal_id")
                if (task_goal is not None and str(task_goal) == gid) or (tid and tid in related_task_ids):
                    related_tasks.append(task)

            completed_tasks = 0
            blocking_tasks: List[Dict[str, Any]] = []
            dependency_issues: List[Dict[str, Any]] = []

            for task in related_tasks:
                tid = str(_field(task, "task_id") or "")
                status = str(_enum_value(_field(task, "status", "ACTIVE")) or "ACTIVE").upper()
                task_completed = _is_completed(task)
                if task_completed:
                    completed_tasks += 1
                else:
                    task_blocked = status in ("BLOCKED", "DEFERRED", "CANCELLED")
                    if task_blocked:
                        blocking_tasks.append({
                            "task_id": tid,
                            "status": status,
                            "description": _field(task, "description", ""),
                        })
                    unresolved: List[str] = []
                    for dep_id in (_field(task, "dependencies", []) or []):
                        dep_key = str(dep_id)
                        dep = task_by_id.get(dep_key)
                        if dep is None:
                            unresolved.append(dep_key)
                        elif not _is_completed(dep):
                            unresolved.append(dep_key)
                    if unresolved:
                        dependency_issues.append({
                            "task_id": tid,
                            "unresolved_deps": unresolved,
                        })
                        if not task_blocked and tid not in {
                            b["task_id"] for b in blocking_tasks
                        }:
                            blocking_tasks.append({
                                "task_id": tid,
                                "status": status,
                                "description": _field(task, "description", ""),
                                "reason": "unresolved_dependencies",
                            })

            total_tasks = len(related_tasks)
            if total_tasks > 0:
                progress_pct = round((completed_tasks / total_tasks) * 100.0, 1)
            else:
                progress_pct = base_progress_pct

            status = self._goal_status_from_tasks(related_tasks, blocking_tasks, dependency_issues)
            if status == "pending" and base_progress_pct > 0 and status != "no_tasks":
                status = "in_progress"

            blocked_by = list(dict.fromkeys(
                [b.get("task_id") for b in blocking_tasks if b.get("task_id")]
                + [issue.get("task_id") for issue in dependency_issues if issue.get("task_id")]
            ))

            goal_progress[gid] = {
                "goal_id": gid,
                "goal_title": _field(goal, "title", ""),
                "goal_status": str(_enum_value(_field(goal, "status", "ACTIVE")) or "ACTIVE"),
                "progress_pct": progress_pct,
                "status": status,
                "completed_tasks": completed_tasks,
                "total_tasks": total_tasks,
                "blocked_tasks": len(blocking_tasks),
                "blocked_by": blocked_by,
                "blocking_tasks": blocking_tasks,
                "dependency_issues": dependency_issues,
                "base_progress": base_progress_pct,
            }

        return goal_progress

    @staticmethod
    def _goal_status_from_tasks(
        related_tasks: List[Any],
        blocking_tasks: List[Dict[str, Any]],
        dependency_issues: List[Dict[str, Any]],
    ) -> str:
        """Determine goal status from task analysis."""
        if not related_tasks:
            return "no_tasks"
        if blocking_tasks or dependency_issues:
            return "blocked"

        def _completed(task: Any) -> bool:
            return str(_enum_value(_field(task, "status", "ACTIVE")) or "").upper() in (
                "COMPLETED", "DONE", "SUCCESS",
            )

        if all(_completed(task) for task in related_tasks):
            return "achieved"
        if any(_completed(task) for task in related_tasks):
            return "in_progress"
        return "pending"

    # -- V18.2.0/V18.2.2: Priority intelligence --

    def _compute_priority_intelligence(
        self,
        goal_progress: Optional[Dict[str, Dict[str, Any]]] = None,
        proactive_insights: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Dict[str, Any]]:
        """Compute explainable priority intelligence for goals, tasks, projects.

        Deterministic base score (priority + deadline urgency) plus a
        bounded adaptive adjustment from eligible learned preferences.
        Stored records are never mutated.
        """
        priority_intel: Dict[str, Dict[str, Any]] = {}
        if goal_progress is None:
            try:
                goal_progress = self._compute_goal_progress()
            except Exception:
                goal_progress = {}
        try:
            adaptive = self._collect_adaptive_adjustments(goal_progress)
        except Exception:
            adaptive = {}

        def _clamp(value: float, low: float = -_ADAPTIVE_MAX_ADJUSTMENT,
                   high: float = _ADAPTIVE_MAX_ADJUSTMENT) -> float:
            return round(max(low, min(high, value)), 4)

        def _add_entry(
            entity_id: str,
            kind: str,
            title: str,
            priority: Any,
            days_until: Optional[int],
            deadline: Any,
            extra: Dict[str, Any],
            linked_ids: Optional[List[str]] = None,
        ) -> None:
            if not entity_id:
                return
            own = adaptive.get(entity_id) or {}
            total_adj = float(own.get("adjustment", 0.0) or 0.0)
            reasons = list(own.get("reasons", []) or [])
            pref_ids = list(own.get("preference_ids", []) or [])
            for linked in (linked_ids or []):
                if not linked or linked == entity_id:
                    continue
                link_info = adaptive.get(linked)
                if not link_info:
                    continue
                total_adj += float(link_info.get("adjustment", 0.0) or 0.0)
                reasons.extend(link_info.get("reasons", []) or [])
                pref_ids.extend(link_info.get("preference_ids", []) or [])
            total_adj = _clamp(total_adj)
            reasons = list(dict.fromkeys(reasons))
            pref_ids = list(dict.fromkeys(pref_ids))

            base_priority_score = _priority_base_score(priority) + _deadline_bonus(days_until)
            priority_score = round(base_priority_score + total_adj, 4)
            urgency = _urgency_label(days_until, priority)
            priority_value = str(_enum_value(priority) or "MEDIUM").upper()
            rationale_parts = [f"{priority_value.lower()} priority"]
            if days_until is not None:
                if days_until <= 0:
                    rationale_parts.append("deadline due/overdue")
                elif days_until <= 7:
                    rationale_parts.append(f"deadline in {days_until}d")
            for reason in reasons:
                rationale_parts.append(reason)
            if not reasons:
                rationale_parts.append("no adaptive adjustment")

            entry = {
                "id": entity_id,
                "kind": kind,
                "title": title or "",
                "priority": priority_value,
                "base_priority_score": round(base_priority_score, 4),
                "priority_score": priority_score,
                "adaptive_adjustment": total_adj,
                "adaptive_reasons": reasons,
                "adaptive_preference_ids": pref_ids,
                "urgency": urgency,
                "deadline": deadline,
                "days_until": days_until,
                "rationale": " | ".join(rationale_parts),
                "deadline_aware": days_until is not None and days_until <= 7,
            }
            entry.update(extra)
            priority_intel[entity_id] = entry

        # Gather dates for goal deadline awareness
        dates_by_goal: Dict[str, List[Any]] = {}
        try:
            for dt in (self.v15_store.list_dates(self.owner_id) or []):
                if _field(dt, "confirmed", True) is False:
                    continue
                gid = _field(dt, "goal_id")
                if gid:
                    dates_by_goal.setdefault(str(gid), []).append(dt)
        except Exception:
            pass

        # Goals
        try:
            all_goals = self.v15_store.list_goals(self.owner_id) or []
        except Exception:
            all_goals = []
        for goal in all_goals:
            gid = str(_field(goal, "goal_id") or "")
            if not gid:
                continue
            goal_status = str(_enum_value(_field(goal, "status", "ACTIVE")) or "ACTIVE").upper()
            if goal_status != "ACTIVE":
                continue
            days_candidates: List[int] = []
            deadline_value = _field(goal, "target_date")
            target_days = _days_until(deadline_value)
            if target_days is not None:
                days_candidates.append(target_days)
            for dt in dates_by_goal.get(gid, []):
                dt_days = _days_until(_field(dt, "date"))
                if dt_days is not None:
                    days_candidates.append(dt_days)
            days_until = min(days_candidates) if days_candidates else None
            if days_until is None and deadline_value is None:
                for dt in dates_by_goal.get(gid, []):
                    deadline_value = _field(dt, "date")
                    break
            gp = (goal_progress or {}).get(gid, {})
            progress = gp.get("progress_pct")
            if progress is None:
                raw_progress = _field(goal, "progress", 0.0)
                try:
                    raw_progress = float(raw_progress or 0.0)
                    progress = round(raw_progress * 100.0 if raw_progress <= 1.0 else raw_progress, 1)
                except (TypeError, ValueError):
                    progress = 0.0
            goal_type = str(_enum_value(_field(goal, "goal_type", "SHORT_TERM")) or "SHORT_TERM")
            _add_entry(
                entity_id=gid,
                kind="goal",
                title=_field(goal, "title", ""),
                priority=_field(goal, "priority", "MEDIUM"),
                days_until=days_until,
                deadline=deadline_value,
                extra={
                    "goal_type": goal_type,
                    "progress_pct": progress,
                    "goal_progress_status": gp.get("status"),
                    "goal_status": goal_status,
                    "owner_confirmed": bool(_field(goal, "confirmed", True)),
                },
            )

        # Tasks
        try:
            all_tasks = self.v15_store.list_tasks(self.owner_id) or []
        except Exception:
            all_tasks = []
        goal_deadline: Dict[str, Any] = {}
        for gid, data in (goal_progress or {}).items():
            if isinstance(data, dict):
                goal_deadline[gid] = None
        for goal in all_goals:
            gid = str(_field(goal, "goal_id") or "")
            if gid:
                target = _field(goal, "target_date")
                linked_dates = dates_by_goal.get(gid, [])
                if target:
                    goal_deadline[gid] = target
                elif linked_dates:
                    goal_deadline[gid] = _field(linked_dates[0], "date")
        for task in all_tasks:
            tid = str(_field(task, "task_id") or "")
            if not tid:
                continue
            task_status = str(_enum_value(_field(task, "status", "ACTIVE")) or "ACTIVE").upper()
            if task_status != "ACTIVE":
                continue
            task_deadline = _field(task, "deadline")
            days_until = _days_until(task_deadline)
            if days_until is None and not task_deadline:
                task_deadline = None
            goal_id = _field(task, "goal_id")
            _add_entry(
                entity_id=tid,
                kind="task",
                title=_field(task, "description", ""),
                priority=_field(task, "priority", "MEDIUM"),
                days_until=days_until,
                deadline=task_deadline,
                extra={
                    "goal_id": goal_id,
                    "project_id": _field(task, "project_id"),
                    "owner_confirmed": bool(_field(task, "owner_confirmed", False)),
                    "task_status": task_status,
                    "link_goal_id": goal_id,
                },
                linked_ids=[str(goal_id)] if goal_id else None,
            )

        # Projects
        try:
            all_projects = self.v15_store.list_projects(self.owner_id) or []
        except Exception:
            all_projects = []
        for project in all_projects:
            pid = str(_field(project, "project_id") or "")
            if not pid:
                continue
            project_status = str(_enum_value(_field(project, "status", "ACTIVE")) or "ACTIVE").upper()
            if project_status != "ACTIVE":
                continue
            link_goals = [str(g) for g in (_field(project, "related_goal_ids", []) or []) if g]
            days_candidates: List[int] = []
            for gid in link_goals:
                d = _days_until(goal_deadline.get(gid))
                if d is not None:
                    days_candidates.append(d)
            days_until = min(days_candidates) if days_candidates else None
            _add_entry(
                entity_id=pid,
                kind="project",
                title=_field(project, "name", ""),
                priority=_field(project, "priority", "MEDIUM"),
                days_until=days_until,
                deadline=None,
                extra={
                    "domain": _field(project, "domain", ""),
                    "owner_confirmed": bool(_field(project, "confirmed", True)),
                    "project_status": project_status,
                    "linked_goal_ids": link_goals,
                },
                linked_ids=link_goals,
            )

        return priority_intel

    # -- V18.2.0/V18.2.1: Proactive insights --

    def _get_owner_insight(self, insight_id: str) -> Optional[Dict[str, Any]]:
        if not insight_id:
            return None
        try:
            insight = self.v15_store.get_insight(self.owner_id, insight_id)
        except Exception:
            return None
        if not isinstance(insight, dict):
            return None
        return copy.deepcopy(insight)

    def _persist_insight_update(self, insight: Dict[str, Any]) -> bool:
        try:
            payload = copy.deepcopy(insight)
            payload["owner_id"] = self.owner_id
            self.v15_store.set_insight(self.owner_id, payload)
            return True
        except Exception:
            return False

    def _insight_target_info(self, insight: Dict[str, Any]) -> Dict[str, Any]:
        goal_id = insight.get("goal_id")
        task_id = insight.get("task_id")
        project_id = insight.get("project_id")
        related_id = insight.get("related_entity_id")
        related_type = insight.get("related_entity_type")
        if task_id and (related_type == "task" or not related_id):
            related_id = related_id or task_id
            related_type = related_type or "task"
        elif goal_id and (related_type in (None, "goal")):
            related_id = related_id or goal_id
            related_type = related_type or "goal"
        elif project_id and not related_id:
            related_id = project_id
            related_type = "project"
        if related_id and not related_type:
            if goal_id and related_id == goal_id:
                related_type = "goal"
            elif task_id and related_id == task_id:
                related_type = "task"
            elif project_id and related_id == project_id:
                related_type = "project"
        return {
            "goal_id": goal_id,
            "task_id": task_id,
            "project_id": project_id,
            "related_entity_id": related_id,
            "related_entity_type": related_type,
        }

    def _store_candidate_insight(
        self,
        candidate: Dict[str, Any],
        existing_by_dedup: Dict[str, Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        dedup_key = candidate.get("dedup_key")
        existing = existing_by_dedup.get(dedup_key) if dedup_key else None
        now = time.time()

        if existing is not None:
            status = str(_enum_value(existing.get("status")) or "DETECTED").upper()
            if (
                existing.get("dismissed")
                or existing.get("acknowledged")
                or existing.get("resolved")
                or status in _SUPPRESSED_INSIGHT_STATUSES
            ):
                return None
            cooldown = _parse_ts(existing.get("cooldown_until"))
            if cooldown is not None and cooldown > now:
                return None
            payload = copy.deepcopy(existing)
            preserved = {
                "insight_id": existing.get("insight_id"),
                "created_at": existing.get("created_at", now),
                "first_seen_at": existing.get("first_seen_at", existing.get("created_at", now)),
                "effectiveness": _normalize_effectiveness(existing.get("effectiveness")),
            }
            payload.update(copy.deepcopy(candidate))
            payload.update(preserved)
            payload["insight_id"] = preserved["insight_id"] or f"ins_{uuid.uuid4().hex[:12]}"
            payload["owner_id"] = self.owner_id
            payload["status"] = "DETECTED"
            payload["dismissed"] = False
            payload["acknowledged"] = False
            payload["resolved"] = False
            payload["created_at"] = preserved["created_at"]
            payload["updated_at"] = now
            payload["last_seen_at"] = now
        else:
            payload = copy.deepcopy(candidate)
            payload["owner_id"] = self.owner_id
            payload["insight_id"] = candidate.get("insight_id") or f"ins_{uuid.uuid4().hex[:12]}"
            payload.setdefault("status", "DETECTED")
            payload.setdefault("dismissed", False)
            payload.setdefault("acknowledged", False)
            payload.setdefault("resolved", False)
            payload.setdefault("cooldown_until", None)
            payload.setdefault("expires_at", None)
            payload["created_at"] = payload.get("created_at") or now
            payload["updated_at"] = now
            payload["last_seen_at"] = now
            payload["first_seen_at"] = now
            payload["effectiveness"] = _empty_effectiveness()

        payload = _to_plain(payload)
        try:
            self.v15_store.set_insight(self.owner_id, payload)
        except Exception:
            pass
        if payload.get("dedup_key"):
            existing_by_dedup[payload["dedup_key"]] = copy.deepcopy(payload)
        try:
            insight_id = payload.get("insight_id", "")
            if insight_id:
                existing_by_dedup[f"__id__{insight_id}"] = copy.deepcopy(payload)
        except Exception:
            pass
        return copy.deepcopy(payload)

    def _compute_proactive_insights(
        self,
        goal_progress: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        """Compute deterministic proactive insights from stored context.

        Informational only — never executes, never auto-changes status.
        Maps to V15 InsightType/Category/Severity/Status with dedup_key,
        persists via V15 store, suppresses dismissed/resolved/expired/
        acknowledged insights, and reuses insight identity/effectiveness.
        """
        if goal_progress is None:
            try:
                goal_progress = self._compute_goal_progress()
            except Exception:
                goal_progress = {}

        try:
            existing_list = self.v15_store.list_insights(self.owner_id) or []
        except Exception:
            existing_list = []
        existing_by_dedup: Dict[str, Dict[str, Any]] = {}
        for ins in existing_list:
            if not isinstance(ins, dict):
                continue
            dk = ins.get("dedup_key")
            if dk:
                # Keep first/highest confidence, consistent with store dedup
                if dk not in existing_by_dedup:
                    existing_by_dedup[dk] = copy.deepcopy(ins)

        candidates: List[Dict[str, Any]] = []

        # 1) Goal blockage / next-action insights
        goal_map: Dict[str, Any] = {}
        try:
            for goal in (self.v15_store.list_goals(self.owner_id) or []):
                gid = _field(goal, "goal_id")
                if gid:
                    goal_map[str(gid)] = goal
        except Exception:
            goal_map = {}

        for gid, progress_data in goal_progress.items():
            if not isinstance(progress_data, dict):
                continue
            goal_status = str(progress_data.get("goal_status") or "ACTIVE").upper()
            if goal_status != "ACTIVE":
                continue
            status = str(progress_data.get("status") or "pending")
            blocked_tasks = progress_data.get("blocked_tasks", 0) or 0
            dep_issues = progress_data.get("dependency_issues", []) or []
            blocked = status == "blocked" or blocked_tasks > 0 or len(dep_issues) > 0
            blocking_ids = progress_data.get("blocked_by", []) or []
            goal_title = progress_data.get("goal_title") or _field(goal_map.get(gid), "title", "")
            evidence_base = (
                f"goal_id={gid}; progress_pct={progress_data.get('progress_pct', 0)}; "
                f"blocked_by={blocking_ids}; dep_issues={dep_issues}"
            )

            if blocked:
                parts = []
                if blocking_ids:
                    parts.append(f"{len(blocking_ids)} task(s) blocking progress")
                if dep_issues:
                    parts.append(f"{len(dep_issues)} unresolved dependency(ies)")
                if not parts:
                    parts.append("goal is blocked")
                candidates.append({
                    "insight_type": InsightType.TASK_BLOCKED.value,
                    "category": InsightCategory.GOAL_HEALTH.value,
                    "severity": InsightSeverity.HIGH.value,
                    "status": InsightStatus.DETECTED.value,
                    "dedup_key": f"blocked_{gid}",
                    "title": f"Blocked goal: {goal_title or gid}",
                    "description": "; ".join(parts),
                    "evidence": evidence_base,
                    "confidence": 0.8,
                    "recommended_action": "resolve_blockers_or_reprioritize",
                    "source": "goal_progress_analysis",
                    "goal_id": gid,
                    "related_entity_id": gid,
                    "related_entity_type": "goal",
                    "facts": [f"Goal '{goal_title or gid}' has blocking work."],
                    "inferences": ["Blocked work may delay goal progress."],
                    "recommendations": ["Resolve blockers or reprioritize the goal."],
                })

            if status == "no_tasks" and not blocked:
                candidates.append({
                    "insight_type": InsightType.GOAL_NO_NEXT_ACTION.value,
                    "category": InsightCategory.GOAL_HEALTH.value,
                    "severity": InsightSeverity.LOW.value,
                    "status": InsightStatus.DETECTED.value,
                    "dedup_key": f"no_tasks_{gid}",
                    "title": "Goal has no next action",
                    "description": "Active goal has no linked tasks — consider defining a next step.",
                    "evidence": evidence_base,
                    "confidence": 0.6,
                    "recommended_action": "define_next_action",
                    "source": "goal_progress_analysis",
                    "goal_id": gid,
                    "related_entity_id": gid,
                    "related_entity_type": "goal",
                })
            elif status in ("in_progress", "pending") and progress_data.get("progress_pct", 0) < 30:
                candidates.append({
                    "insight_type": InsightType.GOAL_NO_NEXT_ACTION.value,
                    "category": InsightCategory.GOAL_HEALTH.value,
                    "severity": InsightSeverity.LOW.value,
                    "status": InsightStatus.DETECTED.value,
                    "dedup_key": f"nudge_{gid}",
                    "title": "Goal started but low progress",
                    "description": "Goal progress is below 30% — consider a small next step.",
                    "evidence": evidence_base,
                    "confidence": 0.6,
                    "recommended_action": "take_small_action",
                    "source": "goal_progress_analysis",
                    "goal_id": gid,
                    "related_entity_id": gid,
                    "related_entity_type": "goal",
                })

        # 2) Confirmed deadline awareness insights
        try:
            all_dates = self.v15_store.list_dates(self.owner_id) or []
        except Exception:
            all_dates = []
        for dt in all_dates:
            if _field(dt, "confirmed", True) is False:
                continue
            days = _days_until(_field(dt, "date"))
            if days is None or days > 7:
                continue
            date_id = str(_field(dt, "date_id") or "")
            if not date_id:
                continue
            title = str(_field(dt, "title") or "Upcoming deadline")
            goal_id = _field(dt, "goal_id")
            severity = InsightSeverity.HIGH.value if days <= 1 else (
                InsightSeverity.MEDIUM.value if days <= 3 else InsightSeverity.LOW.value
            )
            candidates.append({
                "insight_type": InsightType.DEADLINE_APPROACHING.value,
                "category": InsightCategory.DEADLINE_AWARENESS.value,
                "severity": severity,
                "status": InsightStatus.DETECTED.value,
                "dedup_key": f"deadline_{date_id}",
                "title": f"Deadline approaching: {title}",
                "description": (
                    f"'{title}' is overdue or due now." if days <= 0
                    else f"'{title}' is due in {days} day(s)."
                ),
                "evidence": f"date_id={date_id}; date={_field(dt, 'date')}; days_until={days}",
                "confidence": 0.85,
                "recommended_action": "review_deadline",
                "source": "deadline_awareness",
                "date_id": date_id,
                "goal_id": goal_id,
                "related_entity_id": goal_id or date_id,
                "related_entity_type": "goal" if goal_id else "date",
            })

        # 3) Preference-derived insights (active, non-expired preferences)
        try:
            active_prefs = self._get_learned_recommendation_preferences(self.owner_id)
        except Exception:
            active_prefs = []
        for pref in active_prefs:
            learning_id = str(pref.get("learning_id") or pref.get("preference_id") or "")
            if not learning_id:
                continue
            meta = pref.get("metadata") if isinstance(pref.get("metadata"), dict) else {}
            target = self._preference_target_info(pref)
            confidence = max(0.5, min(0.9, float(pref.get("confidence", 0.5) or 0.5)))
            candidates.append({
                "insight_type": InsightType.PRIORITY_REVIEW.value,
                "category": InsightCategory.PRIORITY_INTELLIGENCE.value,
                "severity": InsightSeverity.LOW.value,
                "status": InsightStatus.DETECTED.value,
                "dedup_key": f"pref_{learning_id}_{self.owner_id}",
                "title": f"Learned preference: {pref.get('title', '')}",
                "description": f"Owner preference: {pref.get('description', '')}",
                "evidence": (
                    f"learning_id={learning_id}; confidence={pref.get('confidence')}; "
                    f"observations={pref.get('observation_count')}; provenance={pref.get('provenance')}"
                ),
                "confidence": round(confidence, 4),
                "recommended_action": "consider_learned_preference",
                "source": "learned_preferences",
                "preference_id": learning_id,
                "goal_id": target.get("goal_id"),
                "task_id": target.get("task_id"),
                "project_id": target.get("project_id"),
                "related_entity_id": target.get("related_entity_id"),
                "related_entity_type": target.get("related_entity_type"),
            })

        # 4) Execution lesson insights from V16 store
        try:
            lessons = self.v16_store.list_execution_lessons(self.owner_id, limit=10) or []
        except Exception:
            lessons = []
        for lesson in lessons:
            if not isinstance(lesson, dict):
                continue
            status = str(lesson.get("status") or "OBSERVED").upper()
            if status in _INACTIVE_PREFERENCE_STATUSES:
                continue
            lesson_id = str(lesson.get("lesson_id") or "")
            if not lesson_id:
                continue
            lesson_type = str(lesson.get("lesson_type") or "SUCCESS_PATTERN").upper()
            if lesson_type not in (
                "FAILURE_PATTERN", "RECOVERY_STRATEGY", "SUCCESS_PATTERN", "TECHNICAL_SOLUTION"
            ):
                continue
            project_id = lesson.get("project_id")
            severity = InsightSeverity.MEDIUM.value if lesson_type in (
                "FAILURE_PATTERN", "RECOVERY_STRATEGY"
            ) else InsightSeverity.LOW.value
            desc = (
                lesson.get("pattern")
                or lesson.get("summary")
                or lesson.get("description")
                or lesson.get("title")
                or ""
            )
            confidence = max(0.5, min(0.9, float(lesson.get("confidence", 0.5) or 0.5)))
            lesson_meta = lesson.get("metadata") if isinstance(lesson.get("metadata"), dict) else {}
            is_recommendation_lesson = str(lesson_meta.get("lesson_scope") or "") == "recommendation"
            if is_recommendation_lesson:
                title = f"Recommendation feedback lesson: {lesson.get('title', lesson_type)}"
                description = f"Unverified recommendation feedback pattern: {desc}"
                evidence = (
                    f"lesson_id={lesson_id}; lesson_scope=recommendation; "
                    f"lesson_type={lesson_type}; verified=false; "
                    f"evidence_count={lesson_meta.get('evidence_count', 0)}; "
                    f"feedback_types={lesson_meta.get('feedback_types', [])}; "
                    f"execution_ids=[]"
                )
                recommended_action = "review_recommendation_failure_pattern"
            else:
                title = f"Execution lesson: {lesson.get('title', lesson_type)}"
                description = f"Prior lesson: {desc}"
                evidence = (
                    f"lesson_id={lesson_id}; lesson_type={lesson_type}; "
                    f"execution_ids={lesson.get('execution_ids', [])}; "
                    f"verified={lesson.get('verified', False)}"
                )
                recommended_action = "apply_previous_lesson"
            candidates.append({
                "insight_type": InsightType.COMMITMENT_CONFLICT.value,
                "category": InsightCategory.EXECUTION_INTELLIGENCE.value,
                "severity": severity,
                "status": InsightStatus.DETECTED.value,
                "dedup_key": f"lesson_{lesson_id}_{self.owner_id}",
                "title": title,
                "description": description,
                "evidence": evidence,
                "confidence": round(confidence, 4),
                "recommended_action": recommended_action,
                "source": "execution_lessons",
                "lesson_id": lesson_id,
                "project_id": project_id,
                "related_entity_id": project_id or lesson_id,
                "related_entity_type": "project" if project_id else "lesson",
            })

        results: List[Dict[str, Any]] = []
        for candidate in candidates:
            stored = self._store_candidate_insight(candidate, existing_by_dedup)
            if stored is not None:
                results.append(stored)

        results.sort(
            key=lambda x: (
                _SEVERITY_RANK.get(str(x.get("severity", "LOW")).upper(), 9),
                -float(x.get("confidence", 0.0) or 0.0),
                str(x.get("dedup_key") or ""),
            )
        )
        return results[:5]

    # -- Insight lifecycle --

    def dismiss_insight(self, insight_id: str) -> bool:
        """Dismiss an insight: persist dismissal, mark DISMISSED, record rejection."""
        insight = self._get_owner_insight(insight_id)
        if insight is None:
            return False
        try:
            ok = self.v15_store.dismiss_insight(self.owner_id, insight_id)
        except Exception:
            return False
        if not ok:
            return False
        updated = self._get_owner_insight(insight_id) or insight
        updated["status"] = InsightStatus.DISMISSED.value
        updated["dismissed"] = True
        updated["updated_at"] = time.time()
        self._persist_insight_update(updated)
        try:
            self._record_feedback_core(
                insight_id,
                "REJECTED",
                raw_feedback_type="DISMISSED",
                reason="dismissed_by_owner",
                evidence="",
                dismissed=True,
            )
        except Exception:
            pass
        return True

    def acknowledge_insight(self, insight_id: str) -> bool:
        """Acknowledge an insight: mark ACKNOWLEDGED and record ACCEPTED."""
        insight = self._get_owner_insight(insight_id)
        if insight is None:
            return False
        updated = copy.deepcopy(insight)
        updated["status"] = InsightStatus.ACKNOWLEDGED.value
        updated["acknowledged"] = True
        updated["updated_at"] = time.time()
        if not self._persist_insight_update(updated):
            return False
        try:
            self._record_feedback_core(
                insight_id,
                "ACCEPTED",
                raw_feedback_type="ACKNOWLEDGED",
                reason="acknowledged_by_owner",
                evidence="",
                dismissed=False,
            )
        except Exception:
            pass
        return True

    def resolve_insight(self, insight_id: str) -> bool:
        """Resolve an insight without claiming verified action success."""
        insight = self._get_owner_insight(insight_id)
        if insight is None:
            return False
        updated = copy.deepcopy(insight)
        updated["status"] = InsightStatus.RESOLVED.value
        updated["resolved"] = True
        updated["updated_at"] = time.time()
        if not self._persist_insight_update(updated):
            return False
        try:
            self._record_feedback_core(
                insight_id,
                "RESOLVED_WITHOUT_ACTION",
                raw_feedback_type="RESOLVED",
                reason="resolved_by_owner",
                evidence="",
                dismissed=False,
            )
        except Exception:
            pass
        return True

    # -- V18.2.2 Recommendation feedback & effectiveness --

    def record_recommendation_feedback(
        self,
        insight_id: str,
        feedback_type: str,
        reason: str = "",
        evidence: str = "",
        dismissed: bool = False,
    ) -> Dict[str, Any]:
        """Record structured feedback for a recommendation/insight."""
        raw = str(feedback_type or "").strip().upper().replace("-", "_").replace(" ", "_")
        canonical = _canonical_feedback_type(raw)
        if not canonical:
            return {
                "recorded": False,
                "reason": "unknown_feedback_type",
                "insight_id": insight_id,
                "feedback_type": _sanitize_personalization_text(raw, 60),
            }
        is_dismissal = bool(dismissed) or raw in ("DISMISS", "DISMISSED")
        return self._record_feedback_core(
            insight_id,
            canonical,
            raw_feedback_type=raw,
            reason=reason,
            evidence=evidence,
            dismissed=is_dismissal,
        )

    def confirm_recommendation_useful(
        self,
        insight_id: str,
        evidence: str = "",
        reason: str = "",
    ) -> Dict[str, Any]:
        return self.record_recommendation_feedback(
            insight_id, "CONFIRMED_USEFUL", reason=reason, evidence=evidence
        )

    def confirm_recommendation_verified(
        self,
        insight_id: str,
        evidence: str,
        reason: str = "",
    ) -> Dict[str, Any]:
        return self.record_recommendation_feedback(
            insight_id, "VERIFIED_SUCCESSFUL", reason=reason, evidence=evidence
        )

    def _record_feedback_core(
        self,
        insight_id: str,
        canonical: str,
        raw_feedback_type: str = "",
        reason: str = "",
        evidence: str = "",
        dismissed: bool = False,
    ) -> Dict[str, Any]:
        insight = self._get_owner_insight(insight_id)
        if insight is None:
            return {
                "recorded": False,
                "reason": "insight_not_found",
                "insight_id": insight_id,
                "feedback_type": canonical,
            }
        if canonical == "VERIFIED_SUCCESSFUL" and not str(evidence or "").strip():
            return {
                "recorded": False,
                "reason": "evidence_required",
                "insight_id": insight_id,
                "feedback_type": canonical,
            }
        if canonical not in _FEEDBACK_COUNTERS:
            return {
                "recorded": False,
                "reason": "unknown_feedback_type",
                "insight_id": insight_id,
                "feedback_type": canonical,
            }

        now = time.time()
        eff = _normalize_effectiveness(insight.get("effectiveness"))
        counter = _FEEDBACK_COUNTERS[canonical]
        eff[counter] = int(eff.get(counter, 0)) + 1
        if canonical == "REJECTED" and dismissed:
            eff["dismissal_count"] = int(eff.get("dismissal_count", 0)) + 1
        event_id = f"evt_{uuid.uuid4().hex[:12]}"
        safe_reason = _sanitize_personalization_text(reason, 300)
        safe_evidence = _sanitize_personalization_text(evidence, 500)
        event = {
            "event_id": event_id,
            "feedback_type": canonical,
            "raw_feedback_type": _sanitize_personalization_text(raw_feedback_type, 60),
            "reason": safe_reason,
            "evidence": safe_evidence,
            "dismissed": bool(dismissed),
            "timestamp": now,
        }
        log = list(eff.get("event_log", []) or [])
        log.append(event)
        eff["event_log"] = log[-50:]
        eff["last_recorded"] = now

        updated = copy.deepcopy(insight)
        updated["effectiveness"] = eff
        updated["last_feedback_type"] = canonical
        updated["updated_at"] = now
        if dismissed:
            updated["dismissed"] = True
            updated["status"] = InsightStatus.DISMISSED.value
        elif canonical == "RESOLVED_WITHOUT_ACTION":
            updated["resolved"] = True
            updated["status"] = InsightStatus.RESOLVED.value
        persisted = self._persist_insight_update(updated)
        if not persisted:
            return {
                "recorded": False,
                "reason": "persistence_error",
                "insight_id": insight_id,
                "feedback_type": canonical,
            }

        # Record V16.1 memory feedback evidence via instance API.
        v16_type_map = {
            "ACCEPTED": "USEFUL",
            "REJECTED": "DISMISSED" if dismissed else "NOT_USEFUL",
            "MODIFIED": "CORRECTED",
            "IGNORED": "IRRELEVANT",
            "CONFIRMED_USEFUL": "CONFIRMED",
            "VERIFIED_SUCCESSFUL": "CONFIRMED",
            "RESOLVED_WITHOUT_ACTION": "USEFUL",
        }
        try:
            self._feedback_engine.record_feedback(
                owner_id=self.owner_id,
                memory_id=insight_id,
                memory_type="insight",
                feedback_type=v16_type_map.get(canonical, "USEFUL"),
                explicit=True,
                reason=safe_reason or f"recommendation_{canonical.lower()}",
                project_id=insight.get("project_id"),
            )
        except Exception:
            pass

        preference_result: Optional[Dict[str, Any]] = None
        signal_map = {
            "ACCEPTED": "accepted",
            "REJECTED": "rejected",
            "MODIFIED": "modified",
            "IGNORED": "ignored",
            "CONFIRMED_USEFUL": "confirmed",
            "VERIFIED_SUCCESSFUL": "verified",
        }
        signal = signal_map.get(canonical)
        if signal:
            try:
                preference_result = self._learn_preference_from_insight(
                    insight_id,
                    signal,
                    reason=safe_reason,
                    evidence=safe_evidence,
                    event_id=event_id,
                )
            except Exception:
                preference_result = None

        counter_keys = (
            "accept_count", "reject_count", "modify_count", "ignore_count",
            "confirm_count", "verify_count", "resolved_count", "dismissal_count",
        )
        counts = {key: int(eff.get(key, 0)) for key in counter_keys}
        result: Dict[str, Any] = {
            "recorded": True,
            "event_id": event_id,
            "insight_id": insight_id,
            "feedback_type": canonical,
            "raw_feedback_type": _sanitize_personalization_text(raw_feedback_type, 60),
            "dismissed": bool(dismissed),
            "counts": counts,
            "effectiveness": copy.deepcopy(eff),
            "preference_learning": copy.deepcopy(preference_result),
        }
        if preference_result and preference_result.get("preference_id"):
            result["preference_id"] = preference_result["preference_id"]
        return result

    def _record_recommendation_effectiveness(
        self,
        insight_id: str,
        feedback_type: str,
        reason: str = "",
    ) -> None:
        """Backward-compatible direct effectiveness counter helper."""
        insight = self._get_owner_insight(insight_id)
        if insight is None:
            return
        canonical = _canonical_feedback_type(feedback_type)
        if not canonical:
            return
        eff = _normalize_effectiveness(insight.get("effectiveness"))
        counter = _FEEDBACK_COUNTERS.get(canonical)
        if counter:
            eff[counter] = int(eff.get(counter, 0)) + 1
        now = time.time()
        eff["last_recorded"] = now
        insight["effectiveness"] = eff
        insight["updated_at"] = now
        self._persist_insight_update(insight)

    @staticmethod
    def _compute_effectiveness_rates(counters: Dict[str, Any]) -> Dict[str, Any]:
        accept = int(counters.get("accept_count", 0) or 0)
        reject = int(counters.get("reject_count", 0) or 0)
        modify = int(counters.get("modify_count", 0) or 0)
        ignore = int(counters.get("ignore_count", 0) or 0)
        confirm = int(counters.get("confirm_count", 0) or 0)
        verify = int(counters.get("verify_count", 0) or 0)
        resolved = int(counters.get("resolved_count", 0) or 0)
        dismissal = int(counters.get("dismissal_count", 0) or 0)
        decision_total = accept + reject + modify + ignore
        outcome_total = confirm + verify + resolved

        def _rate(numerator: int, denominator: int) -> float:
            return round(numerator / denominator, 4) if denominator else 0.0

        return {
            "decision_total": decision_total,
            "outcome_total": outcome_total,
            "acceptance_rate": _rate(accept, decision_total),
            "rejection_rate": _rate(reject, decision_total),
            "modification_rate": _rate(modify, decision_total),
            "ignore_rate": _rate(ignore, decision_total),
            "dismissal_rate": _rate(dismissal, decision_total),
            "confirmed_useful_rate": _rate(confirm, outcome_total),
            "verified_success_rate": _rate(verify, outcome_total),
            "resolved_without_action_rate": _rate(resolved, outcome_total),
        }

    def get_recommendation_effectiveness(
        self,
        insight_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Return transparent recommendation effectiveness metrics."""
        counter_keys = (
            "accept_count", "reject_count", "modify_count", "ignore_count",
            "confirm_count", "verify_count", "resolved_count", "dismissal_count",
        )

        if insight_id:
            insight = self._get_owner_insight(insight_id)
            found = insight is not None
            if not found:
                counts = {key: 0 for key in counter_keys}
                events: List[Dict[str, Any]] = []
                return {
                    "scope": "insight",
                    "insight_id": insight_id,
                    "found": False,
                    "counts": counts,
                    "rates": self._compute_effectiveness_rates(counts),
                    "total_events": 0,
                    "recent_events": [],
                }
            eff = _normalize_effectiveness(insight.get("effectiveness"))
            counts = {key: int(eff.get(key, 0)) for key in counter_keys}
            events = []
            for ev in eff.get("event_log", []) or []:
                item = dict(ev)
                item["insight_id"] = insight_id
                events.append(item)
            return {
                "scope": "insight",
                "insight_id": insight_id,
                "found": True,
                "counts": counts,
                "rates": self._compute_effectiveness_rates(counts),
                "total_events": sum(counts.values()),
                "recent_events": events[-10:],
            }

        try:
            insights = self.v15_store.list_insights(self.owner_id) or []
        except Exception:
            insights = []
        totals = {key: 0 for key in counter_keys}
        per_insight: Dict[str, Dict[str, Any]] = {}
        all_events: List[Dict[str, Any]] = []
        for ins in insights:
            if not isinstance(ins, dict):
                continue
            iid = str(ins.get("insight_id") or "")
            if not iid:
                continue
            eff = _normalize_effectiveness(ins.get("effectiveness"))
            counts = {key: int(eff.get(key, 0)) for key in counter_keys}
            for key in counter_keys:
                totals[key] += counts[key]
            events = []
            for ev in eff.get("event_log", []) or []:
                item = dict(ev)
                item["insight_id"] = iid
                events.append(item)
            all_events.extend(events)
            per_insight[iid] = {
                "counts": counts,
                "rates": self._compute_effectiveness_rates(counts),
                "total_events": sum(counts.values()),
            }
        all_events.sort(key=lambda e: float(e.get("timestamp", 0) or 0), reverse=True)
        return {
            "scope": "owner",
            "owner_id": self.owner_id,
            "found": bool(per_insight),
            "insight_count": len(per_insight),
            "counts": totals,
            "rates": self._compute_effectiveness_rates(totals),
            "total_events": sum(totals.values()),
            "recent_events": all_events[:20],
            "per_insight": per_insight,
        }

    # -- V18.2.2 Preference learning --

    @staticmethod
    def _preference_learning_context(pref: Dict[str, Any]) -> Dict[str, Any]:
        meta = pref.get("metadata") if isinstance(pref.get("metadata"), dict) else {}
        lc = meta.get("learning_context") if isinstance(meta.get("learning_context"), dict) else {}
        return lc

    def _preference_target_info(self, pref: Dict[str, Any]) -> Dict[str, Any]:
        lc = self._preference_learning_context(pref)
        goal_id = lc.get("goal_id") or pref.get("goal_id")
        task_id = lc.get("task_id")
        project_id = lc.get("project_id") or pref.get("project_id")
        related_id = lc.get("related_entity_id")
        related_type = lc.get("related_entity_type")
        if related_type == "task" and (task_id or related_id):
            target_id = task_id or related_id
            target_type = "task"
        elif related_type == "project" and (project_id or related_id):
            target_id = project_id or related_id
            target_type = "project"
        elif related_type == "goal" and (goal_id or related_id):
            target_id = goal_id or related_id
            target_type = "goal"
        elif related_id:
            target_id = related_id
            target_type = related_type or (
                "goal" if goal_id and related_id == goal_id else
                "task" if task_id and related_id == task_id else
                "project" if project_id and related_id == project_id else None
            )
        elif task_id:
            target_id = task_id
            target_type = "task"
        elif goal_id:
            target_id = goal_id
            target_type = "goal"
        elif project_id:
            target_id = project_id
            target_type = "project"
        else:
            target_id = None
            target_type = None
        return {
            "goal_id": goal_id,
            "task_id": task_id,
            "project_id": project_id,
            "related_entity_id": target_id,
            "related_entity_type": target_type,
        }

    @staticmethod
    def _preference_signals(pref: Dict[str, Any]) -> List[str]:
        meta = pref.get("metadata") if isinstance(pref.get("metadata"), dict) else {}
        raw_signals = meta.get("signals") if isinstance(meta.get("signals"), list) else []
        if not raw_signals and isinstance(pref.get("signals"), list):
            raw_signals = pref.get("signals")
        signals: List[str] = []
        for item in raw_signals:
            if isinstance(item, dict):
                sig = item.get("signal")
            else:
                sig = item
            if sig:
                signals.append(str(sig).lower())
        if not signals:
            lc = ContextBuilder._preference_learning_context(pref)
            lc_sig = lc.get("signal")
            if lc_sig == "correction":
                signals.append("correction")
            elif lc_sig:
                signals.append(str(lc_sig).lower())
        if not signals and str(pref.get("provenance", "")).upper() == "CORRECTION":
            signals.append("correction")
        return signals

    def _get_learned_recommendation_preferences(
        self,
        owner_id: str,
    ) -> List[Dict[str, Any]]:
        """Return active, non-expired learned preferences (plain dicts)."""
        if not owner_id or str(owner_id) != str(self.owner_id):
            return []
        try:
            raw_prefs = self.v16_store.list_learned_preferences(owner_id, limit=1000) or []
        except Exception:
            return []
        now = time.time()
        results: List[Dict[str, Any]] = []
        for raw in raw_prefs:
            if not isinstance(raw, dict):
                continue
            if raw.get("owner_id") and str(raw.get("owner_id")) != owner_id:
                continue
            status = str(raw.get("status") or "OBSERVED").upper()
            if status in _INACTIVE_PREFERENCE_STATUSES or raw.get("superseded_by"):
                continue
            last = (
                _parse_ts(raw.get("last_observed_at"))
                or _parse_ts(raw.get("updated_at"))
                or _parse_ts(raw.get("created_at"))
            )
            age_days = ((now - last) / 86400) if last is not None else 0.0
            explicit = _is_explicit_preference_record(raw)
            if not explicit and age_days > 0:
                scope = str(raw.get("context_scope") or "GLOBAL").upper()
                contextual_ttl = _CONTEXTUAL_TTL_DAYS.get(scope)
                ttl_days = contextual_ttl if contextual_ttl is not None else _PREFERENCE_TTL_DAYS.get(status)
                if ttl_days is not None:
                    cutoff = ttl_days * (2 if status == "CONFIRMED" else 1)
                    if age_days > cutoff:
                        continue
            plain = _to_plain(raw)
            learning_id = str(plain.get("learning_id") or "")
            if not learning_id:
                continue
            plain["preference_id"] = learning_id
            meta = dict(plain.get("metadata") or {})
            signals = list(meta.get("signals") or [])
            plain["metadata"] = meta
            plain["learning_context"] = meta.get("learning_context") or {}
            plain["signals"] = signals
            plain["observation_count"] = int(plain.get("observation_count", 1) or 1)
            plain["confidence"] = float(plain.get("confidence", 0.0) or 0.0)
            plain["explicit_confirmation"] = bool(plain.get("explicit_confirmation", False))
            plain["status"] = status
            plain["review_required"] = bool(meta.get("review_required", False))
            plain["strength_class"] = _preference_strength_class(plain)
            for text_key, max_len in (
                ("title", 120), ("description", 500), ("summary", 500), ("evidence", 1000)
            ):
                if text_key in plain:
                    plain[text_key] = _sanitize_personalization_text(plain.get(text_key), max_len)
            results.append(plain)
        results.sort(
            key=lambda p: (
                -float(p.get("confidence", 0.0) or 0.0),
                -float(p.get("last_observed_at", 0) or 0),
                str(p.get("learning_id", "")),
            )
        )
        return results

    def _get_eligible_adaptive_preferences(self) -> List[Dict[str, Any]]:
        eligible: List[Dict[str, Any]] = []
        for pref in self._get_learned_recommendation_preferences(self.owner_id):
            status = str(pref.get("status", "OBSERVED")).upper()
            if status not in _ACTIVE_PREFERENCE_STATUSES or pref.get("superseded_by"):
                continue
            confidence = float(pref.get("confidence", 0.0) or 0.0)
            observations = int(pref.get("observation_count", 0) or 0)
            if confidence < _MIN_PREFERENCE_CONFIDENCE:
                continue
            explicit = _is_explicit_preference_record(pref)
            if explicit:
                if observations >= 1:
                    eligible.append(pref)
                continue
            if observations < _ADAPTIVE_MIN_OBSERVATIONS:
                continue
            if status not in ("REPEATED", "CONFIRMED"):
                continue
            eligible.append(pref)
        return eligible

    def _collect_adaptive_adjustments(
        self,
        goal_progress: Optional[Dict[str, Dict[str, Any]]] = None,
    ) -> Dict[str, Dict[str, Any]]:
        adjustments: Dict[str, Dict[str, Any]] = {}
        for pref in self._get_eligible_adaptive_preferences():
            target = self._preference_target_info(pref)
            target_id = target.get("related_entity_id")
            if not target_id:
                continue
            signals = self._preference_signals(pref)
            if not signals:
                continue
            total = 0.0
            for sig in signals:
                total += float(_ADAPTIVE_SIGNAL_WEIGHTS.get(sig, 0.0))
            total = round(max(-_ADAPTIVE_MAX_ADJUSTMENT, min(_ADAPTIVE_MAX_ADJUSTMENT, total)), 4)
            counts: Dict[str, int] = {}
            for sig in signals:
                counts[sig] = counts.get(sig, 0) + 1
            summary = ", ".join(f"{k} x{v}" for k, v in sorted(counts.items()))
            reason = f"learned preference ({summary})"
            if all(sig == "correction" for sig in signals):
                reason = "owner correction override"
            entry = adjustments.setdefault(str(target_id), {
                "adjustment": 0.0,
                "reasons": [],
                "preference_ids": [],
                "target_type": target.get("related_entity_type"),
            })
            entry["adjustment"] = round(
                max(
                    -_ADAPTIVE_MAX_ADJUSTMENT,
                    min(_ADAPTIVE_MAX_ADJUSTMENT, float(entry["adjustment"]) + total),
                ),
                4,
            )
            if reason not in entry["reasons"]:
                entry["reasons"].append(reason)
            pref_id = str(pref.get("learning_id") or "")
            if pref_id and pref_id not in entry["preference_ids"]:
                entry["preference_ids"].append(pref_id)
        return adjustments

    def get_adaptive_priority_adjustments(self) -> Dict[str, Dict[str, Any]]:
        """Side-effect-free view of bounded adaptive priority adjustments."""
        try:
            return _to_plain(self._collect_adaptive_adjustments())
        except Exception:
            return {}

    @staticmethod
    def _target_scope_key(target: Dict[str, Any]) -> str:
        related_id = (
            target.get("related_entity_id")
            or target.get("task_id")
            or target.get("goal_id")
            or target.get("project_id")
        )
        related_type = target.get("related_entity_type") or (
            "task" if target.get("task_id") else
            "goal" if target.get("goal_id") else
            "project" if target.get("project_id") else ""
        )
        if related_id:
            return f"{str(related_type or 'entity').lower()}:{related_id}"
        return "global"

    @staticmethod
    def _context_scope_for_target(target: Dict[str, Any]) -> str:
        if target.get("goal_id") or str(target.get("related_entity_type") or "").lower() == "goal":
            return "GOAL"
        if target.get("project_id") or str(target.get("related_entity_type") or "").lower() == "project":
            return "PROJECT"
        return "GLOBAL"

    @staticmethod
    def _preference_conflict_group_from_raw(raw: Dict[str, Any]) -> str:
        meta = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
        group = meta.get("conflict_group")
        if group:
            return str(group)
        lc = meta.get("learning_context") if isinstance(meta.get("learning_context"), dict) else {}
        insight_type = meta.get("insight_type") or lc.get("insight_type")
        if not insight_type:
            return ""
        target = {
            "goal_id": lc.get("goal_id") or raw.get("goal_id"),
            "task_id": lc.get("task_id"),
            "project_id": lc.get("project_id") or raw.get("project_id"),
            "related_entity_id": lc.get("related_entity_id"),
            "related_entity_type": lc.get("related_entity_type"),
        }
        return (
            f"{ContextBuilder._target_scope_key(target)}::"
            f"{str(insight_type).lower()}"
        )

    def _apply_conflict_penalties(
        self,
        current_pref_id: str,
        conflict_group: str,
        current_polarity: int,
        signal: str,
        insight_id: str,
    ) -> List[Dict[str, Any]]:
        """Reduce confidence of opposite-polarity inferred preferences only."""
        conflicts_for_current: List[Dict[str, Any]] = []
        if not conflict_group or not current_polarity:
            return conflicts_for_current
        try:
            raw_prefs = self.v16_store.list_learned_preferences(self.owner_id, limit=1000) or []
        except Exception:
            return conflicts_for_current
        now = time.time()
        for raw in raw_prefs:
            if not isinstance(raw, dict):
                continue
            if raw.get("owner_id") and str(raw.get("owner_id")) != self.owner_id:
                continue
            other_id = str(raw.get("learning_id") or raw.get("preference_id") or "")
            if not other_id or other_id == current_pref_id:
                continue
            other_status = str(raw.get("status") or "OBSERVED").upper()
            if other_status in _INACTIVE_PREFERENCE_STATUSES or raw.get("superseded_by"):
                continue
            if self._preference_conflict_group_from_raw(raw) != conflict_group:
                continue
            other_polarity = _preference_polarity(raw)
            if not other_polarity or other_polarity == current_polarity:
                continue
            conflict_ref = {
                "preference_id": other_id,
                "conflict_group": conflict_group,
                "signal": signal,
                "polarity": current_polarity,
                "insight_id": insight_id,
                "timestamp": now,
            }
            conflicts_for_current.append(conflict_ref)
            if _is_explicit_preference_record(raw):
                continue
            meta = dict(raw.get("metadata") or {})
            try:
                penalty = float(meta.get("confidence_penalty", 0.0) or 0.0)
            except (TypeError, ValueError):
                penalty = 0.0
            penalty = round(penalty + _CONFLICT_CONFIDENCE_PENALTY, 4)
            observations = int(raw.get("observation_count", 1) or 1)
            confidence = _compute_preference_confidence(observations, penalty)
            status = _preference_status_for(observations, confidence, explicit=False)
            scope = str(raw.get("context_scope") or "GLOBAL").upper()
            meta["confidence_penalty"] = penalty
            meta["review_required"] = True
            existing_conflicts = list(meta.get("conflicts") or [])
            existing_conflicts.append({
                "with_preference_id": current_pref_id,
                "conflict_group": conflict_group,
                "signal": signal,
                "insight_id": insight_id,
                "timestamp": now,
            })
            meta["conflicts"] = existing_conflicts[-20:]
            raw["confidence"] = confidence
            raw["strength"] = confidence
            raw["status"] = status
            raw["preference_type"] = _infer_preference_type(scope, status)
            raw["updated_at"] = now
            raw["metadata"] = meta
            raw["_v16_kind"] = "learned_preferences"
            try:
                self.v16_store.set_memory(self.owner_id, raw)
            except Exception:
                pass
        return conflicts_for_current

    def _learn_preference_from_insight(
        self,
        insight_id: str,
        signal: str,
        reason: str = "",
        evidence: str = "",
        event_id: str = "",
    ) -> Dict[str, Any]:
        insight = self._get_owner_insight(insight_id)
        if insight is None:
            return {"learned": False, "reason": "insight_not_found"}
        signal = str(signal or "").lower()
        insight_type = str(
            _enum_value(insight.get("insight_type")) or "PRIORITY_REVIEW"
        ).upper()
        hint = _INSIGHT_SIGNAL_HINTS.get((insight_type, signal))
        if not hint:
            hint = f"{signal} {insight_type.lower().replace('_', ' ')} recommendation"
        hint = _sanitize_personalization_text(hint, 300)
        safe_reason = _sanitize_personalization_text(reason, 300)
        safe_evidence = _sanitize_personalization_text(evidence, 500)

        target = self._insight_target_info(insight)
        context_scope = self._context_scope_for_target(target)
        scope_key = self._target_scope_key(target)
        conflict_group = f"{scope_key}::{insight_type.lower()}"
        polarity = _preference_polarity({}, signal)
        lc = {
            "insight_id": insight_id,
            "event_id": str(event_id or ""),
            "insight_type": insight_type,
            "signal": signal,
            "reason": safe_reason,
            "evidence": safe_evidence,
            "goal_id": target.get("goal_id"),
            "task_id": target.get("task_id"),
            "project_id": target.get("project_id"),
            "related_entity_id": target.get("related_entity_id"),
            "related_entity_type": target.get("related_entity_type"),
            "context_scope": context_scope,
        }
        base_key = self._preference_engine._normalize_preference(hint) or insight_type.lower()
        pref_key = f"{base_key}::{scope_key}::{insight_type.lower()}::{signal}"

        existing: Optional[LearnedPreference] = None
        try:
            for pref in self._preference_engine.get_preferences(self.owner_id, min_confidence=0.0):
                if pref.status in _INACTIVE_PREFERENCE_STATUSES or pref.superseded_by:
                    continue
                if str(pref.metadata.get("pref_key") or "") == pref_key:
                    existing = pref
                    break
        except Exception:
            existing = None

        # Recommendation feedback is inferred evidence, never an explicit owner
        # declaration (only corrections/record_explicit_preference are explicit).
        explicit = False
        provenance_map = {
            "accepted": "recommendation_acceptance",
            "rejected": "recommendation_rejection",
            "modified": "recommendation_modification",
            "ignored": "recommendation_ignored",
            "confirmed": "recommendation_confirmation",
            "verified": "recommendation_verification",
        }
        provenance = provenance_map.get(signal, "recommendation_feedback")
        context = dict(lc)
        context.update({
            "tags": ["recommendation_feedback", signal, insight_type.lower()],
            "source_memory_ids": [insight_id],
        })
        learned: Optional[LearnedPreference] = None
        try:
            if existing is not None:
                learned = self._preference_engine._strengthen_preference(
                    self.owner_id, existing, hint, context, provenance, explicit
                )
            else:
                learned = self._preference_engine._create_preference(
                    self.owner_id, pref_key, hint, context, provenance, explicit
                )
        except Exception:
            learned = None
        if learned is None:
            return {"learned": False, "reason": "not_learned"}
        learning_id = learned.learning_id
        stored = self.v16_store.get_memory(self.owner_id, learning_id)
        data = copy.deepcopy(stored) if isinstance(stored, dict) else learned.to_dict()
        now = time.time()
        meta = dict(data.get("metadata") or {})
        old_lc = dict(meta.get("learning_context") or {})
        for key, value in lc.items():
            if value is not None and value != "":
                old_lc[key] = value
        meta["learning_context"] = old_lc
        meta.update({
            "pref_key": pref_key,
            "base_pref_key": base_key,
            "display_hint": hint,
            "scope_key": scope_key,
            "conflict_group": conflict_group,
            "insight_type": insight_type,
            "target_type": target.get("related_entity_type"),
            "target_id": target.get("related_entity_id"),
            "polarity": polarity,
            "signal": signal,
        })
        try:
            penalty = float(meta.get("confidence_penalty", 0.0) or 0.0)
        except (TypeError, ValueError):
            penalty = 0.0
        meta["confidence_penalty"] = round(penalty, 4)

        signals = list(meta.get("signals") or [])
        signals.append({
            "signal": signal,
            "event_id": str(event_id or ""),
            "insight_id": insight_id,
            "insight_type": insight_type,
            "target_type": target.get("related_entity_type"),
            "target_id": target.get("related_entity_id"),
            "polarity": polarity,
            "reason": safe_reason,
            "evidence": safe_evidence,
            "timestamp": now,
        })
        meta["signals"] = signals[-50:]

        evidence_history = list(meta.get("evidence_history") or [])
        new_history = {
            "timestamp": now,
            "provenance": provenance,
            "hint": hint,
            "explicit": False,
            "insight_id": insight_id,
            "signal": signal,
        }
        if (
            existing is not None
            and evidence_history
            and isinstance(evidence_history[-1], dict)
            and not evidence_history[-1].get("insight_id")
            and evidence_history[-1].get("provenance") == provenance
            and evidence_history[-1].get("hint") == hint
            and evidence_history[-1].get("explicit") is False
        ):
            evidence_history[-1] = new_history
        else:
            evidence_history.append(new_history)
        meta["evidence_history"] = evidence_history[-50:]

        observation_count = int(data.get("observation_count", 1) or 1)
        confidence = _compute_preference_confidence(observation_count, penalty)
        status = _preference_status_for(observation_count, confidence, explicit=False)

        conflicts_for_current = self._apply_conflict_penalties(
            learning_id, conflict_group, polarity, signal, insight_id
        )
        if conflicts_for_current:
            existing_conflicts = list(meta.get("conflicts") or [])
            existing_conflicts.extend(conflicts_for_current)
            meta["conflicts"] = existing_conflicts[-20:]
            meta["review_required"] = True

        preference_type = _infer_preference_type(context_scope, status)
        source_ids = list(data.get("source_memory_ids") or [])
        if insight_id and insight_id not in source_ids:
            source_ids.append(insight_id)
        data["source_memory_ids"] = source_ids[-50:]

        tags = list(data.get("tags") or [])
        for tag in ("recommendation_feedback", signal, insight_type.lower()):
            if tag and tag not in tags:
                tags.append(tag)
        data["tags"] = tags[-50:]

        data["metadata"] = meta
        data["owner_id"] = self.owner_id
        data["learning_id"] = learning_id
        data["title"] = hint[:100]
        data["description"] = hint[:500]
        data["summary"] = f"Recommendation feedback ({signal}): {hint}"[:500]
        data["evidence"] = _sanitize_personalization_text(data.get("evidence", ""), 1000)
        data["preference_type"] = preference_type
        data["context_scope"] = context_scope
        data["observation_count"] = observation_count
        data["confidence"] = confidence
        data["strength"] = confidence
        data["status"] = status
        data["explicit_confirmation"] = False
        data["last_observed_at"] = now
        data["updated_at"] = now
        if status in ("CONFIRMED",):
            data["last_validated_at"] = now
        data["_v16_kind"] = "learned_preferences"
        self.v16_store.set_memory(self.owner_id, data)
        return {
            "learned": True,
            "preference_id": learning_id,
            "learning_id": learning_id,
            "signal": signal,
            "hint": hint,
            "explicit": explicit,
            "observation_count": observation_count,
            "confidence": confidence,
            "status": status,
            "preference_type": preference_type,
            "strength_class": _preference_strength_class(data),
            "review_required": bool(meta.get("review_required", False)),
            "conflicts": len(meta.get("conflicts") or []),
        }

    def _learn_from_recommendation_accepted(
        self, insight_id: str, reason: str = "", evidence: str = ""
    ) -> Dict[str, Any]:
        return self._learn_preference_from_insight(
            insight_id, "accepted", reason=reason, evidence=evidence
        )

    def _learn_from_recommendation_rejected(
        self, insight_id: str, reason: str = "", evidence: str = ""
    ) -> Dict[str, Any]:
        return self._learn_preference_from_insight(
            insight_id, "rejected", reason=reason, evidence=evidence
        )

    def _learn_from_recommendation_modified(
        self, insight_id: str, reason: str = "", evidence: str = ""
    ) -> Dict[str, Any]:
        return self._learn_preference_from_insight(
            insight_id, "modified", reason=reason, evidence=evidence
        )

    def _learn_from_recommendation_confirmed(
        self, insight_id: str, reason: str = "", evidence: str = ""
    ) -> Dict[str, Any]:
        return self._learn_preference_from_insight(
            insight_id, "confirmed", reason=reason, evidence=evidence
        )

    def _learn_from_recommendation_verified(
        self, insight_id: str, reason: str = "", evidence: str = ""
    ) -> Dict[str, Any]:
        return self._learn_preference_from_insight(
            insight_id, "verified", reason=reason, evidence=evidence
        )

    def record_explicit_preference(
        self,
        content: str = "",
        context: Optional[Dict[str, Any]] = None,
        reason: str = "",
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Store an explicit owner preference (never inferred from feedback)."""
        raw_content = content or kwargs.get("preference") or kwargs.get("preference_hint") or ""
        text = _sanitize_personalization_text(raw_content, 500)
        if not text:
            return {"recorded": False, "reason": "preference_content_required"}
        ctx = dict(context) if isinstance(context, dict) else {}
        target = {
            "goal_id": ctx.get("goal_id"),
            "task_id": ctx.get("task_id"),
            "project_id": ctx.get("project_id"),
            "related_entity_id": ctx.get("related_entity_id"),
            "related_entity_type": ctx.get("related_entity_type"),
        }
        if not target.get("related_entity_id"):
            if target.get("task_id"):
                target["related_entity_id"] = target["task_id"]
                target["related_entity_type"] = "task"
            elif target.get("goal_id"):
                target["related_entity_id"] = target["goal_id"]
                target["related_entity_type"] = "goal"
            elif target.get("project_id"):
                target["related_entity_id"] = target["project_id"]
                target["related_entity_type"] = "project"
        scope = str(ctx.get("context_scope") or ctx.get("scope") or "").upper()
        if scope not in ("GLOBAL", "PROJECT", "GOAL", "SESSION"):
            scope = self._context_scope_for_target(target)
        scope_key = self._target_scope_key(target)
        base_key = self._preference_engine._normalize_preference(text) or "owner_preference"
        pref_key = f"explicit::{scope_key}::{base_key}"
        safe_reason = _sanitize_personalization_text(reason, 300)
        now = time.time()
        lc = {
            "goal_id": target.get("goal_id"),
            "task_id": target.get("task_id"),
            "project_id": target.get("project_id"),
            "related_entity_id": target.get("related_entity_id"),
            "related_entity_type": target.get("related_entity_type"),
            "context_scope": scope,
            "reason": safe_reason,
            "source": "owner_explicit",
        }
        context_for_engine = dict(ctx)
        context_for_engine.update(lc)
        context_for_engine["source_memory_ids"] = []
        context_for_engine["tags"] = ["preference", "explicit", "owner_stated"]

        existing_raw: Optional[Dict[str, Any]] = None
        try:
            for raw in self.v16_store.list_learned_preferences(self.owner_id, limit=1000) or []:
                if not isinstance(raw, dict):
                    continue
                if raw.get("owner_id") and str(raw.get("owner_id")) != self.owner_id:
                    continue
                status = str(raw.get("status") or "OBSERVED").upper()
                if status in _INACTIVE_PREFERENCE_STATUSES or raw.get("superseded_by"):
                    continue
                meta = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
                if str(meta.get("pref_key") or "") == pref_key:
                    existing_raw = copy.deepcopy(raw)
                    break
        except Exception:
            existing_raw = None

        if existing_raw is not None:
            data = existing_raw
            data["observation_count"] = int(data.get("observation_count", 1) or 1) + 1
            data["first_observed_at"] = data.get("first_observed_at") or now
        else:
            try:
                created = self._preference_engine._create_preference(
                    self.owner_id, pref_key, text, context_for_engine,
                    "OWNER_EXPLICIT", True,
                )
            except Exception:
                return {"recorded": False, "reason": "preference_store_failed"}
            if created is None:
                return {"recorded": False, "reason": "preference_store_failed"}
            stored = self.v16_store.get_memory(self.owner_id, created.learning_id)
            data = copy.deepcopy(stored) if isinstance(stored, dict) else created.to_dict()
            data["first_observed_at"] = now

        meta = dict(data.get("metadata") or {})
        meta.update({
            "pref_key": pref_key,
            "base_pref_key": base_key,
            "display_hint": text,
            "scope_key": scope_key,
            "conflict_group": f"explicit::{scope_key}",
            "preference_type": "EXPLICIT",
            "polarity": 1,
            "signal": "explicit",
            "review_required": False,
            "confidence_penalty": 0.0,
        })
        signals = list(meta.get("signals") or [])
        signals.append({
            "signal": "explicit",
            "reason": safe_reason,
            "timestamp": now,
        })
        meta["signals"] = signals[-50:]
        meta["learning_context"] = lc
        data["metadata"] = meta
        data["owner_id"] = self.owner_id
        data["title"] = text[:100]
        data["description"] = text[:500]
        data["summary"] = f"Owner-stated preference: {text}"[:500]
        data["preference_type"] = "EXPLICIT"
        data["context_scope"] = scope
        data["provenance"] = "OWNER_EXPLICIT"
        data["explicit_confirmation"] = True
        data["confidence"] = 0.9
        data["strength"] = 0.9
        data["status"] = "EXPLICIT"
        data["last_observed_at"] = now
        data["updated_at"] = now
        if not data.get("first_observed_at"):
            data["first_observed_at"] = now
        if target.get("project_id"):
            data["project_id"] = target.get("project_id")
        if target.get("goal_id"):
            data["goal_id"] = target.get("goal_id")
        data["_v16_kind"] = "learned_preferences"
        self.v16_store.set_memory(self.owner_id, data)
        return {
            "recorded": True,
            "preference_id": data.get("learning_id"),
            "learning_id": data.get("learning_id"),
            "explicit": True,
            "status": "EXPLICIT",
            "confidence": 0.9,
            "strength_class": _preference_strength_class(data),
            "preference": _to_plain(data),
        }

    def disable_preference(self, learning_id: str, reason: str = "") -> Dict[str, Any]:
        """Soft-archive a learned preference without deleting its history."""
        if not learning_id:
            return {"disabled": False, "reason": "learning_id_required"}
        try:
            raw = self.v16_store.get_memory(self.owner_id, learning_id)
        except Exception:
            raw = None
        if not isinstance(raw, dict):
            return {"disabled": False, "reason": "not_found", "learning_id": learning_id}
        kind = raw.get("_v16_kind") or ("learned_preferences" if "learning_id" in raw else "")
        if kind != "learned_preferences":
            return {
                "disabled": False,
                "reason": "not_a_preference",
                "learning_id": learning_id,
            }
        status = str(raw.get("status") or "OBSERVED").upper()
        if status in _INACTIVE_PREFERENCE_STATUSES or raw.get("superseded_by"):
            return {
                "disabled": False,
                "reason": "already_inactive",
                "learning_id": learning_id,
                "status": status,
            }
        now = time.time()
        meta = dict(raw.get("metadata") or {})
        meta["disabled_reason"] = _sanitize_personalization_text(reason, 300)
        meta["disabled_at"] = now
        meta["disabled_by"] = "owner"
        updated = copy.deepcopy(raw)
        updated["status"] = "ARCHIVED"
        updated["updated_at"] = now
        updated["metadata"] = meta
        updated["_v16_kind"] = "learned_preferences"
        try:
            self.v16_store.set_memory(self.owner_id, updated)
        except Exception:
            return {"disabled": False, "reason": "persistence_error", "learning_id": learning_id}
        return {
            "disabled": True,
            "learning_id": learning_id,
            "preference_id": learning_id,
            "status": "ARCHIVED",
        }

    def reset_personalization(self, reason: str = "") -> Dict[str, Any]:
        """Soft-archive all active preferences, preserving historical records."""
        now = time.time()
        safe_reason = _sanitize_personalization_text(reason, 300)
        disabled_ids: List[str] = []
        try:
            raw_prefs = self.v16_store.list_learned_preferences(self.owner_id, limit=1000) or []
        except Exception:
            raw_prefs = []
        for raw in raw_prefs:
            if not isinstance(raw, dict):
                continue
            if raw.get("owner_id") and str(raw.get("owner_id")) != self.owner_id:
                continue
            status = str(raw.get("status") or "OBSERVED").upper()
            if status not in _ACTIVE_PREFERENCE_STATUSES or raw.get("superseded_by"):
                continue
            learning_id = str(raw.get("learning_id") or "")
            if not learning_id:
                continue
            meta = dict(raw.get("metadata") or {})
            meta["reset_reason"] = safe_reason
            meta["reset_at"] = now
            meta["reset_by"] = "owner"
            updated = copy.deepcopy(raw)
            updated["status"] = "ARCHIVED"
            updated["updated_at"] = now
            updated["metadata"] = meta
            updated["_v16_kind"] = "learned_preferences"
            try:
                self.v16_store.set_memory(self.owner_id, updated)
                disabled_ids.append(learning_id)
            except Exception:
                continue
        return {
            "reset": True,
            "disabled_count": len(disabled_ids),
            "preference_ids": disabled_ids,
            "reason": safe_reason,
        }

    def apply_preference_decay(self) -> Dict[str, Any]:
        """Run bounded contextual TTL decay + V16.1 validation for preferences."""
        now = time.time()
        contextual_stale = 0
        contextual_archived = 0
        protected_snapshots: Dict[str, Dict[str, Any]] = {}
        try:
            raw_prefs = self.v16_store.list_learned_preferences(self.owner_id, limit=1000) or []
        except Exception:
            raw_prefs = []

        for raw in raw_prefs:
            if not isinstance(raw, dict):
                continue
            if raw.get("owner_id") and str(raw.get("owner_id")) != self.owner_id:
                continue
            learning_id = str(raw.get("learning_id") or "")
            if not learning_id:
                continue
            if _is_explicit_preference_record(raw):
                protected_snapshots[learning_id] = copy.deepcopy(raw)
                continue
            status = str(raw.get("status") or "OBSERVED").upper()
            if status in _INACTIVE_PREFERENCE_STATUSES or raw.get("superseded_by"):
                continue
            scope = str(raw.get("context_scope") or "GLOBAL").upper()
            ttl_days = _CONTEXTUAL_TTL_DAYS.get(scope)
            if ttl_days is None:
                continue
            last = (
                _parse_ts(raw.get("last_observed_at"))
                or _parse_ts(raw.get("updated_at"))
                or _parse_ts(raw.get("created_at"))
            )
            if last is None:
                continue
            age_days = (now - last) / 86400
            new_status: Optional[str] = None
            if status in ("OBSERVED", "REPEATED") and age_days > ttl_days:
                new_status = "STALE"
                contextual_stale += 1
            elif status == "CONFIRMED" and age_days > ttl_days * 2:
                new_status = "ARCHIVED"
                contextual_archived += 1
            if new_status:
                updated = copy.deepcopy(raw)
                updated["status"] = new_status
                updated["updated_at"] = now
                meta = dict(updated.get("metadata") or {})
                meta["decay_reason"] = f"contextual_ttl_{scope.lower()}"
                meta["decay_checked_at"] = now
                updated["metadata"] = meta
                updated["_v16_kind"] = "learned_preferences"
                try:
                    self.v16_store.set_memory(self.owner_id, updated)
                except Exception:
                    pass

        try:
            engine_stats = _to_plain(
                self._decay_engine.validate_kind(self.owner_id, "learned_preferences")
            )
        except Exception:
            engine_stats = {
                "checked": 0,
                "expired": 0,
                "stale": 0,
                "archived": 0,
                "superseded": 0,
                "confidence_recalculated": 0,
            }
        result = {
            "checked": int(engine_stats.get("checked", 0) or 0),
            "expired": int(engine_stats.get("expired", 0) or 0),
            "stale": int(engine_stats.get("stale", 0) or 0) + contextual_stale,
            "archived": int(engine_stats.get("archived", 0) or 0) + contextual_archived,
            "superseded": int(engine_stats.get("superseded", 0) or 0),
            "confidence_recalculated": int(engine_stats.get("confidence_recalculated", 0) or 0),
        }

        # Explicit/correction preferences are protected from automatic decay.
        for learning_id, snapshot in protected_snapshots.items():
            try:
                current = self.v16_store.get_memory(self.owner_id, learning_id)
            except Exception:
                current = None
            if not isinstance(current, dict):
                continue
            changed = False
            for field in (
                "status", "confidence", "strength", "updated_at",
                "last_validated_at", "superseded_by", "preference_type",
                "explicit_confirmation", "provenance",
            ):
                if current.get(field) != snapshot.get(field):
                    current[field] = snapshot.get(field)
                    changed = True
            if changed:
                current["_v16_kind"] = "learned_preferences"
                try:
                    self.v16_store.set_memory(self.owner_id, current)
                except Exception:
                    pass

        # Keep inferred preference confidence deterministic after engine recalc.
        try:
            refreshed = self.v16_store.list_learned_preferences(self.owner_id, limit=1000) or []
        except Exception:
            refreshed = []
        for raw in refreshed:
            if not isinstance(raw, dict):
                continue
            if raw.get("owner_id") and str(raw.get("owner_id")) != self.owner_id:
                continue
            if _is_explicit_preference_record(raw):
                continue
            status = str(raw.get("status") or "OBSERVED").upper()
            if status not in _ACTIVE_PREFERENCE_STATUSES:
                continue
            meta = dict(raw.get("metadata") or {})
            try:
                penalty = float(meta.get("confidence_penalty", 0.0) or 0.0)
            except (TypeError, ValueError):
                penalty = 0.0
            observations = int(raw.get("observation_count", 1) or 1)
            expected = _compute_preference_confidence(observations, penalty)
            if abs(float(raw.get("confidence", 0.0) or 0.0) - expected) > 0.0001:
                updated = copy.deepcopy(raw)
                updated["confidence"] = expected
                updated["strength"] = expected
                updated["_v16_kind"] = "learned_preferences"
                try:
                    self.v16_store.set_memory(self.owner_id, updated)
                except Exception:
                    pass
        return result

    def apply_owner_correction(
        self,
        target_learning_id: str,
        corrected_content: str,
        reason: str = "",
        target_type: str = "PREFERENCE",
    ) -> Dict[str, Any]:
        """Apply an explicit owner correction, superseding the target learning."""
        corrected = _sanitize_personalization_text(corrected_content, 1000)
        if not corrected:
            return {
                "applied": False,
                "reason": "corrected_content_required",
                "target_learning_id": target_learning_id,
            }
        try:
            target = self.v16_store.get_memory(self.owner_id, target_learning_id)
        except Exception:
            target = None
        if not isinstance(target, dict):
            return {
                "applied": False,
                "reason": "target_not_found",
                "target_learning_id": target_learning_id,
            }
        target_kind = target.get("_v16_kind") or ""
        if not target_kind:
            if "lesson_id" in target:
                target_kind = "execution_lessons"
            elif "pattern_id" in target:
                target_kind = "behavioral_patterns"
            elif "learning_id" in target:
                target_kind = "learned_preferences"
        meta = target.get("metadata") if isinstance(target.get("metadata"), dict) else {}
        lc = meta.get("learning_context") if isinstance(meta.get("learning_context"), dict) else {}
        effective_target_type = target_type or {
            "behavioral_patterns": "PATTERN",
            "execution_lessons": "LESSON",
            "learned_preferences": "PREFERENCE",
            "learned_items": "ASSUMPTION",
        }.get(target_kind, "PREFERENCE")
        if str(effective_target_type).upper() == "PREFERENCE" and target_kind == "behavioral_patterns":
            effective_target_type = "PATTERN"
        original_content = _sanitize_personalization_text(
            target.get("description") or target.get("title") or target.get("pattern") or "",
            1000,
        )
        safe_reason = _sanitize_personalization_text(reason, 500)
        tags = list(dict.fromkeys(
            list(lc.get("tags", []) or [])
            + list(target.get("context_tags", []) or [])
        ))
        corr_meta: Dict[str, Any] = {
            "target_kind": target_kind,
            "source": "owner_correction",
        }
        insight_ids: List[str] = []
        if lc.get("insight_id"):
            insight_ids.append(str(lc.get("insight_id")))
        if meta.get("insight_id"):
            insight_ids.append(str(meta.get("insight_id")))
        for sig in (meta.get("signals") or []):
            if isinstance(sig, dict) and sig.get("insight_id"):
                insight_ids.append(str(sig.get("insight_id")))
        insight_ids = list(dict.fromkeys(i for i in insight_ids if i))
        if insight_ids:
            corr_meta["insight_ids"] = insight_ids[-20:]
            corr_meta["insight_id"] = insight_ids[-1]
        for extra_key in ("event_id", "scope_key", "conflict_group", "signal"):
            value = lc.get(extra_key) or meta.get(extra_key)
            if value:
                corr_meta[extra_key] = value
        correction = UserCorrection(
            correction_id=f"corr_{uuid.uuid4().hex[:12]}",
            owner_id=self.owner_id,
            target_learning_id=target_learning_id,
            target_type=str(effective_target_type).upper(),
            original_content=original_content,
            corrected_content=corrected,
            correction_reason=safe_reason,
            project_id=target.get("project_id") or lc.get("project_id"),
            goal_id=target.get("goal_id") or lc.get("goal_id"),
            context_tags=tags,
            explicit=True,
            confidence=1.0,
            verified=True,
            created_at=time.time(),
            metadata=corr_meta,
        )
        try:
            new_pref = self._preference_engine.learn_from_correction(
                self.owner_id, correction
            )
        except Exception:
            return {
                "applied": False,
                "reason": "correction_failed",
                "target_learning_id": target_learning_id,
            }
        if new_pref is None:
            return {
                "applied": False,
                "reason": "correction_failed",
                "target_learning_id": target_learning_id,
                "correction_id": correction.correction_id,
            }
        stored_new = self.v16_store.get_memory(self.owner_id, new_pref.learning_id)
        new_plain = _to_plain(stored_new if isinstance(stored_new, dict) else new_pref.to_dict())
        try:
            old_after = self.v16_store.get_memory(self.owner_id, target_learning_id) or {}
            old_status = old_after.get("status", "UNKNOWN")
        except Exception:
            old_status = "UNKNOWN"
        return {
            "applied": True,
            "correction_id": correction.correction_id,
            "superseded_learning_id": target_learning_id,
            "new_preference_id": new_pref.learning_id,
            "new_learning_id": new_pref.learning_id,
            "new_preference": new_plain,
            "old_status": old_status,
        }

    # -- V18.2.2 Execution-outcome & recommendation-feedback learning --

    def _collect_negative_recommendation_events(self) -> List[Dict[str, Any]]:
        """Collect owner-scoped rejected/ignored recommendation event evidence."""
        try:
            insights = self.v15_store.list_insights(self.owner_id) or []
        except Exception:
            insights = []
        tasks: Dict[str, Any] = {}
        try:
            for task in (self.v15_store.list_tasks(self.owner_id) or []):
                task_id = _field(task, "task_id")
                if task_id:
                    tasks[str(task_id)] = task
        except Exception:
            tasks = {}

        events: List[Dict[str, Any]] = []
        seen_event_keys = set()
        for insight in insights:
            if not isinstance(insight, dict):
                continue
            if insight.get("owner_id") and str(insight.get("owner_id")) != self.owner_id:
                continue
            if str(insight.get("source") or "").strip().lower() == "execution_lessons":
                continue
            insight_id = str(insight.get("insight_id") or "")
            if not insight_id:
                continue
            insight_type = str(
                _enum_value(insight.get("insight_type")) or "UNKNOWN"
            ).upper()
            target = self._insight_target_info(insight)
            task_ids: List[str] = []
            if target.get("task_id"):
                task_ids.append(str(target.get("task_id")))
            if (
                str(target.get("related_entity_type") or "").lower() == "task"
                and target.get("related_entity_id")
            ):
                task_ids.append(str(target.get("related_entity_id")))
            if insight.get("task_id"):
                task_ids.append(str(insight.get("task_id")))
            task_ids = list(dict.fromkeys(t for t in task_ids if t))
            completed_task_id = None
            for task_id in task_ids:
                task = tasks.get(task_id)
                if task is None:
                    continue
                status = str(_field(task, "status", "") or "").upper()
                if status in ("COMPLETED", "DONE", "SUCCESS"):
                    completed_task_id = task_id
                    break
            project_id = target.get("project_id")
            if not project_id:
                for task_id in task_ids:
                    task = tasks.get(task_id)
                    if task is not None and _field(task, "project_id"):
                        project_id = _field(task, "project_id")
                        break

            if completed_task_id:
                failure_key = f"completed_task:{completed_task_id}"
            elif insight_type == "TASK_BLOCKED":
                blocked_id = (
                    target.get("goal_id")
                    or target.get("related_entity_id")
                    or target.get("task_id")
                    or "unknown"
                )
                failure_key = f"blocked_task:{blocked_id}"
            else:
                failure_key = f"category:{insight_type}"
            failure_key = _sanitize_personalization_text(failure_key, 160)

            eff = _normalize_effectiveness(insight.get("effectiveness"))
            raw_log = eff.get("event_log", []) or []
            for idx, event in enumerate(raw_log):
                if not isinstance(event, dict):
                    continue
                feedback_type = _canonical_feedback_type(
                    event.get("feedback_type") or event.get("raw_feedback_type")
                )
                if feedback_type not in ("REJECTED", "IGNORED"):
                    continue
                event_id = str(event.get("event_id") or "")
                event_key = event_id or (
                    f"{insight_id}:{feedback_type}:{event.get('timestamp', 0)}:{idx}"
                )
                if event_key in seen_event_keys:
                    continue
                seen_event_keys.add(event_key)
                events.append({
                    "event_key": event_key,
                    "event_id": event_id,
                    "insight_id": insight_id,
                    "insight_type": insight_type,
                    "feedback_type": feedback_type,
                    "reason": _sanitize_personalization_text(event.get("reason"), 300),
                    "evidence": _sanitize_personalization_text(event.get("evidence"), 300),
                    "timestamp": float(event.get("timestamp", 0) or 0),
                    "failure_key": failure_key,
                    "task_id": completed_task_id or (task_ids[0] if task_ids else None),
                    "project_id": project_id,
                    "goal_id": target.get("goal_id"),
                    "source_title": _sanitize_personalization_text(
                        insight.get("title"), 160
                    ),
                })
        return events

    def _build_recommendation_failure_lesson(
        self,
        failure_key: str,
        events: List[Dict[str, Any]],
        correction_ids: Optional[List[str]] = None,
        corrected_content: str = "",
    ) -> Dict[str, Any]:
        """Build an unverified failure-pattern lesson from feedback evidence."""
        correction_ids = sorted({str(c) for c in (correction_ids or []) if c})
        event_keys = sorted({str(e.get("event_key")) for e in events if e.get("event_key")})
        insight_ids = sorted({str(e.get("insight_id")) for e in events if e.get("insight_id")})
        insight_types = sorted({str(e.get("insight_type")) for e in events if e.get("insight_type")})
        feedback_types = sorted({str(e.get("feedback_type")) for e in events if e.get("feedback_type")})
        if correction_ids:
            feedback_types = sorted(set(feedback_types) | {"CORRECTION"})
        project_ids = sorted({str(e.get("project_id")) for e in events if e.get("project_id")})
        source_record_ids = list(event_keys) + [f"correction:{cid}" for cid in correction_ids]
        evidence_count = len(event_keys) + len(correction_ids)
        now = time.time()

        if failure_key.startswith("explicit_feedback:"):
            title = "Explicit correction after negative recommendation feedback"
            description = (
                f"Owner correction plus {len(event_keys)} negative feedback event(s) "
                f"for {failure_key}; recommendation feedback only, not verified execution."
            )
        elif failure_key.startswith("completed_task:"):
            task_id = failure_key.split(":", 1)[1]
            title = f"Recommendation failed for completed task {task_id}"
            description = (
                f"{len(event_keys)} negative recommendation feedback event(s) linked to "
                f"completed task {task_id}; not verified execution."
            )
        elif failure_key.startswith("blocked_task:"):
            blocked_id = failure_key.split(":", 1)[1]
            title = f"Recommendation feedback pattern for blocked task {blocked_id}"
            description = (
                f"{len(event_keys)} negative recommendation feedback event(s) for "
                f"blocked task/goal {blocked_id}; not verified execution."
            )
        else:
            suffix = failure_key.split(":", 1)[1] if ":" in failure_key else failure_key
            title = f"Recommendation feedback pattern: {suffix}"
            description = (
                f"{len(event_keys)} negative recommendation feedback event(s) for "
                f"{suffix}; not verified execution."
            )

        avoidances: List[str] = []
        if corrected_content:
            avoidances.append(
                f"Owner correction: {_sanitize_personalization_text(corrected_content, 240)}"
            )
        for event in sorted(events, key=lambda e: float(e.get("timestamp", 0) or 0), reverse=True):
            note = event.get("reason") or event.get("evidence")
            if note:
                avoidances.append(
                    f"{event.get('feedback_type')} {event.get('insight_type')}: {note}"[:280]
                )
            if len(avoidances) >= 8:
                break
        if not avoidances:
            avoidances = [
                f"Avoid repeating negative recommendation pattern for {failure_key}"
            ]

        project_id = project_ids[0] if project_ids else None
        confidence = round(min(0.75, 0.45 + 0.1 * max(1, evidence_count)), 4)
        metadata: Dict[str, Any] = {
            "lesson_scope": "recommendation",
            "failure_key": failure_key,
            "source_record_ids": source_record_ids,
            "source_feedback_events": event_keys,
            "insight_ids": insight_ids,
            "feedback_types": feedback_types,
            "correction_ids": correction_ids,
            "evidence_count": evidence_count,
            "insight_types": insight_types,
            "project_ids": project_ids,
            "verification_warning": (
                "Recommendation feedback evidence only; not verified execution evidence."
            ),
        }
        return {
            "lesson_id": "",
            "owner_id": self.owner_id,
            "title": title[:200],
            "description": description[:500],
            "summary": description[:500],
            "lesson_type": "FAILURE_PATTERN",
            "execution_ids": [],
            "execution_count": 0,
            "successful_count": 0,
            "failed_count": 0,
            "pattern": (
                f"Negative recommendation feedback ({', '.join(feedback_types)}) "
                f"for {failure_key}"
            )[:500],
            "conditions": [
                f"failure_key={failure_key}",
                f"insight_types={','.join(insight_types)}",
                f"feedback_types={','.join(feedback_types)}",
                "recommendation_feedback_only",
                "not_verified_execution_evidence",
            ],
            "actions": [
                "Avoid repeating this recommendation pattern without new evidence"
            ],
            "avoidances": avoidances,
            "confidence": confidence,
            "status": "OBSERVED",
            "verified": False,
            "verification_source": "recommendation feedback evidence (not verified execution)",
            "project_id": project_id,
            "domain": f"recommendation_failure:{failure_key}",
            "context_tags": list(dict.fromkeys(
                ["recommendation_failure", failure_key] + [t.lower() for t in insight_types]
            ))[:12],
            "tags": list(dict.fromkeys(
                ["lesson", "failure", "recommendation", "unverified"]
                + [t.lower() for t in insight_types]
            ))[:12],
            "created_at": now,
            "updated_at": now,
            "metadata": metadata,
        }

    def _upsert_recommendation_lesson(self, lesson: Dict[str, Any]) -> Dict[str, Any]:
        """Store or merge a recommendation-failure lesson without evidence inflation."""
        meta = lesson.get("metadata") if isinstance(lesson.get("metadata"), dict) else {}
        failure_key = str(meta.get("failure_key") or "")
        domain = str(lesson.get("domain") or "")
        try:
            existing_lessons = self.v16_store.list_execution_lessons(
                self.owner_id, limit=1000
            ) or []
        except Exception:
            existing_lessons = []
        existing: Optional[Dict[str, Any]] = None
        for raw in existing_lessons:
            if not isinstance(raw, dict):
                continue
            if raw.get("owner_id") and str(raw.get("owner_id")) != self.owner_id:
                continue
            raw_meta = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
            if (
                str(raw_meta.get("lesson_scope") or "") == "recommendation"
                and str(raw_meta.get("failure_key") or "") == failure_key
            ) or (
                str(raw.get("domain") or "") == domain
                and str(raw_meta.get("lesson_scope") or "") == "recommendation"
            ):
                existing = copy.deepcopy(raw)
                break

        now = time.time()
        if existing is not None:
            old_meta = existing.get("metadata") if isinstance(existing.get("metadata"), dict) else {}
            merged_event_keys = sorted(set(
                list(old_meta.get("source_feedback_events") or [])
                + list(meta.get("source_feedback_events") or [])
            ))
            merged_record_ids = sorted(set(
                list(old_meta.get("source_record_ids") or [])
                + list(meta.get("source_record_ids") or [])
            ))
            merged_insight_ids = sorted(set(
                list(old_meta.get("insight_ids") or [])
                + list(meta.get("insight_ids") or [])
            ))
            merged_feedback_types = sorted(set(
                list(old_meta.get("feedback_types") or [])
                + list(meta.get("feedback_types") or [])
            ))
            merged_correction_ids = sorted(set(
                list(old_meta.get("correction_ids") or [])
                + list(meta.get("correction_ids") or [])
            ))
            merged_meta = dict(old_meta)
            merged_meta.update(meta)
            merged_meta.update({
                "lesson_scope": "recommendation",
                "failure_key": failure_key,
                "source_feedback_events": merged_event_keys,
                "source_record_ids": merged_record_ids,
                "insight_ids": merged_insight_ids,
                "feedback_types": merged_feedback_types,
                "correction_ids": merged_correction_ids,
                "evidence_count": len(merged_event_keys) + len(merged_correction_ids),
            })
            existing["metadata"] = merged_meta
            existing["title"] = lesson.get("title") or existing.get("title", "")
            existing["description"] = lesson.get("description") or existing.get("description", "")
            existing["summary"] = lesson.get("summary") or existing.get("summary", "")
            existing["pattern"] = lesson.get("pattern") or existing.get("pattern", "")
            existing["conditions"] = lesson.get("conditions") or existing.get("conditions", [])
            existing["actions"] = lesson.get("actions") or existing.get("actions", [])
            existing["avoidances"] = list(dict.fromkeys(
                list(lesson.get("avoidances") or []) + list(existing.get("avoidances") or [])
            ))[:12]
            existing["lesson_type"] = "FAILURE_PATTERN"
            existing["execution_ids"] = []
            existing["execution_count"] = 0
            existing["successful_count"] = 0
            existing["failed_count"] = 0
            existing["confidence"] = round(
                min(0.75, 0.45 + 0.1 * max(1, len(merged_event_keys) + len(merged_correction_ids))),
                4,
            )
            existing["status"] = "OBSERVED"
            existing["verified"] = False
            existing["verification_source"] = "recommendation feedback evidence (not verified execution)"
            existing["project_id"] = lesson.get("project_id") or existing.get("project_id")
            existing["updated_at"] = now
            existing["owner_id"] = self.owner_id
            existing["_v16_kind"] = "execution_lessons"
            try:
                self.v16_store.set_memory(self.owner_id, existing)
            except Exception:
                pass
            return _to_plain(existing)

        created = copy.deepcopy(lesson)
        created["lesson_id"] = f"les_{uuid.uuid4().hex[:12]}"
        created["owner_id"] = self.owner_id
        created["created_at"] = created.get("created_at") or now
        created["updated_at"] = now
        created["_v16_kind"] = "execution_lessons"
        try:
            self.v16_store.set_memory(self.owner_id, created)
        except Exception:
            pass
        return _to_plain(created)

    def learn_from_recommendation_failures(
        self,
        min_evidence: int = 2,
    ) -> List[Dict[str, Any]]:
        """Learn unverified failure lessons from rejected/ignored recommendations."""
        try:
            threshold = max(2, int(min_evidence or 2))
        except (TypeError, ValueError):
            threshold = 2
        events = self._collect_negative_recommendation_events()
        if not events:
            return []
        results: List[Dict[str, Any]] = []
        seen_lesson_ids = set()

        groups: Dict[str, List[Dict[str, Any]]] = {}
        for event in events:
            groups.setdefault(str(event.get("failure_key") or ""), []).append(event)
        for failure_key in sorted(groups):
            group_events = groups[failure_key]
            if len(group_events) < threshold:
                continue
            lesson = self._build_recommendation_failure_lesson(failure_key, group_events)
            stored = self._upsert_recommendation_lesson(lesson)
            lesson_id = str(stored.get("lesson_id") or "")
            if lesson_id and lesson_id not in seen_lesson_ids:
                seen_lesson_ids.add(lesson_id)
                results.append(stored)

        try:
            corrections = self.v16_store.list_user_corrections(self.owner_id, limit=500) or []
        except Exception:
            corrections = []
        events_by_insight: Dict[str, List[Dict[str, Any]]] = {}
        for event in events:
            events_by_insight.setdefault(str(event.get("insight_id") or ""), []).append(event)

        for correction in corrections:
            if not isinstance(correction, dict):
                continue
            correction_id = str(correction.get("correction_id") or "")
            if not correction_id:
                continue
            if correction.get("owner_id") and str(correction.get("owner_id")) != self.owner_id:
                continue
            cmeta = correction.get("metadata") if isinstance(correction.get("metadata"), dict) else {}
            candidate_insight_ids: List[str] = []
            for key in ("insight_id", "source_insight_id", "failed_insight_id", "target_insight_id"):
                if cmeta.get(key):
                    candidate_insight_ids.append(str(cmeta.get(key)))
            for key in ("insight_ids", "source_insight_ids", "target_insight_ids"):
                value = cmeta.get(key)
                if isinstance(value, list):
                    candidate_insight_ids.extend(str(v) for v in value if v)
                elif value:
                    candidate_insight_ids.append(str(value))
            if correction.get("insight_id"):
                candidate_insight_ids.append(str(correction.get("insight_id")))
            target_learning_id = str(correction.get("target_learning_id") or "")
            if target_learning_id in events_by_insight:
                candidate_insight_ids.append(target_learning_id)
            if target_learning_id:
                try:
                    target = self.v16_store.get_memory(self.owner_id, target_learning_id)
                except Exception:
                    target = None
                if isinstance(target, dict):
                    tmeta = target.get("metadata") if isinstance(target.get("metadata"), dict) else {}
                    tlc = tmeta.get("learning_context") if isinstance(tmeta.get("learning_context"), dict) else {}
                    for source in (tmeta, tlc):
                        if source.get("insight_id"):
                            candidate_insight_ids.append(str(source.get("insight_id")))
                    for sig in (tmeta.get("signals") or []):
                        if isinstance(sig, dict) and sig.get("insight_id"):
                            candidate_insight_ids.append(str(sig.get("insight_id")))
            for tag in (correction.get("context_tags") or []):
                if str(tag) in events_by_insight:
                    candidate_insight_ids.append(str(tag))
            candidate_insight_ids = list(dict.fromkeys(i for i in candidate_insight_ids if i))
            if not candidate_insight_ids:
                continue

            matching_events: List[Dict[str, Any]] = []
            seen_event_keys = set()
            for insight_id in candidate_insight_ids:
                for event in events_by_insight.get(insight_id, []):
                    event_key = str(event.get("event_key") or "")
                    if event_key and event_key not in seen_event_keys:
                        seen_event_keys.add(event_key)
                        matching_events.append(event)
            if not matching_events:
                continue
            if 1 + len(matching_events) < threshold:
                continue
            failure_key = f"explicit_feedback:{correction_id}"
            lesson = self._build_recommendation_failure_lesson(
                failure_key,
                matching_events,
                correction_ids=[correction_id],
                corrected_content=str(correction.get("corrected_content") or ""),
            )
            stored = self._upsert_recommendation_lesson(lesson)
            lesson_id = str(stored.get("lesson_id") or "")
            if lesson_id and lesson_id not in seen_lesson_ids:
                seen_lesson_ids.add(lesson_id)
                results.append(stored)
        return results

    def learn_from_execution_outcomes(self, min_executions: int = 2) -> List[Dict[str, Any]]:
        """Extract verified execution lessons + unverified recommendation lessons."""
        try:
            threshold = max(2, int(min_executions or 2))
        except (TypeError, ValueError):
            threshold = 2
        result: List[Dict[str, Any]] = []
        seen_ids = set()
        try:
            lessons = self._lesson_engine.extract_lessons(
                self.owner_id, min_executions=threshold
            )
        except Exception:
            lessons = []
        for lesson in lessons or []:
            plain = _to_plain(lesson if isinstance(lesson, dict) else lesson.to_dict())
            lesson_id = str(plain.get("lesson_id") or "")
            if lesson_id and lesson_id in seen_ids:
                continue
            if lesson_id:
                seen_ids.add(lesson_id)
            result.append(plain)
        try:
            recommendation_lessons = self.learn_from_recommendation_failures(
                min_evidence=threshold
            )
        except Exception:
            recommendation_lessons = []
        for lesson in recommendation_lessons:
            plain = _to_plain(lesson)
            lesson_id = str(plain.get("lesson_id") or "")
            if lesson_id and lesson_id in seen_ids:
                continue
            if lesson_id:
                seen_ids.add(lesson_id)
            result.append(plain)
        return result

    # -- V18.2.2 Personalization transparency --

    def get_personalization_transparency(self) -> Dict[str, Any]:
        """Explain what personalization data exists and how it is used."""
        active_preferences = self._get_learned_recommendation_preferences(self.owner_id)
        active_ids = {
            str(p.get("learning_id") or p.get("preference_id") or "")
            for p in active_preferences
        }
        try:
            all_preferences = self.v16_store.list_learned_preferences(
                self.owner_id, limit=1000
            ) or []
        except Exception:
            all_preferences = []
        total_preference_count = 0
        for raw in all_preferences:
            if not isinstance(raw, dict):
                continue
            if raw.get("owner_id") and str(raw.get("owner_id")) != self.owner_id:
                continue
            total_preference_count += 1
        try:
            corrections = self.v16_store.list_user_corrections(self.owner_id, limit=10) or []
        except Exception:
            corrections = []
        clean_corrections: List[Dict[str, Any]] = []
        for correction in corrections:
            if not isinstance(correction, dict):
                continue
            plain = _to_plain(correction)
            for field, limit in (
                ("original_content", 500), ("corrected_content", 500),
                ("correction_reason", 300),
            ):
                if field in plain:
                    plain[field] = _sanitize_personalization_text(plain.get(field), limit)
            clean_corrections.append(plain)
        try:
            effectiveness = self.get_recommendation_effectiveness()
        except Exception:
            effectiveness = {}
        try:
            adaptive = self.get_adaptive_priority_adjustments()
        except Exception:
            adaptive = {}
        recommendation_lessons: List[Dict[str, Any]] = []
        try:
            raw_lessons = self.v16_store.list_execution_lessons(self.owner_id, limit=1000) or []
        except Exception:
            raw_lessons = []
        for raw in raw_lessons:
            if not isinstance(raw, dict):
                continue
            if raw.get("owner_id") and str(raw.get("owner_id")) != self.owner_id:
                continue
            meta = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
            if str(meta.get("lesson_scope") or "") != "recommendation":
                continue
            plain = _to_plain(raw)
            recommendation_lessons.append({
                "lesson_id": plain.get("lesson_id"),
                "title": _sanitize_personalization_text(plain.get("title"), 200),
                "description": _sanitize_personalization_text(plain.get("description"), 500),
                "lesson_type": plain.get("lesson_type"),
                "status": plain.get("status"),
                "confidence": plain.get("confidence"),
                "verified": bool(plain.get("verified", False)),
                "verification_source": _sanitize_personalization_text(
                    plain.get("verification_source"), 200
                ),
                "failure_key": _sanitize_personalization_text(meta.get("failure_key"), 160),
                "insight_ids": list(meta.get("insight_ids") or []),
                "feedback_types": list(meta.get("feedback_types") or []),
                "evidence_count": int(meta.get("evidence_count", 0) or 0),
                "source_feedback_events": list(meta.get("source_feedback_events") or []),
                "execution_count": int(plain.get("execution_count", 0) or 0),
            })
        recommendation_lessons.sort(
            key=lambda l: float(l.get("confidence", 0.0) or 0.0), reverse=True
        )
        recommendation_lessons = recommendation_lessons[:20]
        return {
            "owner_id": self.owner_id,
            "active_preferences": _to_plain(active_preferences),
            "total_preference_count": total_preference_count,
            "inactive_preference_count": max(
                0, total_preference_count - len(active_ids)
            ),
            "recommendation_effectiveness": _to_plain(effectiveness),
            "adaptive_priority_adjustments": _to_plain(adaptive),
            "recent_corrections": clean_corrections,
            "recommendation_lessons": recommendation_lessons,
            "decay_policy_days": dict(_PREFERENCE_TTL_DAYS),
            "contextual_decay_policy_days": dict(_CONTEXTUAL_TTL_DAYS),
            "notes": [
                "Personalization data is owner-scoped.",
                "A single observation does not trigger adaptive priority changes.",
                "Adaptive priority adjustments are bounded and explainable.",
                "Recommendation acceptance is not treated as verified success.",
                "Owner corrections supersede the corrected learning item.",
                "Explicit owner preferences are protected from automatic decay.",
                "Recommendation-failure lessons are unverified feedback evidence, not verified execution.",
                "Disabling/resetting personalization soft-archives preferences and preserves history.",
            ],
        }

    def get_personalization_prompt_block(
        self,
        mode: str = "STANDARD",
        max_chars: int = 900,
    ) -> str:
        """Return a bounded read-only advisory block; FAST mode returns empty."""
        try:
            limit = max(0, int(max_chars))
        except (TypeError, ValueError):
            limit = 900
        if limit <= 0:
            return ""
        try:
            mode_enum = self._mode_to_enum(mode)
        except Exception:
            mode_enum = ReasoningMode.STANDARD
        if mode_enum == ReasoningMode.FAST:
            return ""
        max_items = 5 if mode_enum == ReasoningMode.STANDARD else 8
        try:
            prefs = self._get_learned_recommendation_preferences(self.owner_id)
        except Exception:
            prefs = []
        try:
            adjustments = self.get_adaptive_priority_adjustments()
        except Exception:
            adjustments = {}

        def _safe(value: Any, max_len: int) -> str:
            return _sanitize_personalization_text(value, max_len).replace(
                "<", "("
            ).replace(">", ")")

        lines = [
            '<personalization_context advisory="true" authoritative="false">',
            "NOTICE: Read-only personalization guidance. It never authorizes actions, "
            "never changes task status, and never overrides safety, approval, or Cost Guard requirements.",
        ]
        if prefs:
            lines.append("Active learned preferences (owner-scoped, soft guidance only):")
            for pref in prefs[:max_items]:
                title = _safe(pref.get("title") or pref.get("description") or "", 140)
                if not title:
                    continue
                lines.append(
                    f"- {title} (confidence={float(pref.get('confidence', 0.0) or 0.0):.2f}; "
                    f"status={_safe(pref.get('status', 'OBSERVED'), 24)}; "
                    f"scope={_safe(pref.get('context_scope', 'GLOBAL'), 16)}; "
                    f"strength={_safe(pref.get('strength_class', 'weak_inference'), 32)})"
                )
        else:
            lines.append("Active learned preferences: none.")
        if adjustments:
            lines.append("Bounded adaptive priority adjustments (max +/-0.15, explainable):")
            entries = list(adjustments.items())
            entries.sort(
                key=lambda kv: (
                    -abs(float((kv[1] or {}).get("adjustment", 0.0) or 0.0)),
                    str(kv[0]),
                )
            )
            for target_id, info in entries[:max_items]:
                if not isinstance(info, dict):
                    continue
                adjustment = float(info.get("adjustment", 0.0) or 0.0)
                reasons = info.get("reasons") if isinstance(info.get("reasons"), list) else []
                reason_text = "; ".join(_safe(r, 120) for r in reasons[:3])
                lines.append(
                    f"- {_safe(target_id, 80)}: {adjustment:+.2f} "
                    f"({reason_text or 'bounded preference signal'})"
                )
        else:
            lines.append("Bounded adaptive priority adjustments: none.")
        lines.append("</personalization_context>")
        text = "\n".join(lines)
        if len(text) > limit:
            if limit <= 3:
                return text[:limit]
            return text[: limit - 3].rstrip() + "..."
        return text

    # -- V16 Advanced Memory Intelligence context --

    def _collect_v16_context(self) -> Dict[str, Any]:
        """Collect context from V16 Advanced Memory Intelligence store."""
        try:
            v16_memories = self.v16_store.list_consolidated_memories(self.owner_id, limit=50) or []
        except Exception:
            v16_memories = []
        try:
            entity_resolutions = self.v16_store.list_entity_resolutions(self.owner_id, limit=50) or []
        except Exception:
            entity_resolutions = []
        try:
            cross_session_syntheses = self.v16_store.list_cross_session_syntheses(self.owner_id, limit=30) or []
        except Exception:
            cross_session_syntheses = []
        try:
            learned_preferences = self._get_learned_recommendation_preferences(self.owner_id)
        except Exception:
            learned_preferences = []
        try:
            behavioral_patterns = self.v16_store.list_behavioral_patterns(self.owner_id, limit=50) or []
        except Exception:
            behavioral_patterns = []
        try:
            execution_lessons = self.v16_store.list_execution_lessons(self.owner_id, limit=50) or []
        except Exception:
            execution_lessons = []
        return {
            "v16_memories": _to_plain(self._consolidate_memories(v16_memories)),
            "learned_preferences": _to_plain(learned_preferences),
            "behavioral_patterns": _to_plain(behavioral_patterns),
            "execution_lessons": _to_plain(execution_lessons),
            "entity_resolutions": _to_plain(entity_resolutions),
            "cross_session_syntheses": _to_plain(cross_session_syntheses),
        }

    # -- V16.1 Adaptive Learning context --

    def _collect_v161_context(self, mode: Any = None) -> Dict[str, Any]:
        """Collect context from V16.1 Adaptive Learning store data."""
        try:
            learned_preferences = self._get_learned_recommendation_preferences(self.owner_id)
        except Exception:
            learned_preferences = []
        try:
            behavioral_patterns = self.v16_store.list_behavioral_patterns(self.owner_id, limit=50) or []
        except Exception:
            behavioral_patterns = []
        try:
            execution_lessons = self.v16_store.list_execution_lessons(self.owner_id, limit=50) or []
        except Exception:
            execution_lessons = []
        return {
            "learned_preferences": _to_plain(learned_preferences),
            "behavioral_patterns": _to_plain(behavioral_patterns),
            "execution_lessons": _to_plain(execution_lessons),
            "behavioral_engines": {},
            "pattern_engines": {},
            "experience_engines": {},
            "monitoring_engines": {},
        }

    # -- Context consolidation and normalization --

    def _consolidate_memories(self, v16_memories: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Consolidate and normalize V16 memories for reasoning use."""
        consolidated: List[Dict[str, Any]] = []
        for mem in (v16_memories or []):
            if not isinstance(mem, dict):
                continue
            normalized = {
                "memory_id": mem.get("memory_id", mem.get("id", "")),
                "owner_id": mem.get("owner_id", ""),
                "memory_type": mem.get("memory_type", "unknown"),
                "title": mem.get("title", ""),
                "summary": mem.get("summary", ""),
                "content": mem.get("content", ""),
                "tags": list(mem.get("tags", []) or []),
                "project_id": mem.get("project_id", ""),
                "goal_id": mem.get("goal_id", ""),
                "confidence": float(mem.get("confidence", 0.5) or 0.0),
                "created_at": mem.get("created_at", 0),
                "access_count": mem.get("access_count", 0),
                "last_accessed": mem.get("last_accessed", 0),
                "verification_status": mem.get("verification_status", "unverified"),
            }
            owner = normalized.get("owner_id")
            if not owner or str(owner) == self.owner_id:
                consolidated.append(normalized)

        seen: Dict[str, Dict[str, Any]] = {}
        for mem in consolidated:
            mid = mem.get("memory_id")
            if mid:
                if mid not in seen or mem.get("confidence", 0) > seen[mid].get("confidence", 0):
                    seen[str(mid)] = mem
            else:
                key = f"_noid_{len(seen)}"
                seen[key] = mem
        return list(seen.values())

    def _filter_by_relevance(
        self,
        memories: List[Dict[str, Any]],
        relevant_ids: List[str],
    ) -> List[Dict[str, Any]]:
        """Filter memories by relevance to given entity IDs."""
        if not relevant_ids:
            return memories[:5]
        ids = set(str(i) for i in relevant_ids)
        relevant: List[Dict[str, Any]] = []
        for mem in memories or []:
            if any(str(t) in ids for t in (mem.get("tags", []) or [])):
                relevant.append(mem)
            elif str(mem.get("project_id", "")) in ids:
                relevant.append(mem)
            elif str(mem.get("goal_id", "")) in ids:
                relevant.append(mem)
        return relevant

    # -- Context-to-dict conversion --

    def _ctx_to_dict(self, ctx: ReasoningContext, mode: Any) -> Dict[str, Any]:
        """Convert a ReasoningContext dataclass to a plain dict."""
        return {
            "owner_id": ctx.owner_id,
            "mode": _enum_value(mode if mode is not None else ctx.mode),
            "profile": _to_plain(ctx.profile) if ctx.profile else None,
            "active_goals": _to_plain(ctx.active_goals),
            "active_projects": _to_plain(ctx.active_projects),
            "active_tasks": _to_plain(ctx.active_tasks),
            "upcoming_dates": _to_plain(ctx.upcoming_dates),
            "recent_decisions": _to_plain(ctx.recent_decisions),
            "v16_memories": _to_plain(ctx.v16_memories),
            "learned_preferences": _to_plain(ctx.learned_preferences),
            "behavioral_patterns": _to_plain(ctx.behavioral_patterns),
            "execution_lessons": _to_plain(ctx.execution_lessons),
            "entity_resolutions": _to_plain(ctx.entity_resolutions),
            "cross_session_syntheses": _to_plain(ctx.cross_session_syntheses),
            "facts": _to_plain(ctx.facts),
            "inferences": _to_plain(ctx.inferences),
            "unknowns": _to_plain(ctx.unknowns),
            "conversation_history": _to_plain(ctx.conversation_history),
            "goal_progress": _to_plain(getattr(ctx, "goal_progress", {})),
            "priority_intelligence": _to_plain(getattr(ctx, "priority_intelligence", {})),
            "proactive_insights": _to_plain(getattr(ctx, "proactive_insights", [])),
        }

    def _dict_from_obj(self, obj: Any) -> Any:
        return _to_plain(obj)
