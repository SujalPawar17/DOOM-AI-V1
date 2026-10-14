"""Bounded local reminder records.  No OS scheduler and no background runner."""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MAX_REMINDERS_PER_OWNER = 100
MAX_TEXT = 280
_STATUSES = {"SCHEDULED", "DUE", "COMPLETED", "CANCELLED"}


@dataclass(frozen=True)
class Reminder:
    reminder_id: str
    title: str
    due_at: float
    timezone_name: str
    status: str
    created_at: float
    updated_at: float


def _owner(value: str) -> str:
    return str(value or "").strip()[:64]


def _text(value: str) -> str:
    return " ".join(str(value or "").split())[:MAX_TEXT]


def parse_due_at(value: str, timezone_name: str) -> float | None:
    """Parse an ISO-8601 time; naive input is interpreted in the stated IANA zone."""
    try:
        zone = ZoneInfo(str(timezone_name or "UTC"))
        parsed = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=zone)
        return parsed.astimezone(timezone.utc).timestamp()
    except (ValueError, TypeError, ZoneInfoNotFoundError):
        return None


def ensure_schema() -> bool:
    try:
        from database.postgres_db import postgres_manager
        if not postgres_manager.is_connected():
            return False
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS v14_reminders (
                        reminder_id VARCHAR(64) PRIMARY KEY,
                        owner_id VARCHAR(64) NOT NULL,
                        title TEXT NOT NULL,
                        due_at DOUBLE PRECISION NOT NULL,
                        timezone_name VARCHAR(64) NOT NULL,
                        status VARCHAR(16) NOT NULL,
                        created_at DOUBLE PRECISION NOT NULL,
                        updated_at DOUBLE PRECISION NOT NULL,
                        completed_at DOUBLE PRECISION,
                        cancelled_at DOUBLE PRECISION
                    )
                """)
                cur.execute("CREATE INDEX IF NOT EXISTS idx_v14_reminders_owner_due ON v14_reminders (owner_id, status, due_at)")
            conn.commit()
        return True
    except Exception:
        return False


def create_reminder(owner_id: str, title: str, due_at_text: str, timezone_name: str = "UTC") -> tuple[bool, str, Reminder | None]:
    owner, text = _owner(owner_id), _text(title)
    due = parse_due_at(due_at_text, timezone_name)
    if not owner or not text or due is None:
        return False, "INVALID_REMINDER", None
    if not ensure_schema():
        return False, "STORE_UNAVAILABLE", None
    now = time.time()
    record = Reminder("rem_" + uuid.uuid4().hex, text, due, str(timezone_name)[:64], "SCHEDULED", now, now)
    try:
        from database.postgres_db import postgres_manager
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                # Serialize identical owner/title/time creation attempts inside
                # PostgreSQL. This makes a browser retry or two concurrent
                # private-chat requests return a truthful duplicate result
                # rather than create duplicate notifications.
                cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"reminder:{owner}:{text.casefold()}:{due:.3f}",))
                cur.execute("SELECT COUNT(*) FROM v14_reminders WHERE owner_id=%s AND status IN ('SCHEDULED','DUE')", (owner,))
                if int(cur.fetchone()[0] or 0) >= MAX_REMINDERS_PER_OWNER:
                    return False, "REMINDER_LIMIT", None
                cur.execute("SELECT 1 FROM v14_reminders WHERE owner_id=%s AND lower(title)=lower(%s) AND due_at=%s AND status IN ('SCHEDULED','DUE') LIMIT 1", (owner, text, due))
                if cur.fetchone():
                    return False, "DUPLICATE_REMINDER", None
                cur.execute("INSERT INTO v14_reminders (reminder_id,owner_id,title,due_at,timezone_name,status,created_at,updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                            (record.reminder_id, owner, record.title, record.due_at, record.timezone_name, record.status, now, now))
            conn.commit()
        return True, "SCHEDULED", record
    except Exception:
        return False, "STORE_FAILED", None


def refresh_due(owner_id: str, now: float | None = None) -> int:
    owner = _owner(owner_id)
    if not owner or not ensure_schema():
        return 0
    current = float(time.time() if now is None else now)
    try:
        from database.postgres_db import postgres_manager
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("UPDATE v14_reminders SET status='DUE', updated_at=%s WHERE owner_id=%s AND status='SCHEDULED' AND due_at<=%s", (current, owner, current))
                changed = int(cur.rowcount or 0)
            conn.commit()
        return changed
    except Exception:
        return 0


def list_reminders(owner_id: str, *, limit: int = 30, now: float | None = None) -> tuple[Reminder, ...]:
    owner = _owner(owner_id)
    if not owner:
        return ()
    refresh_due(owner, now)
    try:
        from database.postgres_db import postgres_manager
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT reminder_id,title,due_at,timezone_name,status,created_at,updated_at FROM v14_reminders WHERE owner_id=%s ORDER BY CASE status WHEN 'DUE' THEN 0 WHEN 'SCHEDULED' THEN 1 ELSE 2 END, due_at ASC LIMIT %s", (owner, max(1, min(int(limit), 100))))
                rows = cur.fetchall()
        return tuple(Reminder(str(a), str(b), float(c), str(d), str(e), float(f), float(g)) for a,b,c,d,e,f,g in rows)
    except Exception:
        return ()


def _transition(owner_id: str, reminder_id: str, status: str) -> bool:
    owner = _owner(owner_id)
    if not owner or not str(reminder_id or "").startswith("rem_") or status not in {"COMPLETED", "CANCELLED"}:
        return False
    now = time.time()
    field = "completed_at" if status == "COMPLETED" else "cancelled_at"
    try:
        from database.postgres_db import postgres_manager
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(f"UPDATE v14_reminders SET status=%s, updated_at=%s, {field}=%s WHERE owner_id=%s AND reminder_id=%s AND status IN ('SCHEDULED','DUE')", (status, now, now, owner, str(reminder_id)[:64]))
                changed = int(cur.rowcount or 0)
            conn.commit()
        return bool(changed)
    except Exception:
        return False


def complete_reminder(owner_id: str, reminder_id: str) -> bool:
    return _transition(owner_id, reminder_id, "COMPLETED")


def cancel_reminder(owner_id: str, reminder_id: str) -> bool:
    return _transition(owner_id, reminder_id, "CANCELLED")


def delete_test_owner(owner_id: str) -> int:
    """Test-only narrow owner cleanup; never used by dashboard routes."""
    owner = _owner(owner_id)
    if not owner.startswith(("v1426_test_owner_", "v1431_test_owner_")):
        return 0
    try:
        from database.postgres_db import postgres_manager
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM v14_reminders WHERE owner_id=%s", (owner,))
                n = int(cur.rowcount or 0)
            conn.commit()
        return n
    except Exception:
        return 0
