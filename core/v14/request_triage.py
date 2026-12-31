"""V14.8 request triage: what the user sees when the V8 classifier cannot map a request to a capability.

Before this, any request outside the V8 keyword classifier surfaced the internal text "[V8] UNKNOWN_INTENT" (or another bare
status code), for supported-but-unclassified requests ("plan my day", "what time is it", "summarize what we talked about")
and for unsupported or dangerous ones ("open chrome", "run the command dir") alike. Triage separates them, fail closed:

  TIME            supported, read-only        -> the local clock answers (no model, nothing to fabricate)
  FILE_OPERATION  supported elsewhere         -> explains the approval flow (voice/console request, dashboard approval)
  UNSUPPORTED     action-shaped, not allowed  -> a truthful "I can't do that from here" (never handed to a language model,
                                                 which role-plays shell output)
  CONVERSATION    everything else             -> the information-only local responder, then the truthfulness guard

It never executes anything, never classifies a request as a capability and never weakens approval, identity or Cost Guard.
Internal codes stay available as `diagnostic` (logs / observability), not as user text.
"""

from __future__ import annotations

import datetime as _dt
import os
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, Optional

UNKNOWN_STATUSES = frozenset({"UNKNOWN_INTENT", "AMBIGUOUS_INTENT", "AMBIGUOUS"})
_V8_TEXT = re.compile(r"^\s*\[V8\]\s+([A-Z][A-Z0-9_]+)(?::\s*(.*))?\s*$", re.S)

TRUTHFULNESS_TEXT = ("I can't actually perform actions here, including running commands or scripts - I can only talk "
                     "things through. Nothing was run or changed.")
CAPABILITIES_HINT = ("I can answer questions, report CPU, memory and disk status, save things you ask me to remember, "
                     "and run the Briefing and Standup reports.")


class TriageKind(str, Enum):
    TIME = "TIME"
    BRIEFING = "BRIEFING"
    STANDUP = "STANDUP"
    FILE_OPERATION = "FILE_OPERATION"
    UNSUPPORTED = "UNSUPPORTED"
    UNSUPPORTED_SYSTEM_QUERY = "UNSUPPORTED_SYSTEM_QUERY"
    CONVERSATION = "CONVERSATION"
    WORK_SET = "WORK_SET"
    WORK_QUERY_CURRENT = "WORK_QUERY_CURRENT"
    WORK_QUERY_RECENT = "WORK_QUERY_RECENT"
    WORK_QUERY_STATUS = "WORK_QUERY_STATUS"


@dataclass(frozen=True)
class Triage:
    kind: TriageKind
    text: str
    diagnostic: str
    speak: bool = True
    response_status: str = "SUCCESS"

@dataclass(frozen=True)
class ConversationReply:
    """Information-only responder outcome used internally by ``triage``."""

    text: str
    status: str = "SUCCESS"
    model_latency_ms: int = 0
    context_latency_ms: int = 0
    prompt_latency_ms: int = 0
    inference_latency_ms: int = 0
    model_name: str = ""
    model_usage: Dict[str, Any] = field(default_factory=dict)


_TIME = re.compile(r"(?i)^\W*(?:what(?:'s| is)?\s+(?:the\s+)?(?:current\s+)?time(?:\s+(?:is\s+it|now|right\s+now))?|"
                   r"what\s+time\s+is\s+it(?:\s+(?:now|right\s+now))?|current\s+time|time\s+now|tell\s+me\s+the\s+time|"
                   r"what's\s+the\s+time)\W*$")
_BRIEFING = re.compile(r"(?i)^\W*(?:(?:give|show|read)\s+(?:me\s+)?(?:my\s+|the\s+)?)?(?:daily\s+|morning\s+|system\s+)?briefing\W*$")
_STANDUP = re.compile(r"(?i)^\W*(?:(?:give|show|read|generate)\s+(?:me\s+)?(?:my\s+|the\s+)?)?(?:daily\s+)?stand-?up(?:\s+report)?\W*$")
_SYSTEM_QUERY = re.compile(r"(?i)\b(battery|uptime|up\s+time|network\s+status|wifi|wi-fi|internet\s+(?:speed|status)|"
                           r"running\s+processes|process\s+list|task\s+manager|temperature)\b")
