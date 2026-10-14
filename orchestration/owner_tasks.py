"""Owner binding for new dashboard tasks; legacy TaskEngine records are unowned."""
from __future__ import annotations
import hashlib
import time
def bind(owner_id, task_id):
    owner=str(owner_id or "").strip()[:64]; task=str(task_id or "")[:96]
    if not owner or not task: return False
    try:
        from database.postgres_db import postgres_manager
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("CREATE TABLE IF NOT EXISTS v14_owner_tasks (task_id VARCHAR(96) PRIMARY KEY, owner_id VARCHAR(64) NOT NULL, created_at DOUBLE PRECISION NOT NULL)")
                cur.execute("INSERT INTO v14_owner_tasks (task_id,owner_id,created_at) VALUES (%s,%s,%s) ON CONFLICT (task_id) DO NOTHING",(task,owner,time.time()))
                ok=cur.rowcount==1
            conn.commit()
        return ok
    except Exception: return False
def owns(owner_id, task_id):
    try:
        from database.postgres_db import postgres_manager
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 FROM v14_owner_tasks WHERE task_id=%s AND owner_id=%s",(str(task_id)[:96],str(owner_id)[:64]))
                return bool(cur.fetchone())
    except Exception: return False
def list_ids(owner_id, limit=30):
    try:
        from database.postgres_db import postgres_manager
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT task_id FROM v14_owner_tasks WHERE owner_id=%s ORDER BY created_at DESC LIMIT %s",(str(owner_id)[:64],max(1,min(int(limit),100))))
                return tuple(str(r[0]) for r in cur.fetchall())
    except Exception: return ()
def claim_natural_goal(owner_id, goal, task_id):
    """Durably claim one normalized natural-create request per owner.

    Returns ``(claimed, existing_task_id)``. The caller cancels its just-made
    in-memory task when it loses the claim, so a replay never leaves runnable
    orphaned work.
    """
    owner=str(owner_id or "").strip()[:64]; task=str(task_id or "")[:96]
    normalized=" ".join(str(goal or "").casefold().split())[:500]
    if not owner or not task or not normalized: return False, ""
    digest=hashlib.sha256(normalized.encode("utf-8")).hexdigest()
    try:
        from database.postgres_db import postgres_manager
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("CREATE TABLE IF NOT EXISTS v14_owner_task_natural_goals (owner_id VARCHAR(64) NOT NULL, goal_hash CHAR(64) NOT NULL, task_id VARCHAR(96) NOT NULL, created_at DOUBLE PRECISION NOT NULL, PRIMARY KEY(owner_id, goal_hash))")
                cur.execute("INSERT INTO v14_owner_task_natural_goals (owner_id,goal_hash,task_id,created_at) VALUES (%s,%s,%s,%s) ON CONFLICT (owner_id,goal_hash) DO NOTHING",(owner,digest,task,time.time()))
                if cur.rowcount==1:
                    conn.commit(); return True, task
                cur.execute("SELECT task_id FROM v14_owner_task_natural_goals WHERE owner_id=%s AND goal_hash=%s",(owner,digest)); row=cur.fetchone()
            conn.commit()
        return False, str(row[0]) if row else ""
    except Exception: return False, ""
def release_natural_goal(owner_id, task_id):
    try:
        from database.postgres_db import postgres_manager
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM v14_owner_task_natural_goals WHERE owner_id=%s AND task_id=%s",(str(owner_id)[:64],str(task_id)[:96])); n=int(cur.rowcount or 0)
            conn.commit()
        return bool(n)
    except Exception: return False
def delete_test_owner(owner_id):
    owner=str(owner_id or "")[:64]
    if not owner.startswith("v1431_task_test_"): return 0
    try:
        from database.postgres_db import postgres_manager
        with postgres_manager.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM v14_owner_task_natural_goals WHERE owner_id=%s",(owner,))
                cur.execute("DELETE FROM v14_owner_tasks WHERE owner_id=%s",(owner,)); n=int(cur.rowcount or 0)
            conn.commit()
        return n
    except Exception: return 0
