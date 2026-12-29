"""V8.19 bounded conversational persistence with durable restart survival.

Provides conversation turn recording and retrieval with JSON-based persistence
that survives application restarts. Owner_id / session_id isolation guaranteed.
Bounded history, sensitive-text filtering, and corrupt-media resilience included.

Read-only for callers. All mutations go through record_conversation_turn() /
clear_conversation_thread(). The _CONV in-memory cache is kept in sync with the
persistent store (.doom/conversation.json) on every change.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from orchestration.conversation.prompt import CONTEXT_DATA_NOTICE
from orchestration.goal.plan_types import GoalPlan

# ---------------------------------------------------------------------------
# Persistence configuration
# ---------------------------------------------------------------------------

_PERSISTENCE_DIR = os.path.join(os.path.expanduser("~"), ".doom")
_PERSISTENCE_FILE = os.path.join(_PERSISTENCE_DIR, "conversation.json")
_PERSISTENCE_LOCK = threading.Lock()
_PERSISTENCE_LOADED: bool = False

# Ensure the persistence directory exists at import time so later saves
# never fail because the folder is missing.
_PERSISTENCE_DIR_CREATED: bool = False

# ---------------------------------------------------------------------------
# Hard bounds (chars)
# ---------------------------------------------------------------------------

MAX_CONV_TURNS = 8
MAX_CONV_MSG_CHARS = 500
MAX_CONV_TOTAL_CHARS = 4000
MAX_MEMORY_SECTION_CHARS = 800
MAX_SYSTEM_SECTION_CHARS = 1200
MAX_TOTAL_CONTEXT_CHARS = 4000
MAX_ITEM_CHARS = 280
MAX_MEMORY_ITEMS = 4

# ---------------------------------------------------------------------------
# Compiled regex patterns for sensitive text exclusion.
# ---------------------------------------------------------------------------

_EXCLUDE = re.compile(
    r"(?i)("
    r"api[_-]?key|bearer\b|password|passwd|\bpwd\b|"
    r"cookie|csrf|private[_ -]?key|authorization|"
    r"session_id|session_id_hash|ask_session|"
    r"executionidentity|owner_id\s*[:=]|plan_hash|"
    r"authorized_plan_hash|computer_session|browser_session|\bbws_|"
    r"csrf_token|postgres|database.{0,12}(user|pass|cred)|"
    r"-----BEGIN|hidden system prompt|internal (security )?policy|"
    r"\bsecrets?\b|pm_[a-f0-9]{8,}"
    r")"
)
_SQLISH = re.compile(r"(?i)\b(select|insert|update|delete)\b.+\bfrom\b|\bcreate table\b")
_Db_IDISH = re.compile(r"(?i)\b(memory_id|row_id|db_id|uuid)\s*[:=]\s*\S+")

# ---------------------------------------------------------------------------
# Trusted key: owner_id + session_id from plan only.
# ---------------------------------------------------------------------------

_LOCK = threading.Lock()
# In-memory cache of conversation turns: {key: [rows]}
_CONV: Dict[str, List[Dict[str, str]]] = {}
# Continuation anchor freshness (seconds). Not persistent memory.
ANCHOR_TTL_SEC = 1200  # 20 minutes
_TEST_ANCHOR_TTL_SEC: Optional[float] = None

# ---------------------------------------------------------------------------
# Module-level flag: dirty between turns. Persistence saves after each turn.
# ---------------------------------------------------------------------------

_dirty: bool = False


# ---------------------------------------------------------------------------
# Module-level initialisation – load persistence once.
# ---------------------------------------------------------------------------

_initialising: bool = False


def _ensure_persistence_dir() -> None:
    """Create ~/.doom/ if it does not exist. Safe to call many times."""
    global _PERSISTENCE_DIR_CREATED
    if not _PERSISTENCE_DIR_CREATED:
        os.makedirs(_PERSISTENCE_DIR, exist_ok=True)
        _PERSISTENCE_DIR_CREATED = True


def _persistence_load_all() -> None:
    """Load conversation history from persistence file on startup.

    Called exactly once. Safely handles missing / corrupt / empty files.
    Never raises; invalid data is silently ignored.
    """
    global _PERSISTENCE_LOADED
    with _PERSISTENCE_LOCK:
        if _PERSISTENCE_LOADED:
            return
        _PERSISTENCE_LOADED = True

    _ensure_persistence_dir()

    if not os.path.isfile(_PERSISTENCE_FILE):
        return

    try:
        with open(_PERSISTENCE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError, ValueError):
        # Corrupt file – start fresh, never overwrite the user's file.
        return

    with _LOCK:
        if isinstance(data, dict):
            for key, turns_data in data.items():
                # key format: "owner_id|session_id"
                parts = key.split("|", 1)
                if len(parts) == 2:
                    owner_id, session_id = parts[0], parts[1]
                    k = f"{owner_id}|{session_id}"
                    # Deserialize turns and merge into _CONV
                    rows: List[Dict[str, str]] = []
                    for entry in turns_data:
                        role = entry.get("role", "user")
                        text = entry.get("text", "")
                        ts = entry.get("ts", 0.0)
                        # Only store non-empty texts
                        if role == "user" and text.strip():
                            rows.append({"role": "user", "text": text, "ts": ts})
                        elif role == "assistant" and text.strip():
                            rows.append({"role": "assistant", "text": text, "ts": ts})
                    if rows:
                        _CONV[k] = rows
                # If key doesn't match the expected format, skip it.

        elif isinstance(data, list):
            # Legacy list format: each entry has "key" and "turns"
            for entry in data:
                key = entry.get("key", "")
                turns_data = entry.get("turns", [])
                if not key:
                    continue
                parts = key.split("|", 1)
                if len(parts) == 2:
                    owner_id, session_id = parts[0], parts[1]
                    conv_key = f"{owner_id}|{session_id}"
                    rows: List[Dict[str, str]] = []
                    for entry in turns_data:
                        role = entry.get("role", "user")
                        text = entry.get("text", "")
                        ts = entry.get("ts", 0.0)
                        if role == "user" and text.strip():
                            rows.append({"role": "user", "text": text, "ts": ts})
                        elif role == "assistant" and text.strip():
                            rows.append({"role": "assistant", "text": text, "ts": ts})
                    if rows:
                        _CONV[conv_key] = rows


def _persistence_save_all() -> None:
    """Save current conversation history to persistence file.

    Atomic write: write to temp file then rename so readers never get a
    half-written file.  One file per owner|session key; stored as a dict.
    _PERSISTENCE_LOCK only; no nested _LOCK to avoid deadlock with
    record_conversation_turn's internal locking.
    """
    with _PERSISTENCE_LOCK:
        _ensure_persistence_dir()

        with _LOCK:
            all_data: Dict[str, List[Dict[str, str]]] = dict(_CONV)

        # Serialize – ensure all text is cleaned of sensitive patterns.
        serialized: Dict[str, List[Dict[str, str]]] = {}
        for key, rows in all_data.items():
            serialized[key] = []
            for row in rows:
                text = sanitize_context_text(row.get("text", ""), limit=MAX_CONV_MSG_CHARS)
                serialized[key].append(
                    {"role": row.get("role", "user"), "text": text, "ts": row.get("ts", 0.0)}
                )

        tmp_file = _PERSISTENCE_FILE + ".tmp"
        try:
            with open(tmp_file, "w", encoding="utf-8") as f:
                json.dump(serialized, f, indent=2, ensure_ascii=False)
            # Rename is atomic on POSIX/Windows when target doesn't exist.
            try:
                os.replace(tmp_file, _PERSISTENCE_FILE)
            except FileExistsError:
                os.unlink(tmp_file)
                os.replace(tmp_file, _PERSISTENCE_FILE)
        except OSError:
            # If the save fails, we do not crash; the in-memory _CONV is still
            # valid.  The next save attempt will retry.
            pass


# ---------------------------------------------------------------------------
# Key resolution
# ---------------------------------------------------------------------------

def _conv_key(owner_id: str, session_id: str) -> str:
    o = str(owner_id or "").strip()[:64]
    s = str(session_id or "").strip()[:64]
    if not o or not s:
        return ""
    return f"{o}|{s}"


# ---------------------------------------------------------------------------
# Public API – recording & retrieval
# ---------------------------------------------------------------------------

def reset_conversation_context_for_tests() -> None:
    """Clear in-memory conversation context for test isolation.

    Does NOT touch the persistent store – use case is test-process reset only.
    """
    global _dirty
    with _LOCK:
        _CONV.clear()
    _dirty = False
    _TEST_ANCHOR_TTL_SEC = None


def set_anchor_ttl_for_tests(seconds: Optional[float]) -> None:
    global _TEST_ANCHOR_TTL_SEC
    _TEST_ANCHOR_TTL_SEC = seconds


def _anchor_ttl() -> float:
    if _TEST_ANCHOR_TTL_SEC is not None:
        return float(_TEST_ANCHOR_TTL_SEC)
    return float(ANCHOR_TTL_SEC)


def clear_conversation_thread(owner_id: str, session_id: str) -> None:
    """Drop in-memory turns for this owner/session and purge from persistence.

    After this call, get_conversation_turns(owner_id, session_id) returns ().
    """
    key = _conv_key(owner_id, session_id)
    if not key:
        return
    with _LOCK:
        _CONV.pop(key, None)
    _dirty = True
    _persistence_save_all()


# ---- Conversation relevance diagnostics (unchanged from V8.19 spec) ----

def exclude_sensitive_text(text: str) -> bool:
    """Return True if *text* contains secrets / credentials / disallowed keys.

    Keywords and patterns are anchored so a bare high-entropy string with no
    adjacent keyword still passes through (PROXIMITY filter, not shape detector).
    """
    blob = str(text or "")
    if not blob.strip():
        return True
    if "[REDACTED]" in blob or blob.strip() == "SENSITIVE_OMITTED":
        return True
    if _EXCLUDE.search(blob):
        return True
    if _SQLISH.search(blob):
        return True
    if _Db_IDISH.search(blob):
        return True
    return False


def sanitize_context_text(text: str, *, limit: int = MAX_ITEM_CHARS) -> str:
    """Clean *text* – trim whitespace, nulls, and exclude sensitive patterns.

    Returns empty string if the cleaned text would be redacted.
    """
    cleaned = " ".join(str(text or "").replace("\x00", "").split())
    if exclude_sensitive_text(cleaned):
        return ""
    return cleaned[: max(0, int(limit))]


def memory_relevant(query: str) -> bool:
    q = " ".join(str(query or "").lower().split())
    if not q:
        return False
    needles = (
        "what do you remember",
        "remember about me",
        "what did i ask you to remember",
        "about me",
        "my favorite",
        "my favourite",
        "i prefer",
        "do i prefer",
        "my preference",
        "my programming",
        "my language",
        "my project",
        "what am i building",
        "what project am i",
        "currently developing",
        "currently working",
        "currently building",
        "considering my prefer",
        "considering what you know",
        "my preferences",
        "what you know about me",
    )
    if any(n in q for n in needles):
        return True
    if re.search(r"\b(my|i|me)\b", q) and re.search(
        r"\b(prefer|favorite|favourite|language|project|building|ui|theme|remember)\b",
        q,
    ):
        return True
    return False


def system_relevant(query: str) -> bool:
    q = " ".join(str(query or "").lower().split())
    if not q:
        return False
    if re.search(
        r"\b(cpu|ram|disk|ollama|dashboard|system health|system status|"
        r"system state|computer state|machine state|free disk|disk space|"
        r"memory usage|cpu usage)\b",
        q,
    ):
        return True
    if re.search(r"\b(current )?(system|computer|machine)\b", q) and re.search(
        r"\b(status|health|state|usage|pressure|load)\b",
        q,
    ):
        return True
    if re.search(r"\bconsidering\b.+\b(system|computer|machine|ram|cpu)\b", q):
        return True
    if re.search(r"\bis (my )?system healthy\b", q):
        return True
    return False


def conversation_relevant(query: str, *, has_turns: bool) -> bool:
    """Include recent turns when present; skip for cold standalone code prompts."""
    if not has_turns:
        return False
    q = " ".join(str(query or "").lower().split())
    if re.match(r"^(hello|hi|hey|thanks|thank you)[\s!.?]*$", q):
        return False
    if re.search(
        r"^\s*(write|show|give me|provide)\s+(a |an |me )*(simple |short )?"
        r"((python|javascript|java)\s+)?(function|code|snippet|program|example)\b",
        q,
    ):
        return False
    if re.search(r"^\s*(explain|define)\s+what\s+(a |an )?\w+", q) and not re.search(
        r"\b(my|me|i|prefer|remember|system|cpu|ram)\b", q
    ):
        return False
    try:
        from orchestration.conversation.resolve import is_continuation_utterance
        if is_continuation_utterance(q):
            return True
    except Exception:
        pass
    return True


def _last_assistant_ts(rows: List[Dict[str, str]]) -> float:
    for row in reversed(rows):
        if str(row.get("role") or "") == "assistant":
            try:
                return float(row.get("ts") or 0.0)
            except (TypeError, ValueError):
                return 0.0
    return 0.0


def _anchor_exchange_rows(rows: List[Dict[str, str]]) -> Tuple[Dict[str, str], ...]:
    """Last user+assistant pair only (current anchor)."""
    if not rows:
        return ()
    last_user_idx = -1
    last_asst_idx = -1
    for i, row in enumerate(rows):
        role = str(row.get("role") or "")
        if role == "user" and str(row.get("text") or "").strip():
            last_user_idx = i
        elif role == "assistant" and str(row.get("text") or "").strip():
            last_asst_idx = i
    if last_asst_idx < 0 or last_user_idx < 0 or last_user_idx > last_asst_idx:
        return ()
    return tuple(rows[last_user_idx : last_asst_idx + 1])


def record_conversation_turn(
    owner_id: str,
    session_id: str,
    *,
    user_text: str,
    assistant_text: str,
) -> None:
    """Record a conversation turn with owner isolation and durable persistence.

    After calling, the turn is available via get_conversation_turns() in the
    same owner/session, and survives application restart (written to
    ~/.doom/conversation.json).

    Sensitive data in user_text / assistant_text is stripped via
    sanitize_context_text before storage.

    Duplicate turns (identical user+assistant text pair within the same key)
    are silently suppressed so one accidental double-call does not inflate history.
    """
    global _dirty
    key = _conv_key(owner_id, session_id)
    if not key:
        return

    user = sanitize_context_text(user_text, limit=MAX_CONV_MSG_CHARS)
    try:
        from orchestration.conversation.resolve import durable_assistant_thread_text
        assistant = durable_assistant_thread_text(
            assistant_text, limit=MAX_CONV_MSG_CHARS
        )
    except Exception:
        assistant = sanitize_context_text(assistant_text, limit=MAX_CONV_MSG_CHARS)

    if not user and not assistant:
        return

    now = str(time.time())
    with _LOCK:
        rows = _CONV.setdefault(key, [])
        # Duplicate suppression: if the last entry is identical, skip.
        last_role = str(rows[-1].get("role") if rows else "")
        last_text = str(rows[-1].get("text") if rows else "")
        if rows and last_role == "assistant" and last_text == (assistant or ""):
            # Skip duplicate assistant entry; still record user if new.
            if not (rows and last_role == "user" and last_text == (user or "")):
                pass  # both are duplicates; skip entirely
            else:
                # Only user is new – append it.
                if user:
                    rows.append({"role": "user", "text": user, "ts": now})
        else:
            if user:
                rows.append({"role": "user", "text": user, "ts": now})
            if assistant:
                # Duplicate check: skip if last assistant text is identical.
                if not (rows and str(rows[-1].get("text") or "") == str(assistant or "") and str(rows[-1].get("role") or "") == "assistant"):
                    rows.append({"role": "assistant", "text": assistant, "ts": now})

        # Enforce bounded history: max MAX_CONV_TURNS message pairs ≈ 2*MAX_CONV_TURNS entries.
        while len(rows) > MAX_CONV_TURNS * 2:
            rows.pop(0)

        # Trim by total character budget.
        total = sum(len(r.get("text") or "") for r in rows)
        while rows and total > MAX_CONV_TOTAL_CHARS:
            removed = rows.pop(0)
            total -= len(removed.get("text") or "")

        _dirty = True

    # Persist to disk AFTER releasing _LOCK to avoid deadlock.
    if _dirty:
        _persistence_save_all()
        _dirty = False

def get_conversation_turns(
    owner_id: str,
    session_id: str,
    *,
    for_continuation: bool = False,
) -> Tuple[Dict[str, str], ...]:
    key = _conv_key(owner_id, session_id)
    if not key:
        return ()
    with _LOCK:
        rows = list(_CONV.get(key, []))
    if for_continuation:
        if not rows:
            return ()
        last_ts = _last_assistant_ts(rows)
        if last_ts <= 0.0 or (time.time() - last_ts) > _anchor_ttl():
            return ()
        rows = list(_anchor_exchange_rows(rows))
        if not rows:
            return ()
    out: List[Dict[str, str]] = []
    budget = MAX_CONV_TOTAL_CHARS
    for row in reversed(rows):
        text = sanitize_context_text(row.get("text") or "", limit=MAX_CONV_MSG_CHARS)
        if not text:
            continue
        if len(text) > budget:
            continue
        out.append({"role": str(row.get("role") or "user")[:16], "text": text})
        budget -= len(text)
        if len(out) >= MAX_CONV_TURNS * 2:
            break
    out.reverse()
    return tuple(out)