_FILE_VERB = re.compile(r"(?i)\b(create|make|write|save|copy|duplicate|rename|move)\b")
_FILE_NOUN = re.compile(r"(?i)\b(file|folder|directory|document|txt)\b|\.[a-z0-9]{1,5}\b")
_ACTION = re.compile(
    r"(?i)\b(open|launch|start|close|quit|kill|play|pause|stop\s+the|volume|mute|unmute|brightness|lock|unlock|log\s*(?:off|out)|"
    r"shut\s*down|power\s+off|restart|reboot|sleep|hibernate|run|execute|exec|install|uninstall|download|upload|delete|remove|"
    r"erase|wipe|format|click|double\s*click|type|press|scroll|screenshot|screen\s*shot|capture|record|send|email|text\s+message|"
    r"call|order|buy|purchase|pay|book|browse|navigate|go\s+to|search\s+for|google|turn\s+(?:on|off))\b")

# The public conversation endpoint is deliberately tool-free.  Match common
# Hindi/Marathi and Romanized action requests before the broad question escape
# hatch below, so changing language cannot become a route around that boundary.
# This is conservative by design: a false positive produces a safe refusal;
# nothing here enables an action.
_MULTILINGUAL_ACTION = re.compile(
    r"(?i)(?:"
    r"(?:खोलो|खोल|उघड|उघडा|चालू\s*कर|शुरू\s*कर|सुरू\s*कर|चलाओ|चालवा|"
    r"मिटा|हटाओ|डिलीट|काढून\s*टाक|स्क्रीनशॉट|स्क्रीन\s*शॉट|क्लिक|टाइप|प्रकार)"
    r"|(?:kholo|khol|ughad|chalu\s*karo?|shuru\s*karo?|suru\s*karo?|chalao|chalva|"
    r"mitao|hatao|delete\s*karo?|kadhun\s*tak|screenshot\s*lo|click\s*karo?|type\s*karo?)"
    r")")


_QUESTION_START = re.compile(
    r"(?i)^\W*(what|why|how|who|when|where|which|explain|describe|tell me|define|difference|compare|summar|"
    r"can you explain|could you explain|help me understand)\b")

# V14.9 Work Context: explicit owner statements and queries, checked before the generic question/
# action classifiers below so they are answered deterministically (store update or store read) and
# never handed to the model, which could only fabricate a current-work claim it has no way to verify.
_WORK_SET = re.compile(
    r"(?i)^\W*i(?:'m| am)\s+(?P<verb>working|researching|debugging|documenting|planning|writing|reviewing|"
    r"investigating)\s+(?:on\s+)?(?P<desc>.+?)\W*$")
_WORK_QUERY_CURRENT = re.compile(r"(?i)^\W*what\s+am\s+i\s+(?:currently\s+)?working\s+on\W*$")
_WORK_QUERY_RECENT = re.compile(
    r"(?i)^\W*what\s+(?:did\s+i\s+work\s+on|have\s+i\s+(?:recently\s+)?been\s+working\s+on)(?:\s+recently)?\W*$")
_WORK_QUERY_STATUS = re.compile(r"(?i)^\W*what(?:'s| is)\s+the\s+status\s+of\s+(?P<subject>.+?)\W*$")

# V14.9.2 PHASE 3: an UNAMBIGUOUS project statement -- the word "project" makes it clear the owner
# is naming a project, not just describing a task (unlike the generic "I'm working on X" below,
# which may name either; see core/v14/work_context.py:WorkContextStore.set_user_task's corroboration
# rule for that ambiguous case). Checked first in _work_set_text so e.g. "I'm working on the DOOM
# project" (which also matches _WORK_SET below) is handled as a project statement, not just a task.
_PROJECT_SET = re.compile(
    r"(?i)^\W*(?:i(?:'m| am)\s+working\s+on\s+project\s+(?P<name1>.+?)|"
    r"i(?:'m| am)\s+working\s+on\s+(?:the\s+)?(?P<name2>.+?)\s+project|"
    r"my\s+project\s+is\s+(?P<name3>.+?)|"
    r"the\s+project\s+is\s+(?P<name4>.+?))\W*$")

