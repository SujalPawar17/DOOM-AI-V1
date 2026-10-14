"""V14.19 owner-scoped durable conversation transcripts.

This is deliberately separate from explicit personal facts and from the V5
memory_records table, which has no owner column.  It is never imported by the
public /api/converse route.
"""
from __future__ import annotations

import hashlib
import re
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple

DEFAULT_THREAD_ID = "default"
RETENTION_DAYS = 90
MAX_TURN_CHARS = 1000
MAX_RECENT_EXCHANGES = 4
MAX_RELEVANT_EXCHANGES = 3
MAX_CANDIDATE_EXCHANGES = 80
_CLEANUP_INTERVAL_SEC = 3600.0
_LOCK = threading.Lock()
_LAST_CLEANUP = 0.0


@dataclass(frozen=True)
class DurableExchange:
    exchange_id: str
    user_text: str
    assistant_text: str
    language: str
    created_at: float


@dataclass(frozen=True)
class DurableThread:
    thread_id: str
    exchanges: int
    updated_at: float


def _safe_text(text: str) -> str:
    from orchestration.conversation.context import exclude_sensitive_text
    value = " ".join(str(text or "").replace("\x00", "").split())[:MAX_TURN_CHARS]
    return "" if not value or exclude_sensitive_text(value) else value


def _owner(owner_id: str) -> str:
    return str(owner_id or "").strip()[:64]


def _thread(thread_id: str) -> str:
    value = str(thread_id or DEFAULT_THREAD_ID).strip()[:64]
    return value or DEFAULT_THREAD_ID


def ensure_schema() -> bool:
    """Create only the dedicated, owner-scoped schema; never alters older stores."""
    try:
        from database.postgres_db import postgres_manager
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS v14_conversation_turns (
                        turn_id VARCHAR(64) PRIMARY KEY,
                        exchange_id VARCHAR(64) NOT NULL,
                        owner_id VARCHAR(64) NOT NULL,
                        thread_id VARCHAR(64) NOT NULL,
                        channel VARCHAR(24) NOT NULL,
                        language VARCHAR(16) NOT NULL DEFAULT '',
                        role VARCHAR(16) NOT NULL,
                        content TEXT NOT NULL,
                        content_hash VARCHAR(64) NOT NULL,
                        created_at DOUBLE PRECISION NOT NULL
                    )
                """)
                cur.execute("CREATE INDEX IF NOT EXISTS idx_v14_conv_owner_thread_time ON v14_conversation_turns (owner_id, thread_id, created_at DESC)")
                cur.execute("CREATE INDEX IF NOT EXISTS idx_v14_conv_owner_time ON v14_conversation_turns (owner_id, created_at DESC)")
                cur.execute("CREATE INDEX IF NOT EXISTS idx_v14_conv_owner_hash ON v14_conversation_turns (owner_id, content_hash)")
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS v14_conversation_history_events (
                        event_id VARCHAR(64) PRIMARY KEY,
                        owner_id VARCHAR(64) NOT NULL,
                        thread_id VARCHAR(64),
                        event_type VARCHAR(32) NOT NULL,
                        affected_turns INTEGER NOT NULL DEFAULT 0,
                        created_at DOUBLE PRECISION NOT NULL
                    )
                """)
            conn.commit()
        return True
    except Exception:
        return False


def _cleanup_if_due() -> None:
    global _LAST_CLEANUP
    now = time.time()
    with _LOCK:
        if now - _LAST_CLEANUP < _CLEANUP_INTERVAL_SEC:
            return
        _LAST_CLEANUP = now
    try:
        from database.postgres_db import postgres_manager
        cutoff = now - RETENTION_DAYS * 86400
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM v14_conversation_turns WHERE created_at < %s", (cutoff,))
                removed = int(cur.rowcount or 0)
                if removed:
                    cur.execute("INSERT INTO v14_conversation_history_events (event_id, owner_id, thread_id, event_type, affected_turns, created_at) VALUES (%s,%s,%s,%s,%s,%s)",
                                ("che_" + uuid.uuid4().hex, "system", None, "RETENTION_PURGE", removed, now))
            conn.commit()
    except Exception:
        return


