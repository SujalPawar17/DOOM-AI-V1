"""Small owner-scoped durable settings; values are never inferred from requests."""
from __future__ import annotations
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

def _owner(value: str) -> str:
    return str(value or "").strip()[:64]

def set_timezone(owner_id: str, timezone_name: str) -> tuple[bool, str]:
    owner, zone = _owner(owner_id), str(timezone_name or "").strip()[:64]
    if not owner:
        return False, "OWNER_REQUIRED"
    try:
        ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError):
        return False, "INVALID_TIMEZONE"
    try:
        from database.postgres_db import postgres_manager
        if not postgres_manager.is_connected(): return False, "STORE_UNAVAILABLE"
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("CREATE TABLE IF NOT EXISTS v14_owner_settings (owner_id VARCHAR(64) PRIMARY KEY, timezone_name VARCHAR(64) NOT NULL, updated_at DOUBLE PRECISION NOT NULL)")
                cur.execute("INSERT INTO v14_owner_settings (owner_id,timezone_name,updated_at) VALUES (%s,%s,%s) ON CONFLICT (owner_id) DO UPDATE SET timezone_name=EXCLUDED.timezone_name, updated_at=EXCLUDED.updated_at", (owner, zone, time.time()))
            conn.commit()
        return True, "SAVED"
    except Exception: return False, "STORE_FAILED"

def get_timezone(owner_id: str) -> str:
    owner = _owner(owner_id)
    if not owner: return ""
    try:
        from database.postgres_db import postgres_manager
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT timezone_name FROM v14_owner_settings WHERE owner_id=%s", (owner,))
                row=cur.fetchone()
        return str(row[0]) if row else ""
    except Exception: return ""

def delete_test_owner(owner_id: str) -> int:
    """Narrow integration-test cleanup; never accepts a production owner."""
    owner = _owner(owner_id)
    if not owner.startswith("v1431_test_owner_"): return 0
    try:
        from database.postgres_db import postgres_manager
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM v14_owner_settings WHERE owner_id=%s", (owner,))
                count = int(cur.rowcount or 0)
            conn.commit()
        return count
    except Exception: return 0