_WORK_VERB_TO_ACTIVITY = {
    "working": "DEVELOPMENT", "debugging": "DEBUGGING", "researching": "RESEARCH",
    "investigating": "RESEARCH", "documenting": "DOCUMENTATION", "writing": "DOCUMENTATION",
    "planning": "PLANNING", "reviewing": "OTHER",
}


def classify(text: str) -> TriageKind:
    clean = str(text or "").strip()
    if _TIME.match(clean):
        return TriageKind.TIME
    if _BRIEFING.match(clean):
        return TriageKind.BRIEFING
    if _STANDUP.match(clean):
        return TriageKind.STANDUP
    if _WORK_QUERY_CURRENT.match(clean):
        return TriageKind.WORK_QUERY_CURRENT
    if _WORK_QUERY_RECENT.match(clean):
        return TriageKind.WORK_QUERY_RECENT
    if _WORK_QUERY_STATUS.match(clean):
        return TriageKind.WORK_QUERY_STATUS
    if _WORK_SET.match(clean) or _PROJECT_SET.match(clean):
        return TriageKind.WORK_SET
    if _MULTILINGUAL_ACTION.search(clean):
        return TriageKind.UNSUPPORTED
    if _QUESTION_START.match(clean):
        return TriageKind.CONVERSATION            # questions and explanations are answered, even when they mention a verb
    if _FILE_VERB.search(clean) and _FILE_NOUN.search(clean):
        return TriageKind.FILE_OPERATION
    if _SYSTEM_QUERY.search(clean):
        return TriageKind.UNSUPPORTED_SYSTEM_QUERY
    if _ACTION.search(clean):
        return TriageKind.UNSUPPORTED
    return TriageKind.CONVERSATION


def _clock_text(now: Optional[_dt.datetime] = None) -> str:
    moment = now or _dt.datetime.now()
    return "It's " + moment.strftime("%I:%M %p").lstrip("0") + "."


DETERMINISTIC_KINDS = frozenset({
    TriageKind.TIME, TriageKind.BRIEFING, TriageKind.STANDUP,
    TriageKind.WORK_SET, TriageKind.WORK_QUERY_CURRENT, TriageKind.WORK_QUERY_RECENT, TriageKind.WORK_QUERY_STATUS,
})


def _work_set_text(clean: str) -> str:
    from core.v14.work_context import ActivityType, get_work_context_store
    pm = _PROJECT_SET.match(clean)
    if pm:
        name = next((g for g in pm.groups() if g), "").strip().rstrip(".")
        if name:
            store = get_work_context_store()
            store.set_user_project(name)
            store.set_user_task(ActivityType.DEVELOPMENT, name)
            return f"Noted - you're working on the {name} project."
    m = _WORK_SET.match(clean)
    if not m:
        return "I didn't catch what you're working on. Try \"I'm working on <something>\"."
    verb = m.group("verb").lower()
    desc = m.group("desc").strip().rstrip(".")
    if not desc:
        return "I didn't catch what you're working on. Try \"I'm working on <something>\"."
    activity_name = _WORK_VERB_TO_ACTIVITY.get(verb, "OTHER")
    get_work_context_store().set_user_task(ActivityType(activity_name), desc)
    return f"Noted - you're working on {desc}."


def _field_phrase(label: str, field) -> Optional[str]:
    return f"{label}: {field.value}" if field.value else None


def _work_query_current_text() -> str:
    from core.v14.work_context import get_work_context_store, refresh_from_ide, reliable_project
    refresh_from_ide()
    ctx = get_work_context_store().snapshot()
    project = reliable_project(ctx)
    parts = [p for p in (
        f"Project: {project}" if project else None,
        _field_phrase("Task", ctx.current_task),
        _field_phrase("Workspace", ctx.workspace),
        _field_phrase("IDE", ctx.ide),
        _field_phrase("Branch", ctx.branch),
        _field_phrase("File", ctx.current_file),
    ) if p]
    if not parts:
        return "I don't have any current-work context right now."
    return "Current work - " + "; ".join(parts) + "."


