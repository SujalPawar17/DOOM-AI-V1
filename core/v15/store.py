"""
DOOM V15.5 — Personal Intelligence Core: persistent store with PostgreSQL backend.

File-based JSON persistence (works offline when PostgreSQL is unavailable).
Owner-scoped: every entity is keyed by owner_id. Thread-safe. Atomic writes
(write to temp file, then rename) to avoid corruption.

Storage directory: ~/.doom/v15/  (consistent with core/task_engine.py's
~/.doom/checkpoints/ convention).

When PostgreSQL is available (configured via .env), the same schemas map to
dedicated V15 tables. JSON remains the primary offline store; PostgreSQL is
a complementary backend for durability and cross-session queries.

V15.5 adds: execution_plans, execution_records, execution_events,
daily_briefings, weekly_briefings with full lifecycle persistence.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Type, TypeVar

from core.v15.models import (
    PersonalProfile, PersonalGoal, PersonalProject, PersonalTask,
    PersonalDecision, PersonalDate, ProactiveInsight,
    GoalDecomposition, GoalMilestone,
)
from core.v15.execution import ExecutionPlan, ExecutionRecord, PlanModification
# DailyBriefing and WeeklyBriefing imported lazily to avoid circular import

T = TypeVar("T")

# ---------------------------------------------------------------------------
# Storage layout
# ---------------------------------------------------------------------------

def _storage_dir() -> Path:
    home = Path.home()
    d = home / ".doom" / "v15"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _path_for(kind: str) -> Path:
    return _storage_dir() / f"doom_{kind}.json"


# One file per entity type.
ENTITY_FILES: Dict[str, str] = {
    "profile": "profile",
    "goals": "goals",
    "projects": "projects",
    "tasks": "tasks",
    "decisions": "decisions",
    "dates": "dates",
    "insights": "insights",
    "execution_plans": "execution_plans",
    "execution_records": "execution_records",
    "execution_events": "execution_events",
    "daily_briefings": "daily_briefings",
    "weekly_briefings": "weekly_briefings",
    "goal_decompositions": "goal_decompositions",
    "goal_milestones": "goal_milestones",
}

# ID field name per entity kind (used when loading from disk)
_ID_FIELD = {
    "goals": "goal_id",
    "projects": "project_id",
    "tasks": "task_id",
    "decisions": "decision_id",
    "dates": "date_id",
    "insights": "insight_id",
    "execution_plans": "plan_id",
    "execution_records": "record_id",
    "execution_events": "event_id",
    "daily_briefings": "briefing_id",
    "weekly_briefings": "briefing_id",
    "goal_decompositions": "decomposition_id",
    "goal_milestones": "milestone_id",
}


# ---------------------------------------------------------------------------
# JSON helpers (atomic write)
# ---------------------------------------------------------------------------

class _DOOMJSONEncoder(json.JSONEncoder):
    """JSON encoder that handles DOOM dataclasses and enums."""
    def default(self, obj):
        if hasattr(obj, 'to_dict'):
            return obj.to_dict()
        if hasattr(obj, 'value'):  # Enum
            return obj.value
        if hasattr(obj, '__dict__'):  # Dataclass-like
            return obj.__dict__
        return super().default(obj)


def _atomic_write_json(path: Path, data: Any) -> None:
    """Write JSON atomically with a backup of the previous file, then update backup to new state."""
    backup = path.with_suffix(path.suffix + ".bak")
    if path.exists():
        try:
            import shutil
            shutil.copy2(path, backup)
        except OSError:
            pass
    tmp = path.with_suffix(path.suffix + ".tmp")
    # Retry on Windows file-lock errors (WinError 32)
    last_err = None
    for _attempt in range(5):
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, sort_keys=True, cls=_DOOMJSONEncoder)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
            # Update backup to new successful state
            try:
                import shutil
                shutil.copy2(path, backup)
            except OSError:
                pass
            return
        except OSError as e:
            last_err = e
            import time as _time
            _time.sleep(0.05)
    raise last_err


def _read_json(path: Path) -> Any:
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        # Try restoring from backup
        backup = path.with_suffix(path.suffix + ".bak")
        if backup.exists():
            try:
                with open(backup, "r", encoding="utf-8") as f:
                    return json.load(f)
            except (json.JSONDecodeError, OSError):
                pass
        return None


def restore_from_backup(kind: str) -> bool:
    """Restore a corrupted entity file from its .bak backup. Returns True if restored."""
    path = _path_for(kind)
    backup = path.with_suffix(path.suffix + ".bak")
    if not backup.exists():
        return False
    try:
        import shutil
        shutil.copy2(backup, path)
        return True
    except OSError:
        return False


# Required fields per entity kind for validation
_REQUIRED_FIELDS: Dict[str, List[str]] = {
    "profile": ["owner_id"],
    "goals": ["owner_id", "goal_id", "title"],
    "projects": ["owner_id", "project_id", "name"],
    "tasks": ["owner_id", "task_id", "description"],
    "decisions": ["owner_id", "decision_id", "statement"],
    "dates": ["owner_id", "date_id", "title", "date"],
    "insights": ["owner_id", "insight_id", "title"],
    "execution_plans": ["owner_id", "plan_id", "objective"],
    "execution_records": ["owner_id", "record_id", "plan_id", "action_id"],
    "execution_events": ["owner_id", "event_id", "plan_id", "action_id"],
    "daily_briefings": ["owner_id", "briefing_id", "date"],
    "weekly_briefings": ["owner_id", "briefing_id", "week_start", "week_end"],
    "goal_decompositions": ["owner_id", "decomposition_id", "goal_id", "title"],
    "goal_milestones": ["owner_id", "milestone_id", "goal_id", "title"],
}


def _validate_entity(kind: str, data: Dict[str, Any]) -> bool:
    """Validate that an entity dict has required fields."""
    required = _REQUIRED_FIELDS.get(kind, [])
    if not isinstance(data, dict):
        return False
    return all(f in data for f in required)


# ---------------------------------------------------------------------------
# PostgreSQL Backend
# ---------------------------------------------------------------------------

class PostgresBackend:
    """PostgreSQL backend for V15 entities. Complements JSON store, never replaces it."""

    def __init__(self) -> None:
        self._enabled = False
        self._pool = None
        self._init_lock = threading.Lock()
        self._config_error = ""
        self._init_postgres()

    def _init_postgres(self) -> None:
        """Initialize PostgreSQL connection pool lazily."""
        try:
            import psycopg2
            from psycopg2 import pool
            from dotenv import load_dotenv
            load_dotenv()

            user = os.getenv("DB_USER", "postgres")
            password = os.getenv("DB_PASSWORD", "")
            host = os.getenv("DB_HOST", "localhost")
            port = int(os.getenv("DB_PORT", "5432"))
            dbname = os.getenv("DB_NAME", "Doom")
            sslmode = os.getenv("DB_SSLMODE", "disable")

            if not password:
                self._config_error = "DB_PASSWORD_NOT_CONFIGURED"
                return

            # Cost Guard check for remote hosts
            from core.cost_guard.hosts import is_loopback_host
            if not is_loopback_host(str(host)):
                from core.cost_guard import ResourceRequest, ResourceType, cost_guard
                db_decision = cost_guard.authorize(ResourceRequest(
                    resource_type=ResourceType.DATABASE,
                    provider="postgres",
                    capability="database",
                    host=str(host),
                    endpoint=f"{host}:{port}",
                ))
                if not db_decision.is_allow:
                    self._config_error = f"Remote host blocked by Cost Guard: {db_decision.reason.value}"
                    return

            # Create connection pool
            self._pool = pool.SimpleConnectionPool(
                minconn=1,
                maxconn=5,
                user=user,
                password=password,
                host=host,
                port=port,
                dbname=dbname,
                sslmode=sslmode,
                connect_timeout=5
            )
            self._create_tables()
            self._enabled = True
        except Exception as e:
            self._config_error = str(e)
            self._enabled = False

    def _get_conn(self):
        """Get a connection from the pool."""
        if not self._enabled or not self._pool:
            return None
        try:
            return self._pool.getconn()
        except Exception:
            return None

    def _put_conn(self, conn) -> None:
        """Return a connection to the pool."""
        if self._pool and conn:
            try:
                self._pool.putconn(conn)
            except Exception:
                pass

    def _create_tables(self) -> None:
        """Create V15-specific tables if they don't exist."""
        if not self._pool:
            return
        conn = self._get_conn()
        if not conn:
            return
        try:
            cur = conn.cursor()
            # Execution Plans
            cur.execute("""
                CREATE TABLE IF NOT EXISTS v15_execution_plans (
                    plan_id VARCHAR(64) PRIMARY KEY,
                    owner_id VARCHAR(64) NOT NULL,
                    task_id VARCHAR(64) NOT NULL,
                    project_id VARCHAR(64),
                    objective TEXT NOT NULL,
                    actions JSONB NOT NULL DEFAULT '[]',
                    status VARCHAR(32) NOT NULL DEFAULT 'DRAFT',
                    risk_level VARCHAR(16) NOT NULL DEFAULT 'LOW',
                    required_approvals JSONB NOT NULL DEFAULT '[]',
                    created_at DOUBLE PRECISION NOT NULL,
                    updated_at DOUBLE PRECISION NOT NULL,
                    approved_at DOUBLE PRECISION,
                    approved_by VARCHAR(64),
                    approval_id VARCHAR(64),
                    subject_hash VARCHAR(64),
                    execution_id VARCHAR(64),
                    started_at DOUBLE PRECISION,
                    completed_at DOUBLE PRECISION,
                    verification_results JSONB NOT NULL DEFAULT '{}'
                );
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v15_ep_owner ON v15_execution_plans (owner_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v15_ep_status ON v15_execution_plans (status);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v15_ep_task ON v15_execution_plans (task_id);")

            # Execution Records
            cur.execute("""
                CREATE TABLE IF NOT EXISTS v15_execution_records (
                    record_id VARCHAR(64) PRIMARY KEY,
                    owner_id VARCHAR(64) NOT NULL,
                    plan_id VARCHAR(64) NOT NULL,
                    action_id VARCHAR(64) NOT NULL,
                    category VARCHAR(64) NOT NULL,
                    target TEXT NOT NULL,
                    risk VARCHAR(16) NOT NULL,
                    approval_ref VARCHAR(64),
                    started_at DOUBLE PRECISION NOT NULL,
                    completed_at DOUBLE PRECISION,
                    status VARCHAR(32) NOT NULL DEFAULT 'PENDING',
                    verification VARCHAR(64),
                    error TEXT,
                    evidence JSONB NOT NULL DEFAULT '{}'
                );
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v15_er_owner ON v15_execution_records (owner_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v15_er_plan ON v15_execution_records (plan_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v15_er_status ON v15_execution_records (status);")

            # Execution Events (audit trail)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS v15_execution_events (
                    event_id VARCHAR(64) PRIMARY KEY,
                    owner_id VARCHAR(64) NOT NULL,
                    plan_id VARCHAR(64) NOT NULL,
                    action_id VARCHAR(64) NOT NULL,
                    event_type VARCHAR(32) NOT NULL,
                    from_status VARCHAR(32),
                    to_status VARCHAR(32),
                    reason TEXT,
                    timestamp DOUBLE PRECISION NOT NULL
                );
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v15_ee_owner ON v15_execution_events (owner_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v15_ee_plan ON v15_execution_events (plan_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v15_ee_ts ON v15_execution_events (timestamp DESC);")

            # Daily Briefings
            cur.execute("""
                CREATE TABLE IF NOT EXISTS v15_daily_briefings (
                    briefing_id VARCHAR(64) PRIMARY KEY,
                    owner_id VARCHAR(64) NOT NULL,
                    date DATE NOT NULL,
                    top_priorities JSONB NOT NULL DEFAULT '[]',
                    upcoming_deadlines JSONB NOT NULL DEFAULT '[]',
                    important_blockers JSONB NOT NULL DEFAULT '[]',
                    project_changes JSONB NOT NULL DEFAULT '[]',
                    recommended_actions JSONB NOT NULL DEFAULT '[]',
                    insights JSONB NOT NULL DEFAULT '[]',
                    created_at DOUBLE PRECISION NOT NULL,
                    UNIQUE (owner_id, date)
                );
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v15_db_owner_date ON v15_daily_briefings (owner_id, date DESC);")

            # Weekly Briefings
            cur.execute("""
                CREATE TABLE IF NOT EXISTS v15_weekly_briefings (
                    briefing_id VARCHAR(64) PRIMARY KEY,
                    owner_id VARCHAR(64) NOT NULL,
                    week_start DATE NOT NULL,
                    week_end DATE NOT NULL,
                    goal_progress JSONB NOT NULL DEFAULT '[]',
                    project_health JSONB NOT NULL DEFAULT '[]',
                    completed_commitments JSONB NOT NULL DEFAULT '[]',
                    overdue_work JSONB NOT NULL DEFAULT '[]',
                    upcoming_milestones JSONB NOT NULL DEFAULT '[]',
                    suggested_adjustments JSONB NOT NULL DEFAULT '[]',
                    insights JSONB NOT NULL DEFAULT '[]',
                    created_at DOUBLE PRECISION NOT NULL,
                    UNIQUE (owner_id, week_start)
                );
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v15_wb_owner_week ON v15_weekly_briefings (owner_id, week_start DESC);")

            conn.commit()
            cur.close()
        except Exception as e:
            conn.rollback()
            print(f"[V15 Postgres] Table creation error: {e}")
        finally:
            self._put_conn(conn)

    def is_enabled(self) -> bool:
        return self._enabled

    def config_error(self) -> str:
        return self._config_error

    # --- Execution Plans ---
    def save_execution_plan(self, plan: ExecutionPlan) -> None:
        if not self._enabled:
            return
        conn = self._get_conn()
        if not conn:
            return
        try:
            # Handle both enum objects and string values
            status_val = plan.status.value if hasattr(plan.status, 'value') else plan.status
            risk_val = plan.risk_level.value if hasattr(plan.risk_level, 'value') else plan.risk_level
            
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO v15_execution_plans (
                    plan_id, owner_id, task_id, project_id, objective, actions,
                    status, risk_level, required_approvals, created_at, updated_at,
                    approved_at, approved_by, approval_id, subject_hash,
                    execution_id, started_at, completed_at, verification_results
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (plan_id) DO UPDATE SET
                    owner_id = EXCLUDED.owner_id,
                    task_id = EXCLUDED.task_id,
                    project_id = EXCLUDED.project_id,
                    objective = EXCLUDED.objective,
                    actions = EXCLUDED.actions,
                    status = EXCLUDED.status,
                    risk_level = EXCLUDED.risk_level,
                    required_approvals = EXCLUDED.required_approvals,
                    updated_at = EXCLUDED.updated_at,
                    approved_at = EXCLUDED.approved_at,
                    approved_by = EXCLUDED.approved_by,
                    approval_id = EXCLUDED.approval_id,
                    subject_hash = EXCLUDED.subject_hash,
                    execution_id = EXCLUDED.execution_id,
                    started_at = EXCLUDED.started_at,
                    completed_at = EXCLUDED.completed_at,
                    verification_results = EXCLUDED.verification_results
            """, (
                plan.plan_id, plan.owner_id, plan.task_id, plan.project_id,
                plan.objective, json.dumps([self._action_dict(a) for a in plan.actions]),
                status_val, risk_val, json.dumps(plan.required_approvals),
                plan.created_at, plan.updated_at, plan.approved_at, plan.approved_by,
                plan.approval_id, plan.subject_hash, plan.execution_id,
                plan.started_at, plan.completed_at, json.dumps(plan.verification_results)
            ))
            conn.commit()
            cur.close()
        except Exception as e:
            conn.rollback()
            print(f"[V15 Postgres] Save execution plan error: {e}")
        finally:
            self._put_conn(conn)

    def _action_dict(self, a: ExecutionAction) -> Dict[str, Any]:
        # Handle both enum objects and string values
        category_val = a.category.value if hasattr(a.category, 'value') else a.category
        risk_val = a.risk.value if hasattr(a.risk, 'value') else a.risk
        verification_val = a.verification.value if hasattr(a.verification, 'value') else a.verification
        return {
            "action_id": a.action_id,
            "category": category_val,
            "description": a.description,
            "target": a.target,
            "parameters": a.parameters,
            "risk": risk_val,
            "requires_approval": a.requires_approval,
            "verification": verification_val,
            "depends_on": a.depends_on,
            "expected_result": a.expected_result,
        }

    def get_execution_plan(self, plan_id: str) -> Optional[Dict[str, Any]]:
        if not self._enabled:
            return None
        conn = self._get_conn()
        if not conn:
            return None
        try:
            cur = conn.cursor()
            cur.execute("SELECT * FROM v15_execution_plans WHERE plan_id = %s", (plan_id,))
            row = cur.fetchone()
            cur.close()
            if row:
                cols = [desc[0] for desc in cur.description]
                return dict(zip(cols, row))
            return None
        except Exception:
            return None
        finally:
            self._put_conn(conn)

    def list_execution_plans(self, owner_id: str) -> List[Dict[str, Any]]:
        if not self._enabled:
            return []
        conn = self._get_conn()
        if not conn:
            return []
        try:
            cur = conn.cursor()
            cur.execute("SELECT * FROM v15_execution_plans WHERE owner_id = %s ORDER BY created_at DESC", (owner_id,))
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
            cur.close()
            return [dict(zip(cols, row)) for row in rows]
        except Exception:
            return []
        finally:
            self._put_conn(conn)

    def delete_execution_plan(self, plan_id: str) -> bool:
        if not self._enabled:
            return False
        conn = self._get_conn()
        if not conn:
            return False
        try:
            cur = conn.cursor()
            cur.execute("DELETE FROM v15_execution_plans WHERE plan_id = %s", (plan_id,))
            conn.commit()
            deleted = cur.rowcount > 0
            cur.close()
            return deleted
        except Exception:
            conn.rollback()
            return False
        finally:
            self._put_conn(conn)

    # --- Execution Records ---
    def save_execution_record(self, record: ExecutionRecord) -> None:
        if not self._enabled:
            return
        conn = self._get_conn()
        if not conn:
            return
        try:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO v15_execution_records (
                    record_id, owner_id, plan_id, action_id, category, target,
                    risk, approval_ref, started_at, completed_at, status,
                    verification, error, evidence
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (record_id) DO UPDATE SET
                    owner_id = EXCLUDED.owner_id,
                    plan_id = EXCLUDED.plan_id,
                    action_id = EXCLUDED.action_id,
                    category = EXCLUDED.category,
                    target = EXCLUDED.target,
                    risk = EXCLUDED.risk,
                    approval_ref = EXCLUDED.approval_ref,
                    started_at = EXCLUDED.started_at,
                    completed_at = EXCLUDED.completed_at,
                    status = EXCLUDED.status,
                    verification = EXCLUDED.verification,
                    error = EXCLUDED.error,
                    evidence = EXCLUDED.evidence
            """, (
                record.record_id, record.owner_id, record.plan_id, record.action_id,
                record.category, record.target, record.risk, record.approval_ref,
                record.started_at, record.completed_at, record.status,
                record.verification, record.error, json.dumps(record.evidence)
            ))
            conn.commit()
            cur.close()
        except Exception as e:
            conn.rollback()
            print(f"[V15 Postgres] Save execution record error: {e}")
        finally:
            self._put_conn(conn)

    def get_execution_record(self, record_id: str) -> Optional[Dict[str, Any]]:
        if not self._enabled:
            return None
        conn = self._get_conn()
        if not conn:
            return None
        try:
            cur = conn.cursor()
            cur.execute("SELECT * FROM v15_execution_records WHERE record_id = %s", (record_id,))
            row = cur.fetchone()
            cur.close()
            if row:
                cols = [desc[0] for desc in cur.description]
                return dict(zip(cols, row))
            return None
        except Exception:
            return None
        finally:
            self._put_conn(conn)

    def list_execution_records(self, owner_id: str, plan_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if not self._enabled:
            return []
        conn = self._get_conn()
        if not conn:
            return []
        try:
            cur = conn.cursor()
            if plan_id:
                cur.execute("SELECT * FROM v15_execution_records WHERE owner_id = %s AND plan_id = %s ORDER BY started_at DESC", (owner_id, plan_id))
            else:
                cur.execute("SELECT * FROM v15_execution_records WHERE owner_id = %s ORDER BY started_at DESC", (owner_id,))
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
            cur.close()
            return [dict(zip(cols, row)) for row in rows]
        except Exception:
            return []
        finally:
            self._put_conn(conn)

    # --- Execution Events ---
    def save_execution_event(self, owner_id: str, plan_id: str, action_id: str,
                            event_type: str, from_status: Optional[str],
                            to_status: Optional[str], reason: str,
                            event_id: Optional[str] = None, timestamp: Optional[float] = None) -> None:
        if not self._enabled:
            return
        conn = self._get_conn()
        if not conn:
            return
        try:
            cur = conn.cursor()
            if event_id is None:
                event_id = f"evt_{uuid.uuid4().hex[:12]}"
            if timestamp is None:
                timestamp = time.time()
            cur.execute("""
                INSERT INTO v15_execution_events (
                    event_id, owner_id, plan_id, action_id, event_type,
                    from_status, to_status, reason, timestamp
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (event_id) DO UPDATE SET
                    owner_id = EXCLUDED.owner_id,
                    plan_id = EXCLUDED.plan_id,
                    action_id = EXCLUDED.action_id,
                    event_type = EXCLUDED.event_type,
                    from_status = EXCLUDED.from_status,
                    to_status = EXCLUDED.to_status,
                    reason = EXCLUDED.reason,
                    timestamp = EXCLUDED.timestamp
            """, (event_id, owner_id, plan_id, action_id, event_type,
                  from_status, to_status, reason, timestamp))
            conn.commit()
            cur.close()
        except Exception:
            conn.rollback()
        finally:
            self._put_conn(conn)

    def list_execution_events(self, owner_id: str, plan_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if not self._enabled:
            return []
        conn = self._get_conn()
        if not conn:
            return []
        try:
            cur = conn.cursor()
            if plan_id:
                cur.execute("SELECT * FROM v15_execution_events WHERE owner_id = %s AND plan_id = %s ORDER BY timestamp DESC", (owner_id, plan_id))
            else:
                cur.execute("SELECT * FROM v15_execution_events WHERE owner_id = %s ORDER BY timestamp DESC", (owner_id,))
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
            cur.close()
            return [dict(zip(cols, row)) for row in rows]
        except Exception:
            return []
        finally:
            self._put_conn(conn)

    # --- Daily Briefings ---
    def save_daily_briefing(self, briefing: DailyBriefing, briefing_id: Optional[str] = None) -> None:
        if not self._enabled:
            return
        conn = self._get_conn()
        if not conn:
            return
        try:
            cur = conn.cursor()
            if briefing_id is None:
                briefing_id = f"db_{uuid.uuid4().hex[:12]}"
            cur.execute("""
                INSERT INTO v15_daily_briefings (
                    briefing_id, owner_id, date, top_priorities, upcoming_deadlines,
                    important_blockers, project_changes, recommended_actions, insights, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (owner_id, date) DO UPDATE SET
                    briefing_id = EXCLUDED.briefing_id,
                    top_priorities = EXCLUDED.top_priorities,
                    upcoming_deadlines = EXCLUDED.upcoming_deadlines,
                    important_blockers = EXCLUDED.important_blockers,
                    project_changes = EXCLUDED.project_changes,
                    recommended_actions = EXCLUDED.recommended_actions,
                    insights = EXCLUDED.insights,
                    created_at = EXCLUDED.created_at
            """, (
                briefing_id, briefing.owner_id, briefing.date,
                json.dumps(briefing.top_priorities), json.dumps(briefing.upcoming_deadlines),
                json.dumps(briefing.important_blockers), json.dumps(briefing.project_changes),
                json.dumps(briefing.recommended_actions), json.dumps(briefing.insights),
                time.time()
            ))
            conn.commit()
            cur.close()
        except Exception:
            conn.rollback()
        finally:
            self._put_conn(conn)

    def get_daily_briefing(self, owner_id: str, date: str) -> Optional[Dict[str, Any]]:
        if not self._enabled:
            return None
        conn = self._get_conn()
        if not conn:
            return None
        try:
            cur = conn.cursor()
            cur.execute("SELECT * FROM v15_daily_briefings WHERE owner_id = %s AND date = %s", (owner_id, date))
            row = cur.fetchone()
            cur.close()
            if row:
                cols = [desc[0] for desc in cur.description]
                return dict(zip(cols, row))
            return None
        except Exception:
            return None
        finally:
            self._put_conn(conn)

    def list_daily_briefings(self, owner_id: str, limit: int = 30) -> List[Dict[str, Any]]:
        if not self._enabled:
            return []
        conn = self._get_conn()
        if not conn:
            return []
        try:
            cur = conn.cursor()
            cur.execute("SELECT * FROM v15_daily_briefings WHERE owner_id = %s ORDER BY date DESC LIMIT %s", (owner_id, limit))
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
            cur.close()
            return [dict(zip(cols, row)) for row in rows]
        except Exception:
            return []
        finally:
            self._put_conn(conn)

    # --- Weekly Briefings ---
    def save_weekly_briefing(self, briefing: WeeklyBriefing, briefing_id: Optional[str] = None) -> None:
        if not self._enabled:
            return
        conn = self._get_conn()
        if not conn:
            return
        try:
            cur = conn.cursor()
            if briefing_id is None:
                briefing_id = f"wb_{uuid.uuid4().hex[:12]}"
            cur.execute("""
                INSERT INTO v15_weekly_briefings (
                    briefing_id, owner_id, week_start, week_end, goal_progress,
                    project_health, completed_commitments, overdue_work,
                    upcoming_milestones, suggested_adjustments, insights, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (owner_id, week_start) DO UPDATE SET
                    briefing_id = EXCLUDED.briefing_id,
                    week_end = EXCLUDED.week_end,
                    goal_progress = EXCLUDED.goal_progress,
                    project_health = EXCLUDED.project_health,
                    completed_commitments = EXCLUDED.completed_commitments,
                    overdue_work = EXCLUDED.overdue_work,
                    upcoming_milestones = EXCLUDED.upcoming_milestones,
                    suggested_adjustments = EXCLUDED.suggested_adjustments,
                    insights = EXCLUDED.insights,
                    created_at = EXCLUDED.created_at
            """, (
                briefing_id, briefing.owner_id, briefing.week_start, briefing.week_end,
                json.dumps(briefing.goal_progress), json.dumps(briefing.project_health),
                json.dumps(briefing.completed_commitments), json.dumps(briefing.overdue_work),
                json.dumps(briefing.upcoming_milestones), json.dumps(briefing.suggested_adjustments),
                json.dumps(briefing.insights), time.time()
            ))
            conn.commit()
            cur.close()
        except Exception:
            conn.rollback()
        finally:
            self._put_conn(conn)

    def get_weekly_briefing(self, owner_id: str, week_start: str) -> Optional[Dict[str, Any]]:
        if not self._enabled:
            return None
        conn = self._get_conn()
        if not conn:
            return None
        try:
            cur = conn.cursor()
            cur.execute("SELECT * FROM v15_weekly_briefings WHERE owner_id = %s AND week_start = %s", (owner_id, week_start))
            row = cur.fetchone()
            cur.close()
            if row:
                cols = [desc[0] for desc in cur.description]
                return dict(zip(cols, row))
            return None
        except Exception:
            return None
        finally:
            self._put_conn(conn)

    def list_weekly_briefings(self, owner_id: str, limit: int = 12) -> List[Dict[str, Any]]:
        if not self._enabled:
            return []
        conn = self._get_conn()
        if not conn:
            return []
        try:
            cur = conn.cursor()
            cur.execute("SELECT * FROM v15_weekly_briefings WHERE owner_id = %s ORDER BY week_start DESC LIMIT %s", (owner_id, limit))
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
            cur.close()
            return [dict(zip(cols, row)) for row in rows]
        except Exception:
            return []
        finally:
            self._put_conn(conn)

    def close(self) -> None:
        if self._pool:
            try:
                self._pool.closeall()
            except Exception:
                pass
            self._pool = None
            self._enabled = False


# Global PostgreSQL backend instance
_postgres_backend: Optional[PostgresBackend] = None
_postgres_lock = threading.Lock()


def get_postgres_backend() -> PostgresBackend:
    """Get or create the global PostgreSQL backend instance."""
    global _postgres_backend
    with _postgres_lock:
        if _postgres_backend is None:
            _postgres_backend = PostgresBackend()
        return _postgres_backend


def postgres_available() -> bool:
    """Check if PostgreSQL backend is available and enabled."""
    backend = get_postgres_backend()
    return backend.is_enabled()


# ---------------------------------------------------------------------------
# PersonalStore (enhanced with dual backend)
# ---------------------------------------------------------------------------

class PersonalStore:
    """Thread-safe, owner-scoped store with dual JSON + PostgreSQL backends for V15 personal context."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._cache: Dict[str, Dict[str, Dict[str, Any]]] = {}  # kind -> owner_id -> entity dict
        self._loaded: set = set()
        self._pg = get_postgres_backend()

    def _ensure_loaded(self, kind: str) -> None:
        with self._lock:
            if kind in self._loaded:
                return
            # Check if cache already has data for this kind (from recent writes)
            if kind in self._cache and self._cache[kind]:
                self._loaded.add(kind)
                return
        path = _path_for(kind)
        raw = _read_json(path)
        with self._lock:
            # Only clear cache if it's empty for this kind
            if kind not in self._cache or not self._cache[kind]:
                self._cache[kind] = {}
            if isinstance(raw, dict):
                if kind == "profile":
                    # Profile: {owner_id: data_dict} (singleton per owner)
                    for owner_id, data in raw.items():
                        if isinstance(data, dict) and _validate_entity(kind, data):
                            self._cache[kind].setdefault(owner_id, {})
                            self._cache[kind][owner_id] = data
                else:
                    # All other kinds: {owner_id: [list of dicts]} -> {owner_id: {id: data_dict}}
                    id_field = _ID_FIELD.get(kind, "id")
                    for owner_id, entities in raw.items():
                        if isinstance(entities, list):
                            valid = {}
                            for e in entities:
                                if isinstance(e, dict) and _validate_entity(kind, e):
                                    eid = e.get(id_field, e.get("id", ""))
                                    valid[eid] = e
                            # Merge with existing cache data
                            existing = self._cache[kind].get(owner_id, {})
                            existing.update(valid)
                            self._cache[kind][owner_id] = existing
            self._loaded.add(kind)

    def _persist_kind(self, kind: str) -> None:
        """Persist a kind to JSON file and optionally to PostgreSQL."""
        path = _path_for(kind)
        with self._lock:
            if kind == "profile":
                data: Dict[str, Dict[str, Any]] = {}
                for owner_id, data_dict in self._cache.get(kind, {}).items():
                    if isinstance(data_dict, dict):
                        data[owner_id] = data_dict
            else:
                data: Dict[str, List[Dict[str, Any]]] = {}
                for owner_id, bucket in self._cache.get(kind, {}).items():
                    data[owner_id] = list(bucket.values())
            _atomic_write_json(path, data)

        # Also persist to PostgreSQL if available (for new entity types)
        if self._pg.is_enabled() and kind in ("execution_plans", "execution_records", "execution_events",
                                               "daily_briefings", "weekly_briefings"):
            self._persist_to_postgres(kind)

    def _persist_to_postgres(self, kind: str) -> None:
        """Persist a specific kind to PostgreSQL."""
        if not self._pg.is_enabled():
            return
        with self._lock:
            for owner_id, bucket in self._cache.get(kind, {}).items():
                for entity_id, entity_data in bucket.items():
                    if kind == "execution_plans":
                        # Convert dict to ExecutionPlan-like object for saving
                        plan = ExecutionPlan(
                            plan_id=entity_data.get("plan_id", ""),
                            owner_id=entity_data.get("owner_id", ""),
                            task_id=entity_data.get("task_id", ""),
                            project_id=entity_data.get("project_id"),
                            objective=entity_data.get("objective", ""),
                            actions=[],  # Actions stored as JSON in actions field
                            status=entity_data.get("status", "DRAFT"),
                            risk_level=entity_data.get("risk_level", "LOW"),
                            required_approvals=entity_data.get("required_approvals", []),
                            created_at=entity_data.get("created_at", time.time()),
                            updated_at=entity_data.get("updated_at", time.time()),
                            approved_at=entity_data.get("approved_at"),
                            approved_by=entity_data.get("approved_by"),
                            approval_id=entity_data.get("approval_id"),
                            subject_hash=entity_data.get("subject_hash"),
                            execution_id=entity_data.get("execution_id"),
                            started_at=entity_data.get("started_at"),
                            completed_at=entity_data.get("completed_at"),
                            verification_results=entity_data.get("verification_results", {}),
                        )
                        # Actions are passed in constructor; reconstruct from JSON
                        actions_data = entity_data.get("actions", [])
                        from core.v15.execution import ExecutionAction, ActionCategory, RiskLevel, VerificationStrategy
                        actions = []
                        for a_data in actions_data:
                            actions.append(ExecutionAction(
                                action_id=a_data.get("action_id", ""),
                                category=ActionCategory(a_data.get("category", "READ_FILE")),
                                description=a_data.get("description", ""),
                                target=a_data.get("target", ""),
                                parameters=a_data.get("parameters", {}),
                                risk=RiskLevel(a_data.get("risk", "LOW")),
                                requires_approval=a_data.get("requires_approval", False),
                                verification=VerificationStrategy(a_data.get("verification", "NONE")),
                                depends_on=a_data.get("depends_on", []),
                                expected_result=a_data.get("expected_result", ""),
                            ))
                        plan = ExecutionPlan(
                            plan_id=plan.plan_id,
                            owner_id=plan.owner_id,
                            task_id=plan.task_id,
                            project_id=plan.project_id,
                            objective=plan.objective,
                            actions=actions,
                            status=plan.status,
                            risk_level=plan.risk_level,
                            required_approvals=plan.required_approvals,
                            created_at=plan.created_at,
                            updated_at=plan.updated_at,
                            approved_at=plan.approved_at,
                            approved_by=plan.approved_by,
                            approval_id=plan.approval_id,
                            subject_hash=plan.subject_hash,
                            execution_id=plan.execution_id,
                            started_at=plan.started_at,
                            completed_at=plan.completed_at,
                            verification_results=plan.verification_results,
                        )
                        self._pg.save_execution_plan(plan)
                    elif kind == "execution_records":
                        record = ExecutionRecord(
                            record_id=entity_data.get("record_id", ""),
                            owner_id=entity_data.get("owner_id", ""),
                            plan_id=entity_data.get("plan_id", ""),
                            action_id=entity_data.get("action_id", ""),
                            category=entity_data.get("category", ""),
                            target=entity_data.get("target", ""),
                            risk=entity_data.get("risk", "LOW"),
                            approval_ref=entity_data.get("approval_ref"),
                            started_at=entity_data.get("started_at", time.time()),
                            completed_at=entity_data.get("completed_at"),
                            status=entity_data.get("status", "PENDING"),
                            verification=entity_data.get("verification"),
                            error=entity_data.get("error"),
                            evidence=entity_data.get("evidence", {}),
                        )
                        self._pg.save_execution_record(record)
                    elif kind == "daily_briefings":
                        from core.v15.proactive import DailyBriefing
                        briefing = DailyBriefing(
                            owner_id=entity_data.get("owner_id", ""),
                            date=entity_data.get("date", ""),
                            top_priorities=entity_data.get("top_priorities", []),
                            upcoming_deadlines=entity_data.get("upcoming_deadlines", []),
                            important_blockers=entity_data.get("important_blockers", []),
                            project_changes=entity_data.get("project_changes", []),
                            recommended_actions=entity_data.get("recommended_actions", []),
                            insights=entity_data.get("insights", []),
                        )
                        self._pg.save_daily_briefing(briefing)
                    elif kind == "weekly_briefings":
                        from core.v15.proactive import WeeklyBriefing
                        briefing = WeeklyBriefing(
                            owner_id=entity_data.get("owner_id", ""),
                            week_start=entity_data.get("week_start", ""),
                            week_end=entity_data.get("week_end", ""),
                            goal_progress=entity_data.get("goal_progress", []),
                            project_health=entity_data.get("project_health", []),
                            completed_commitments=entity_data.get("completed_commitments", []),
                            overdue_work=entity_data.get("overdue_work", []),
                            upcoming_milestones=entity_data.get("upcoming_milestones", []),
                            suggested_adjustments=entity_data.get("suggested_adjustments", []),
                            insights=entity_data.get("insights", []),
                        )
                        self._pg.save_weekly_briefing(briefing)

    # -- Validation and Repair --
    def validate_and_repair(self) -> Dict[str, int]:
        """Validate all loaded data and attempt repair from backups.

        Returns a dict mapping kind -> number of entities repaired/removed.
        """
        results: Dict[str, int] = {}
        with self._lock:
            for kind in ENTITY_FILES:
                path = _path_for(kind)
                if not path.exists():
                    continue
                raw = _read_json(path)
                if raw is None:
                    # Try backup restore
                    if restore_from_backup(kind):
                        raw = _read_json(path)
                        results[kind] = results.get(kind, 0) + 1
                    else:
                        results[kind] = results.get(kind, 0) + 0
                self._cache[kind] = {}
                if isinstance(raw, dict):
                    if kind == "profile":
                        for owner_id, data in raw.items():
                            if isinstance(data, dict) and _validate_entity(kind, data):
                                self._cache[kind][owner_id] = data
                    else:
                        id_field = _ID_FIELD.get(kind, "id")
                        for owner_id, entities in raw.items():
                            if isinstance(entities, list):
                                valid = {}
                                for e in entities:
                                    if isinstance(e, dict) and _validate_entity(kind, e):
                                        eid = e.get(id_field, e.get("id", ""))
                                        valid[eid] = e
                                self._cache[kind][owner_id] = valid
            self._loaded = set(ENTITY_FILES)
        return results

    # -- Profile (singleton per owner) -------------------------------------

    def get_profile(self, owner_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded("profile")
        with self._lock:
            return self._cache.get("profile", {}).get(owner_id)

    def set_profile(self, owner_id: str, data: Dict[str, Any]) -> None:
        data["owner_id"] = owner_id
        data["updated_at"] = time.time()
        with self._lock:
            self._cache.setdefault("profile", {})[owner_id] = data
        self._persist_kind("profile")

    # -- Goals --------------------------------------------------------------

    def list_goals(self, owner_id: str) -> List[Dict[str, Any]]:
        self._ensure_loaded("goals")
        with self._lock:
            return list(self._cache.get("goals", {}).get(owner_id, {}).values())

    def get_goal(self, owner_id: str, goal_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded("goals")
        with self._lock:
            return self._cache.get("goals", {}).get(owner_id, {}).get(goal_id)

    def set_goal(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        now = time.time()
        data["updated_at"] = now
        data.setdefault("created_at", now)
        data.setdefault("status", "ACTIVE")
        gid = data.get("goal_id") or data.get("id") or f"goal_{uuid.uuid4().hex[:12]}"
        data["goal_id"] = gid
        with self._lock:
            self._cache.setdefault("goals", {}).setdefault(owner_id, {})[gid] = data
        self._persist_kind("goals")
        return gid

    def delete_goal(self, owner_id: str, goal_id: str) -> bool:
        self._ensure_loaded("goals")
        with self._lock:
            owner_map = self._cache.get("goals", {}).get(owner_id)
            if not owner_map or goal_id not in owner_map:
                return False
            del owner_map[goal_id]
        self._persist_kind("goals")
        return True

    # -- Projects -----------------------------------------------------------

    def list_projects(self, owner_id: str) -> List[Dict[str, Any]]:
        self._ensure_loaded("projects")
        with self._lock:
            return list(self._cache.get("projects", {}).get(owner_id, {}).values())

    def get_project(self, owner_id: str, project_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded("projects")
        with self._lock:
            return self._cache.get("projects", {}).get(owner_id, {}).get(project_id)

    def set_project(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        now = time.time()
        data["updated_at"] = now
        data.setdefault("created_at", now)
        data.setdefault("status", "ACTIVE")
        pid = data.get("project_id") or data.get("id") or f"proj_{uuid.uuid4().hex[:12]}"
        data["project_id"] = pid
        with self._lock:
            self._cache.setdefault("projects", {}).setdefault(owner_id, {})[pid] = data
        self._persist_kind("projects")
        return pid

    def delete_project(self, owner_id: str, project_id: str) -> bool:
        self._ensure_loaded("projects")
        with self._lock:
            owner_map = self._cache.get("projects", {}).get(owner_id)
            if not owner_map or project_id not in owner_map:
                return False
            del owner_map[project_id]
        self._persist_kind("projects")
        return True

    # -- Tasks --------------------------------------------------------------

    def list_tasks(self, owner_id: str) -> List[Dict[str, Any]]:
        self._ensure_loaded("tasks")
        with self._lock:
            return list(self._cache.get("tasks", {}).get(owner_id, {}).values())

    def get_task(self, owner_id: str, task_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded("tasks")
        with self._lock:
            return self._cache.get("tasks", {}).get(owner_id, {}).get(task_id)

    def set_task(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        now = time.time()
        data["updated_at"] = now
        data.setdefault("created_at", now)
        data.setdefault("status", "ACTIVE")
        tid = data.get("task_id") or data.get("id") or f"task_{uuid.uuid4().hex[:12]}"
        data["task_id"] = tid
        with self._lock:
            self._cache.setdefault("tasks", {}).setdefault(owner_id, {})[tid] = data
        self._persist_kind("tasks")
        return tid

    def delete_task(self, owner_id: str, task_id: str) -> bool:
        self._ensure_loaded("tasks")
        with self._lock:
            owner_map = self._cache.get("tasks", {}).get(owner_id)
            if not owner_map or task_id not in owner_map:
                return False
            del owner_map[task_id]
        self._persist_kind("tasks")
        return True

    # -- Decisions ----------------------------------------------------------

    def list_decisions(self, owner_id: str) -> List[Dict[str, Any]]:
        self._ensure_loaded("decisions")
        with self._lock:
            return list(self._cache.get("decisions", {}).get(owner_id, {}).values())

    def get_decision(self, owner_id: str, decision_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded("decisions")
        with self._lock:
            return self._cache.get("decisions", {}).get(owner_id, {}).get(decision_id)

    def set_decision(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        now = time.time()
        data["updated_at"] = now
        data.setdefault("created_at", now)
        did = data.get("decision_id") or data.get("id") or f"dec_{uuid.uuid4().hex[:12]}"
        data["decision_id"] = did
        with self._lock:
            self._cache.setdefault("decisions", {}).setdefault(owner_id, {})[did] = data
        self._persist_kind("decisions")
        return did

    def delete_decision(self, owner_id: str, decision_id: str) -> bool:
        self._ensure_loaded("decisions")
        with self._lock:
            owner_map = self._cache.get("decisions", {}).get(owner_id)
            if not owner_map or decision_id not in owner_map:
                return False
            del owner_map[decision_id]
        self._persist_kind("decisions")
        return True

    # -- Dates --------------------------------------------------------------

    def list_dates(self, owner_id: str) -> List[Dict[str, Any]]:
        self._ensure_loaded("dates")
        with self._lock:
            return list(self._cache.get("dates", {}).get(owner_id, {}).values())

    def get_date(self, owner_id: str, date_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded("dates")
        with self._lock:
            return self._cache.get("dates", {}).get(owner_id, {}).get(date_id)

    def set_date(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        now = time.time()
        data["updated_at"] = now
        data.setdefault("created_at", now)
        did = data.get("date_id") or data.get("id") or f"date_{uuid.uuid4().hex[:12]}"
        data["date_id"] = did
        with self._lock:
            self._cache.setdefault("dates", {}).setdefault(owner_id, {})[did] = data
        self._persist_kind("dates")
        return did

    def delete_date(self, owner_id: str, date_id: str) -> bool:
        self._ensure_loaded("dates")
        with self._lock:
            owner_map = self._cache.get("dates", {}).get(owner_id)
            if not owner_map or date_id not in owner_map:
                return False
            del owner_map[date_id]
        self._persist_kind("dates")
        return True

    # -- Insights -----------------------------------------------------------

    def list_insights(self, owner_id: str) -> List[Dict[str, Any]]:
        self._ensure_loaded("insights")
        with self._lock:
            insights = list(self._cache.get("insights", {}).get(owner_id, {}).values())
        # Deduplicate by dedup_key, keeping highest confidence
        seen = {}
        for ins in insights:
            key = ins.get("dedup_key") or ins.get("title")
            if key not in seen:
                seen[key] = ins
            else:
                existing = seen[key]
                if ins.get("confidence", 0) > existing.get("confidence", 0):
                    seen[key] = ins
        return list(seen.values())

    def get_insight(self, owner_id: str, insight_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded("insights")
        with self._lock:
            return self._cache.get("insights", {}).get(owner_id, {}).get(insight_id)

    def set_insight(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        now = time.time()
        data["updated_at"] = now
        data.setdefault("created_at", now)
        iid = data.get("insight_id") or data.get("id") or f"ins_{uuid.uuid4().hex[:12]}"
        data["insight_id"] = iid
        data.setdefault("dismissed", False)
        with self._lock:
            self._cache.setdefault("insights", {}).setdefault(owner_id, {})[iid] = data
        self._persist_kind("insights")
        return iid

    def dismiss_insight(self, owner_id: str, insight_id: str) -> bool:
        self._ensure_loaded("insights")
        with self._lock:
            ent = self._cache.get("insights", {}).get(owner_id, {}).get(insight_id)
            if not ent:
                return False
            ent["dismissed"] = True
            ent["updated_at"] = time.time()
        self._persist_kind("insights")
        return True

    def delete_insight(self, owner_id: str, insight_id: str) -> bool:
        self._ensure_loaded("insights")
        with self._lock:
            owner_map = self._cache.get("insights", {}).get(owner_id)
            if not owner_map or insight_id not in owner_map:
                return False
            del owner_map[insight_id]
        self._persist_kind("insights")
        return True

    # -- Execution Plans ----------------------------------------------------

    def _merge_entities(self, pg_entities: List[Dict[str, Any]], json_entities: List[Dict[str, Any]], id_field: str) -> List[Dict[str, Any]]:
        """
        Merge PostgreSQL and JSON entities with timestamp-based conflict resolution.
        
        Policy: 
        - Newer timestamp wins (updated_at for plans/records/events, created_at for briefings)
        - If timestamps equal or missing, JSON wins (offline-first principle)
        - Missing timestamp treated as older than any present timestamp
        - Owner isolation preserved by caller
        """
        merged = {}
        
        # Add PostgreSQL entities first
        for entity in pg_entities:
            eid = entity.get(id_field)
            if eid:
                merged[eid] = entity
        
        # Add JSON entities, resolving conflicts by timestamp
        for entity in json_entities:
            eid = entity.get(id_field)
            if not eid:
                continue
            
            if eid in merged:
                # Conflict - resolve by timestamp
                pg_entity = merged[eid]
                pg_ts = pg_entity.get("updated_at") or pg_entity.get("created_at") or 0
                json_ts = entity.get("updated_at") or entity.get("created_at") or 0
                
                # If timestamps missing or equal, JSON wins (offline-first)
                if json_ts == 0 or pg_ts == 0 or json_ts >= pg_ts:
                    merged[eid] = entity
                # Else keep PostgreSQL version (newer)
            else:
                merged[eid] = entity
        
        return list(merged.values())

    def list_execution_plans(self, owner_id: str) -> List[Dict[str, Any]]:
        self._ensure_loaded("execution_plans")
        plans = []
        if self._pg.is_enabled():
            plans.extend(self._pg.list_execution_plans(owner_id))
        with self._lock:
            json_plans = list(self._cache.get("execution_plans", {}).get(owner_id, {}).values())
            plans = self._merge_entities(plans, json_plans, "plan_id")
        return plans

    def get_execution_plan(self, owner_id: str, plan_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded("execution_plans")
        # Check both backends and resolve by timestamp
        pg_plan = None
        if self._pg.is_enabled():
            pg_plan = self._pg.get_execution_plan(plan_id)
            if pg_plan and pg_plan.get("owner_id") != owner_id:
                pg_plan = None
        
        with self._lock:
            json_plan = self._cache.get("execution_plans", {}).get(owner_id, {}).get(plan_id)
        
        if pg_plan and json_plan:
            pg_ts = pg_plan.get("updated_at") or pg_plan.get("created_at") or 0
            json_ts = json_plan.get("updated_at") or json_plan.get("created_at") or 0
            if json_ts == 0 or pg_ts == 0 or json_ts >= pg_ts:
                return json_plan
            return pg_plan
        elif json_plan:
            return json_plan
        else:
            return pg_plan

    def set_execution_plan(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        data["updated_at"] = time.time()
        pid = data.get("plan_id") or data.get("id") or f"plan_{uuid.uuid4().hex[:12]}"
        data["plan_id"] = pid
        with self._lock:
            self._cache.setdefault("execution_plans", {}).setdefault(owner_id, {})[pid] = data
        self._persist_kind("execution_plans")
        return pid

    def update_execution_plan(self, owner_id: str, plan_id: str, updates: Dict[str, Any]) -> bool:
        self._ensure_loaded("execution_plans")
        with self._lock:
            owner_map = self._cache.get("execution_plans", {}).get(owner_id)
            if not owner_map or plan_id not in owner_map:
                return False
            entity = owner_map[plan_id]
            entity.update(updates)
            entity["updated_at"] = time.time()
        self._persist_kind("execution_plans")
        return True

    def delete_execution_plan(self, owner_id: str, plan_id: str) -> bool:
        self._ensure_loaded("execution_plans")
        with self._lock:
            owner_map = self._cache.get("execution_plans", {}).get(owner_id)
            if not owner_map or plan_id not in owner_map:
                return False
            del owner_map[plan_id]
        self._persist_kind("execution_plans")
        if self._pg.is_enabled():
            self._pg.delete_execution_plan(plan_id)
        return True

    # -- Execution Records --------------------------------------------------

    def list_execution_records(self, owner_id: str, plan_id: Optional[str] = None) -> List[Dict[str, Any]]:
        self._ensure_loaded("execution_records")
        records = []
        if self._pg.is_enabled():
            records.extend(self._pg.list_execution_records(owner_id, plan_id))
        with self._lock:
            json_records = list(self._cache.get("execution_records", {}).get(owner_id, {}).values())
            if plan_id:
                json_records = [r for r in json_records if r.get("plan_id") == plan_id]
            records = self._merge_entities(records, json_records, "record_id")
        return records

    def get_execution_record(self, owner_id: str, record_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded("execution_records")
        pg_record = None
        if self._pg.is_enabled():
            pg_record = self._pg.get_execution_record(record_id)
            if pg_record and pg_record.get("owner_id") != owner_id:
                pg_record = None
        
        with self._lock:
            json_record = self._cache.get("execution_records", {}).get(owner_id, {}).get(record_id)
        
        if pg_record and json_record:
            pg_ts = pg_record.get("updated_at") or pg_record.get("created_at") or 0
            json_ts = json_record.get("updated_at") or json_record.get("created_at") or 0
            if json_ts == 0 or pg_ts == 0 or json_ts >= pg_ts:
                return json_record
            return pg_record
        elif json_record:
            return json_record
        else:
            return pg_record

    def set_execution_record(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        rid = data.get("record_id") or data.get("id") or f"rec_{uuid.uuid4().hex[:12]}"
        data["record_id"] = rid
        with self._lock:
            self._cache.setdefault("execution_records", {}).setdefault(owner_id, {})[rid] = data
        self._persist_kind("execution_records")
        return rid

    def update_execution_record(self, owner_id: str, record_id: str, updates: Dict[str, Any]) -> bool:
        self._ensure_loaded("execution_records")
        with self._lock:
            owner_map = self._cache.get("execution_records", {}).get(owner_id)
            if not owner_map or record_id not in owner_map:
                return False
            entity = owner_map[record_id]
            entity.update(updates)
        self._persist_kind("execution_records")
        return True

    # -- Execution Events ---------------------------------------------------

    def list_execution_events(self, owner_id: str, plan_id: Optional[str] = None) -> List[Dict[str, Any]]:
        self._ensure_loaded("execution_events")
        events = []
        if self._pg.is_enabled():
            events.extend(self._pg.list_execution_events(owner_id, plan_id))
        with self._lock:
            json_events = list(self._cache.get("execution_events", {}).get(owner_id, {}).values())
            if plan_id:
                json_events = [e for e in json_events if e.get("plan_id") == plan_id]
            events = self._merge_entities(events, json_events, "event_id")
        return events

    def add_execution_event(self, owner_id: str, plan_id: str, action_id: str,
                           event_type: str, from_status: Optional[str],
                           to_status: Optional[str], reason: str) -> str:
        event_id = f"evt_{uuid.uuid4().hex[:12]}"
        timestamp = time.time()
        data = {
            "event_id": event_id,
            "owner_id": owner_id,
            "plan_id": plan_id,
            "action_id": action_id,
            "event_type": event_type,
            "from_status": from_status,
            "to_status": to_status,
            "reason": reason,
            "timestamp": timestamp,
        }
        with self._lock:
            self._cache.setdefault("execution_events", {}).setdefault(owner_id, {})[event_id] = data
        self._persist_kind("execution_events")
        if self._pg.is_enabled():
            self._pg.save_execution_event(owner_id, plan_id, action_id, event_type,
                                         from_status, to_status, reason, event_id, timestamp)
        return event_id

    # -- Daily Briefings ----------------------------------------------------

    def list_daily_briefings(self, owner_id: str, limit: int = 30) -> List[Dict[str, Any]]:
        self._ensure_loaded("daily_briefings")
        briefings = []
        if self._pg.is_enabled():
            briefings.extend(self._pg.list_daily_briefings(owner_id, limit))
        with self._lock:
            json_briefings = list(self._cache.get("daily_briefings", {}).get(owner_id, {}).values())
            briefings = self._merge_entities(briefings, json_briefings, "briefing_id")
        return sorted(briefings, key=lambda x: x.get("date", ""), reverse=True)[:limit]

    def get_daily_briefing(self, owner_id: str, date: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded("daily_briefings")
        pg_briefing = None
        if self._pg.is_enabled():
            pg_briefing = self._pg.get_daily_briefing(owner_id, date)
            if pg_briefing and pg_briefing.get("owner_id") != owner_id:
                pg_briefing = None
        
        with self._lock:
            json_briefing = None
            for briefing in self._cache.get("daily_briefings", {}).get(owner_id, {}).values():
                if briefing.get("date") == date:
                    json_briefing = briefing
                    break
        
        if pg_briefing and json_briefing:
            pg_ts = pg_briefing.get("created_at") or 0
            json_ts = json_briefing.get("created_at") or 0
            if json_ts == 0 or pg_ts == 0 or json_ts >= pg_ts:
                return json_briefing
            return pg_briefing
        elif json_briefing:
            return json_briefing
        else:
            return pg_briefing

    def set_daily_briefing(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        bid = data.get("briefing_id") or data.get("id") or f"db_{uuid.uuid4().hex[:12]}"
        data["briefing_id"] = bid
        data.setdefault("created_at", time.time())
        with self._lock:
            self._cache.setdefault("daily_briefings", {}).setdefault(owner_id, {})[bid] = data
        self._persist_kind("daily_briefings")
        if self._pg.is_enabled():
            from core.v15.proactive import DailyBriefing
            briefing = DailyBriefing(
                owner_id=owner_id,
                date=data.get("date", ""),
                top_priorities=data.get("top_priorities", []),
                upcoming_deadlines=data.get("upcoming_deadlines", []),
                important_blockers=data.get("important_blockers", []),
                project_changes=data.get("project_changes", []),
                recommended_actions=data.get("recommended_actions", []),
                insights=data.get("insights", []),
            )
            self._pg.save_daily_briefing(briefing, briefing_id=bid)
        return bid

    # -- Weekly Briefings ---------------------------------------------------

    def list_weekly_briefings(self, owner_id: str, limit: int = 12) -> List[Dict[str, Any]]:
        self._ensure_loaded("weekly_briefings")
        briefings = []
        if self._pg.is_enabled():
            briefings.extend(self._pg.list_weekly_briefings(owner_id, limit))
        with self._lock:
            json_briefings = list(self._cache.get("weekly_briefings", {}).get(owner_id, {}).values())
            briefings = self._merge_entities(briefings, json_briefings, "briefing_id")
        return sorted(briefings, key=lambda x: x.get("week_start", ""), reverse=True)[:limit]

    def get_weekly_briefing(self, owner_id: str, week_start: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded("weekly_briefings")
        pg_briefing = None
        if self._pg.is_enabled():
            pg_briefing = self._pg.get_weekly_briefing(owner_id, week_start)
            if pg_briefing and pg_briefing.get("owner_id") != owner_id:
                pg_briefing = None
        
        with self._lock:
            json_briefing = None
            for briefing in self._cache.get("weekly_briefings", {}).get(owner_id, {}).values():
                if briefing.get("week_start") == week_start:
                    json_briefing = briefing
                    break
        
        if pg_briefing and json_briefing:
            pg_ts = pg_briefing.get("created_at") or 0
            json_ts = json_briefing.get("created_at") or 0
            if json_ts == 0 or pg_ts == 0 or json_ts >= pg_ts:
                return json_briefing
            return pg_briefing
        elif json_briefing:
            return json_briefing
        else:
            return pg_briefing

    def set_weekly_briefing(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        bid = data.get("briefing_id") or data.get("id") or f"wb_{uuid.uuid4().hex[:12]}"
        data["briefing_id"] = bid
        data.setdefault("created_at", time.time())
        with self._lock:
            self._cache.setdefault("weekly_briefings", {}).setdefault(owner_id, {})[bid] = data
        self._persist_kind("weekly_briefings")
        if self._pg.is_enabled():
            from core.v15.proactive import WeeklyBriefing
            briefing = WeeklyBriefing(
                owner_id=owner_id,
                week_start=data.get("week_start", ""),
                week_end=data.get("week_end", ""),
                goal_progress=data.get("goal_progress", []),
                project_health=data.get("project_health", []),
                completed_commitments=data.get("completed_commitments", []),
                overdue_work=data.get("overdue_work", []),
                upcoming_milestones=data.get("upcoming_milestones", []),
                suggested_adjustments=data.get("suggested_adjustments", []),
                insights=data.get("insights", []),
            )
            self._pg.save_weekly_briefing(briefing, briefing_id=bid)
        return bid

    # -- Goal Decompositions --------------------------------------------------

    def list_goal_decompositions(self, owner_id: str) -> List[Dict[str, Any]]:
        self._ensure_loaded("goal_decompositions")
        with self._lock:
            return list(self._cache.get("goal_decompositions", {}).get(owner_id, {}).values())

    def get_goal_decomposition(self, owner_id: str, decomposition_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded("goal_decompositions")
        with self._lock:
            return self._cache.get("goal_decompositions", {}).get(owner_id, {}).get(decomposition_id)

    def get_goal_decomposition_by_goal(self, owner_id: str, goal_id: str) -> Optional[Dict[str, Any]]:
        """Get the decomposition for a specific goal (assuming one per goal)."""
        self._ensure_loaded("goal_decompositions")
        with self._lock:
            for decomp in self._cache.get("goal_decompositions", {}).get(owner_id, {}).values():
                if decomp.get("goal_id") == goal_id:
                    return decomp
        return None

    def set_goal_decomposition(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        now = time.time()
        data["updated_at"] = now
        data.setdefault("created_at", now)
        goal_id = data.get("goal_id")
        did = data.get("decomposition_id") or data.get("id")
        
        with self._lock:
            # Enforce one decomposition per goal - update existing if present
            if goal_id:
                existing = self.get_goal_decomposition_by_goal(owner_id, goal_id)
                if existing:
                    did = existing.get("decomposition_id")
                    data["decomposition_id"] = did
                    data["created_at"] = existing.get("created_at", now)
                    self._cache.setdefault("goal_decompositions", {}).setdefault(owner_id, {})[did] = data
                    self._persist_kind("goal_decompositions")
                    return did
            
            did = did or f"dec_{uuid.uuid4().hex[:12]}"
            data["decomposition_id"] = did
            self._cache.setdefault("goal_decompositions", {}).setdefault(owner_id, {})[did] = data
            self._persist_kind("goal_decompositions")
            return did

    def delete_goal_decomposition(self, owner_id: str, decomposition_id: str) -> bool:
        self._ensure_loaded("goal_decompositions")
        with self._lock:
            owner_map = self._cache.get("goal_decompositions", {}).get(owner_id)
            if not owner_map or decomposition_id not in owner_map:
                return False
            del owner_map[decomposition_id]
        self._persist_kind("goal_decompositions")
        return True

    # -- Goal Milestones ------------------------------------------------------

    def list_goal_milestones(self, owner_id: str, goal_id: Optional[str] = None) -> List[Dict[str, Any]]:
        self._ensure_loaded("goal_milestones")
        with self._lock:
            milestones = list(self._cache.get("goal_milestones", {}).get(owner_id, {}).values())
        if goal_id:
            milestones = [m for m in milestones if m.get("goal_id") == goal_id]
        return milestones

    def get_goal_milestone(self, owner_id: str, milestone_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded("goal_milestones")
        with self._lock:
            return self._cache.get("goal_milestones", {}).get(owner_id, {}).get(milestone_id)

    def set_goal_milestone(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        now = time.time()
        data["updated_at"] = now
        data.setdefault("created_at", now)
        mid = data.get("milestone_id") or data.get("id") or f"ms_{uuid.uuid4().hex[:12]}"
        data["milestone_id"] = mid
        with self._lock:
            self._cache.setdefault("goal_milestones", {}).setdefault(owner_id, {})[mid] = data
        self._persist_kind("goal_milestones")
        return mid

    def delete_goal_milestone(self, owner_id: str, milestone_id: str) -> bool:
        self._ensure_loaded("goal_milestones")
        with self._lock:
            owner_map = self._cache.get("goal_milestones", {}).get(owner_id)
            if not owner_map or milestone_id not in owner_map:
                return False
            del owner_map[milestone_id]
        self._persist_kind("goal_milestones")
        return True

    def list_milestones_for_goal(self, owner_id: str, goal_id: str) -> List[Dict[str, Any]]:
        """Get all milestones for a specific goal, ordered by order field."""
        milestones = self.list_goal_milestones(owner_id, goal_id)
        milestones.sort(key=lambda m: m.get("order", 0))
        return milestones

    # -- Reset (tests) ------------------------------------------------------

    def reset(self) -> None:
        """Clear all in-memory cache and on-disk data. Test-only."""
        with self._lock:
            self._cache = {k: {} for k in ENTITY_FILES}
            self._loaded = set()
        for kind in ENTITY_FILES:
            _atomic_write_json(_path_for(kind), {})

    def owner_ids(self) -> List[str]:
        """Return all owner_ids that have any data (for dashboard listing)."""
        ids: set = set()
        with self._lock:
            for kind_cache in self._cache.values():
                ids.update(kind_cache.keys())
        return sorted(ids)

    def get_storage_stats(self) -> Dict[str, Any]:
        """Get storage statistics for monitoring."""
        stats = {"json": {}, "postgres": {"enabled": self._pg.is_enabled()}}
        with self._lock:
            for kind in ENTITY_FILES:
                path = _path_for(kind)
                if path.exists():
                    stats["json"][kind] = path.stat().st_size
                else:
                    stats["json"][kind] = 0
        return stats


# Global singleton
personal_store = PersonalStore()