def record_exchange(owner_id: str, user_text: str, assistant_text: str, *, channel: str, language: str = "", thread_id: str = DEFAULT_THREAD_ID) -> bool:
    owner, user, assistant = _owner(owner_id), _safe_text(user_text), _safe_text(assistant_text)
    if not owner or not user or not assistant or channel not in {"voice", "dashboard_text"}:
        return False
    if not ensure_schema():
        return False
    now, exchange = time.time(), "cx_" + uuid.uuid4().hex
    lang = str(language or "").replace("_", "-").split("-", 1)[0][:16].lower()
    digest = hashlib.sha256((user + "\n" + assistant).encode("utf-8")).hexdigest()
    try:
        from database.postgres_db import postgres_manager
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                for role, content in (("user", user), ("assistant", assistant)):
                    cur.execute("INSERT INTO v14_conversation_turns (turn_id, exchange_id, owner_id, thread_id, channel, language, role, content, content_hash, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                                ("ct_" + uuid.uuid4().hex, exchange, owner, _thread(thread_id), channel, lang, role, content, digest, now))
            conn.commit()
        _cleanup_if_due()
        return True
    except Exception:
        return False


def _tokenize(value: str) -> set:
    # Unicode-aware \w keeps Devanagari and Romanized code-switching intact.
    return {x.casefold() for x in re.findall(r"\w+", str(value or ""), re.UNICODE) if len(x) > 1}


def _load_exchanges(owner_id: str, thread_id: str, limit: int = MAX_CANDIDATE_EXCHANGES) -> Tuple[DurableExchange, ...]:
    owner = _owner(owner_id)
    if not owner or not ensure_schema():
        return ()
    try:
        from database.postgres_db import postgres_manager
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT exchange_id, role, content, language, created_at FROM v14_conversation_turns WHERE owner_id=%s AND thread_id=%s ORDER BY created_at DESC LIMIT %s", (owner, _thread(thread_id), max(2, limit * 2)))
                rows = cur.fetchall()
        grouped: Dict[str, Dict[str, object]] = {}
        for exchange, role, content, language, created in reversed(rows):
            item = grouped.setdefault(str(exchange), {"user": "", "assistant": "", "language": "", "created": float(created or 0)})
            if role in ("user", "assistant"):
                item[role] = _safe_text(content)
            item["language"] = str(language or "")
        return tuple(DurableExchange(key, str(v["user"]), str(v["assistant"]), str(v["language"]), float(v["created"])) for key, v in grouped.items() if v["user"] and v["assistant"])[-limit:]
    except Exception:
        return ()


def context_for(owner_id: str, query: str, *, thread_id: str = DEFAULT_THREAD_ID) -> Tuple[DurableExchange, ...]:
    # The ASK-free public endpoint has a deliberately synthetic owner key and
    # must remain unable to read any durable/private transcript data.
    if str(owner_id or "") == "public_converse":
        return ()
    exchanges = _load_exchanges(owner_id, thread_id)
    if not exchanges:
        return ()
    recent = list(exchanges[-MAX_RECENT_EXCHANGES:])
    q = _tokenize(query)
    scored = []
    for item in exchanges[:-MAX_RECENT_EXCHANGES]:
        words = _tokenize(item.user_text + " " + item.assistant_text)
        score = len(q & words) / max(len(q), 1) if q else 0.0
        if score > 0:
            scored.append((score, item.created_at, item))
    scored.sort(key=lambda row: (-row[0], -row[1]))
    selected = scored[:MAX_RELEVANT_EXCHANGES]
    return tuple([row[2] for row in selected] + recent)


def list_exchanges(owner_id: str, *, thread_id: str = DEFAULT_THREAD_ID, limit: int = 20) -> Tuple[DurableExchange, ...]:
    return _load_exchanges(owner_id, thread_id, limit=max(1, min(int(limit), 100)))


def list_threads(owner_id: str, *, limit: int = 30) -> Tuple[DurableThread, ...]:
    """Return only bounded metadata for this owner; never transcript content."""
    owner = _owner(owner_id)
    if not owner or not ensure_schema():
        return ()
    try:
        from database.postgres_db import postgres_manager
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT thread_id, COUNT(DISTINCT exchange_id), MAX(created_at) "
                    "FROM v14_conversation_turns WHERE owner_id=%s "
                    "GROUP BY thread_id ORDER BY MAX(created_at) DESC LIMIT %s",
                    (owner, max(1, min(int(limit or 30), 50))),
                )
                rows = cur.fetchall()
        return tuple(DurableThread(_thread(row[0]), int(row[1] or 0), float(row[2] or 0)) for row in rows)
    except Exception:
        return ()


def search_exchanges(owner_id: str, query: str, *, thread_id: str = DEFAULT_THREAD_ID, limit: int = 20) -> Tuple[DurableExchange, ...]:
    """Bounded lexical search; cross-language semantic recall is intentionally not claimed."""
    terms = _tokenize(query)
    if not terms:
        return ()
    rows = _load_exchanges(owner_id, thread_id, limit=MAX_CANDIDATE_EXCHANGES)
    matched = [row for row in rows if terms & _tokenize(row.user_text + " " + row.assistant_text)]
    return tuple(matched[-max(1, min(int(limit or 20), 50)):])


def delete_thread(owner_id: str, *, thread_id: str = DEFAULT_THREAD_ID) -> int:
    return _delete(owner_id, thread_id, "DELETE_THREAD")


def delete_all(owner_id: str) -> int:
    return _delete(owner_id, None, "DELETE_ALL")


def _delete(owner_id: str, thread_id: str | None, event: str) -> int:
    owner = _owner(owner_id)
    if not owner or not ensure_schema():
        return -1
    try:
        from database.postgres_db import postgres_manager
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                if thread_id is None:
                    cur.execute("DELETE FROM v14_conversation_turns WHERE owner_id=%s", (owner,))
                else:
                    cur.execute("DELETE FROM v14_conversation_turns WHERE owner_id=%s AND thread_id=%s", (owner, _thread(thread_id)))
                count = int(cur.rowcount or 0)
                cur.execute("INSERT INTO v14_conversation_history_events (event_id, owner_id, thread_id, event_type, affected_turns, created_at) VALUES (%s,%s,%s,%s,%s,%s)",
                            ("che_" + uuid.uuid4().hex, owner, thread_id, event, count, time.time()))
            conn.commit()
        return count
    except Exception:
        return -1