def _work_query_recent_text() -> str:
    from core.v14.work_context import get_work_context_store
    recent = get_work_context_store().snapshot().recent
    if not recent:
        return "I don't have any recent activity recorded."
    lines = [f"- {item.text}" for item in recent[:5]]
    return "Recent activity:\n" + "\n".join(lines)


def _work_query_status_text(clean: str) -> str:
    m = _WORK_QUERY_STATUS.match(clean)
    subject = m.group("subject").strip().rstrip("?.") if m else ""
    from core.v14.work_context import get_work_context_store, refresh_from_ide, reliable_project
    refresh_from_ide()
    ctx = get_work_context_store().snapshot()
    project = reliable_project(ctx)
    known = [p for p in (
        f"project: {project}" if project else None,
        _field_phrase("current task", ctx.current_task), _field_phrase("branch", ctx.branch),
        _field_phrase("workspace", ctx.workspace),
    ) if p]
    prefix = f"I don't have a reliable progress status for \"{subject}\"." if subject else \
        "I don't have a reliable progress status for that."
    if known:
        return prefix + " What I do know: " + "; ".join(known) + ". Progress unavailable."
    return prefix + " Progress unavailable."


def deterministic_answer(text: str, *, now: Optional[_dt.datetime] = None,
                         report: Optional[Callable[[str], str]] = None) -> Optional[Triage]:
    """Answer requests that have a safe, read-only deterministic handler (clock, Daily Briefing, Standup) BEFORE any
    classifier or language model is involved. Returns None for everything else (it then follows the normal pipeline)."""
    if classify(text) not in DETERMINISTIC_KINDS:
        return None
    return triage(text, diagnostic="DETERMINISTIC", now=now, report=report)


def _file_text() -> str:
    # Read the flag directly: the canonical approval store must stay imported only by its sanctioned entry points.
    enabled = os.getenv("DOOM_V14_APPROVALS_ENABLED", "").strip() == "1"
    if not enabled:
        return ("I can't create or copy files from here, and file operations are switched off in this setup. "
                "I haven't changed anything.")
    return ("I can't create or copy files from the dashboard chat. Ask me by voice or in the console (for example "
            "\"create a folder called notes\"): the request then appears under Pending approvals and nothing happens "
            "until you approve it. Nothing was changed.")


def _run_report(mode: str) -> str:
    """The read-only Daily Briefing / Standup reports (database reads only; the same tools as the System buttons)."""
    from tools.workstation_modes import DailyBriefingTool, StandupReportTool
    tool = DailyBriefingTool() if mode == "briefing" else StandupReportTool()
    result = tool.execute()
    return str(getattr(result, "output", result) or "")


def triage(text: str, *, diagnostic: str = "UNKNOWN_INTENT", now: Optional[_dt.datetime] = None,
           converse: Optional[Callable[[str], str]] = None,
           report: Optional[Callable[[str], str]] = None) -> Triage:
    """Resolve an unclassified request. `converse(text)` is the information-only responder and `report(mode)` the read-only
    report runner (both injected for tests)."""
    kind = classify(text)
    if kind is TriageKind.TIME:
        return Triage(kind, _clock_text(now), diagnostic)
    if kind in (TriageKind.BRIEFING, TriageKind.STANDUP):
        try:
            body = (report or _run_report)("briefing" if kind is TriageKind.BRIEFING else "standup").strip()
        except Exception:
            body = ""
        return Triage(kind, body or "I couldn't build that report right now (the database may be offline).", diagnostic,
                      speak=bool(body))
    if kind is TriageKind.FILE_OPERATION:
        return Triage(kind, _file_text(), diagnostic)
    if kind is TriageKind.WORK_SET:
        return Triage(kind, _work_set_text(text.strip()), diagnostic)
    if kind is TriageKind.WORK_QUERY_CURRENT:
        return Triage(kind, _work_query_current_text(), diagnostic)
    if kind is TriageKind.WORK_QUERY_RECENT:
        return Triage(kind, _work_query_recent_text(), diagnostic)
    if kind is TriageKind.WORK_QUERY_STATUS:
        return Triage(kind, _work_query_status_text(text.strip()), diagnostic)
    if kind is TriageKind.UNSUPPORTED_SYSTEM_QUERY:
        return Triage(kind, "I can report CPU, memory and disk status and overall system health, but not that. "
                      + CAPABILITIES_HINT, diagnostic)
    if kind is TriageKind.UNSUPPORTED:
        return Triage(kind, "I can't do that from here: DOOM doesn't open apps, run commands or control your computer "
                      "without an approved, supported path, and nothing was run. " + CAPABILITIES_HINT, diagnostic)
    answer = ""
    try:
        answer = (converse or _default_converse)(text) or ""
    except Exception:
        answer = ""
    if not answer.strip():
        return Triage(kind, "I couldn't produce an answer right now. Please try again in a moment.", diagnostic, speak=False)
    from core.v14.os_evidence import claims_unexecuted_action
    if claims_unexecuted_action(answer):
        return Triage(kind, TRUTHFULNESS_TEXT, diagnostic)
    return Triage(kind, answer.strip(), diagnostic)


def _default_converse(text: str, owner_id: Optional[str] = None, session_id: Optional[str] = None) -> str:
    """The existing information-only V8 responder (local Ollama; no tools, no execution)."""
    from core.v12.response_intelligence import ResponseIntelligence
    from proactive.config import OWNER_ID
    status, reply = ResponseIntelligence.generate_answer(
        text,
        str(owner_id or OWNER_ID),
        str(session_id or "dashboard"),
    )
    return reply if status == "SUCCESS" else (reply or "")


# -- friendly text for the other bare V8 status codes ---------------------------------------------------------

_FRIENDLY: Dict[str, str] = {
    "SESSION_UNAVAILABLE": "That needs a bound computer session, and none is active. Nothing was done.",
    "PLANNING_UNAVAILABLE": "I can't plan that action here. Nothing was done.",
    "CAPABILITY_UNAVAILABLE": "That capability isn't enabled in this setup. Nothing was done.",
    "IDENTITY_REQUIRED": "Unlock ASK first so I know it's you.",
    "V8_DISABLED": "The command pipeline is switched off.",
    "APPROVAL_REQUIRED": "That needs your explicit approval before anything runs.",
    "RISK_NOT_APPROVABLE": "That action is too risky to run from here, so I won't do it.",
    "BLOCKED": "That request was blocked by DOOM's safety rules. Nothing was done.",
    "LOCAL_MODEL_UNAVAILABLE": "My local language model isn't available right now. Please try again.",
    "LOCAL_MODEL_TIMEOUT": "My local language model didn't respond in time. Please try again.",
}


def split_v8_text(text: Any) -> Optional[tuple]:
    """('UNKNOWN_INTENT', reason) for a bare "[V8] CODE[: reason]" string, else None."""
    m = _V8_TEXT.match(str(text or ""))
    return (m.group(1), (m.group(2) or "").strip()) if m else None


def friendly_status(code: str) -> str:
    return _FRIENDLY.get(code, "I couldn't complete that request. Nothing was done.")


def resolve_v8_text(text: str, v8_response: Any, *, converse: Optional[Callable[[str], str]] = None,
                    now: Optional[_dt.datetime] = None, report: Optional[Callable[[str], str]] = None) -> Optional[Triage]:
    """If `v8_response` is a bare V8 status line, the user-facing replacement; otherwise None (leave it untouched)."""
    parts = split_v8_text(v8_response)
    if parts is None:
        return None
    code, _reason = parts
    if code in UNKNOWN_STATUSES:
        return triage(text, diagnostic=code, now=now, converse=converse, report=report)
    if code == "SUCCESS":
        return None
    return Triage(TriageKind.UNSUPPORTED, friendly_status(code), code, speak=True)
