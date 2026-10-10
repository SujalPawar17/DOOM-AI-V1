"""
DOOM V3.3 — Autonomous Task Engine with Checkpoint/Resume
Maintains the full lifecycle of tasks, step-by-step progress, checklists, execution traces,
and persistent checkpoints for crash recovery and provider outage handling.
"""

from enum import Enum
from dataclasses import dataclass, field, asdict
import time
import uuid
import json
import os
import threading
from typing import List, Dict, Any, Optional, Callable, Tuple
from contextlib import contextmanager
from contextvars import ContextVar
from core.state_machine import state_machine, DoomState
from database.postgres_db import postgres_manager

# V14.1: identity of the request driving the legacy engine, so approvals can be bound to it.
_LEGACY_REQUESTER: ContextVar[Optional[Dict[str, str]]] = ContextVar("doom_legacy_requester", default=None)


@contextmanager
def legacy_request_identity(identity: Any):
    """Record the (authenticated) requester for approvals raised during this request."""
    value = None
    if identity is not None:
        value = {"owner_id": str(getattr(identity, "owner_id", "") or ""),
                 "session_id": str(getattr(identity, "session_id", "") or "")}
    token = _LEGACY_REQUESTER.set(value)
    try:
        yield
    finally:
        _LEGACY_REQUESTER.reset(token)


def _emit_task_status_safe(task_id: str, status: str) -> None:
    """Observational V6.2.1 emit. Must not affect task outcome."""
    try:
        from proactive.emitters import emit_task_status
        emit_task_status(entity_id=task_id, status=status)
    except Exception:
        pass



class TaskStatus(str, Enum):
    CREATED = "CREATED"
    PLANNING = "PLANNING"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"                    # V3.3: Paused for provider outage / waiting
    WAITING_FOR_APPROVAL = "WAITING_FOR_APPROVAL"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    PARTIAL_SUCCESS = "PARTIAL_SUCCESS"   # V3.3: Some steps done, others blocked/failed
    FAILED = "FAILED"
    CANCELLING = "CANCELLING"             # V4.2: In-flight cancellation draining
    CANCELLED = "CANCELLED"
    RECOVERY_REQUIRED = "RECOVERY_REQUIRED" # V4.2: State corrupted/unknown, requires human reconciliation


class StepStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"         # V3.3: Cannot proceed due to dependency/provider
    SKIPPED = "skipped"         # V3.3: Idempotent skip (already done)


class VerificationStatus(str, Enum):
    NOT_VERIFIED = "not_verified"
    VERIFIED = "verified"
    VERIFICATION_FAILED = "verification_failed"
    NOT_APPLICABLE = "not_applicable"


class FinalResponseStatus(str, Enum):
    SUCCESS = "success"
    PARTIAL_SUCCESS = "partial_success"
    BLOCKED = "blocked"
    PAUSED = "paused"
    FAILED = "failed"
    CANCELLED = "cancelled"
    RECOVERY_REQUIRED = "recovery_required"
    WAITING_FOR_APPROVAL = "waiting_for_approval"


@dataclass
class TaskStep:
    index: int
    description: str
    status: StepStatus = StepStatus.PENDING
    tool_name: Optional[str] = None
    tool_args: Optional[Dict[str, Any]] = None
    tool_output: Optional[str] = None
    error: Optional[str] = None
    # V3.3: Verification and artifact tracking
    verification_status: VerificationStatus = VerificationStatus.NOT_VERIFIED
    artifacts: List[Dict[str, Any]] = field(default_factory=list)
    retry_count: int = 0
    started_at: Optional[str] = None
    completed_at: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value
        d["verification_status"] = self.verification_status.value
        return d


@dataclass
class Task:
    task_id: str
    goal: str
    task_type: str = "QUERY"  # DIRECT, QUERY, ACTION, MULTI_STEP, AUTONOMOUS
    status: TaskStatus = TaskStatus.CREATED
    progress: int = 0
    current_step: str = "Initializing goal..."
    steps: List[TaskStep] = field(default_factory=list)
    tools_used: List[str] = field(default_factory=list)
    models_used: List[str] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: time.strftime("%H:%M:%S"))
    updated_at: str = field(default_factory=lambda: time.strftime("%H:%M:%S"))
    start_time: float = field(default_factory=time.time)
    duration_ms: float = 0.0
    result: Optional[str] = None
    error: Optional[str] = None
    user_approval_required: bool = False
    pending_tool_call: Optional[Dict[str, Any]] = None
    # V3.3: Checkpoint/Resume fields
    plan: Optional[Dict[str, Any]] = None
    checkpoint: Optional[Dict[str, Any]] = None
    final_response_status: FinalResponseStatus = FinalResponseStatus.SUCCESS
    termination_reason: Optional[str] = None
    resume_available: bool = True

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value
        d["final_response_status"] = self.final_response_status.value
        d["steps"] = [s.to_dict() if isinstance(s, TaskStep) else s for s in self.steps]
        return d

    def to_checkpoint(self) -> Dict[str, Any]:
        """Serialize task to checkpoint format for persistence."""
        return {
            "task_id": self.task_id,
            "goal": self.goal,
            "task_type": self.task_type,
            "status": self.status.value,
            "current_step": self.current_step,
            "completed_steps": [s.to_dict() for s in self.steps if s.status in (StepStatus.SUCCEEDED, StepStatus.SKIPPED)],
            "remaining_steps": [s.to_dict() for s in self.steps if s.status in (StepStatus.PENDING, StepStatus.RUNNING)],
            "failed_steps": [s.to_dict() for s in self.steps if s.status == StepStatus.FAILED],
            "blocked_steps": [s.to_dict() for s in self.steps if s.status == StepStatus.BLOCKED],
            "artifacts": [a for s in self.steps for a in s.artifacts],
            "tool_results": [],  # Filled by orchestrator
            "verification_results": [],  # Filled by orchestrator
            "models_used": self.models_used,
            "retry_counts": {f"step_{s.index}": s.retry_count for s in self.steps if s.retry_count > 0},
            "termination_reason": self.termination_reason,
            "created_at": self.created_at,
            "updated_at": time.strftime("%H:%M:%S"),
            "final_response_status": self.final_response_status.value,
            "resume_available": self.resume_available,
        }


# V14.12: the ONLY safe, dashboard-facing projection of a Task/TaskStep. An explicit ALLOWLIST,
# never a blocklist -- a field added to Task or TaskStep in the future is excluded by default
# rather than leaked by default. Deliberately excludes pending_tool_call (contains operation_token,
# the exact secret approve_task_action() validates via hmac.compare_digest), plan, checkpoint,
# models_used, termination_reason, user_approval_required, and final_response_status: all internal
# execution/approval state, never dashboard fields. Task.to_dict()/asdict() and TaskEngine's existing
# get_active_task_dict()/get_history_dicts()/get_resumable_tasks()/get_task_by_id() are UNCHANGED --
# other internal callers (approve_task_action, the legacy approval/resume path, existing tests) keep
# receiving the full internal shape; only the dashboard-facing call sites in dashboard/server.py are
# changed to pass their output through this projection before it reaches a response body.
PUBLIC_TASK_FIELDS = (
    "task_id", "goal", "status", "progress", "current_step",
    "created_at", "start_time", "duration_ms", "result", "error", "tools_used",
)
PUBLIC_TASK_STEP_FIELDS = ("index", "description", "status")


def task_step_to_public_dict(step_dict: Dict[str, Any]) -> Dict[str, Any]:
    """`step_dict` is already a dict (from Task.to_dict()'s own TaskStep.to_dict() mapping) --
    never a raw TaskStep object. Excludes tool_name/tool_args/tool_output/artifacts/retry_count/
    verification_status/started_at/completed_at: the first three in particular can carry real user
    content (file paths, file contents, command text) that a step's raw tool call touched."""
    return {k: step_dict.get(k) for k in PUBLIC_TASK_STEP_FIELDS}


def task_dict_to_public_dict(d: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Projects an already-serialized task dict (as returned by Task.to_dict()) down to the public
    allowlist. Accepts the dict form (not a Task) so it composes directly with the existing
    get_active_task_dict()/get_history_dicts()/get_resumable_tasks() return shapes without needing
    a second serialization path."""
    if not d:
        return None
    out = {k: d.get(k) for k in PUBLIC_TASK_FIELDS}
    out["steps"] = [task_step_to_public_dict(s) for s in (d.get("steps") or [])]
    return out


class TaskEngine:
    """Central manager for active and historical autonomous tasks with checkpoint persistence."""

    def __init__(self):
        self._active_task: Optional[Task] = None
        self._task_history: List[Task] = []
        self._max_history = 30
        self._checkpoint_dir = os.path.join(os.path.expanduser("~"), ".doom", "checkpoints")
        os.makedirs(self._checkpoint_dir, exist_ok=True)
        self._state_broadcaster: Optional[Callable[[Dict[str, Any]], None]] = None
        # V14.x: engine-global lock serializing every read-then-mutate touching pending_tool_call
        # or a WAITING_FOR_APPROVAL transition (require_user_approval/approve_task_action/
        # cancel_task/resume_task). One lock, not per-task, because this engine holds exactly one
        # _active_task slot -- there is no legitimate concurrency across tasks to preserve, and a
        # single lock makes deadlock structurally impossible (no acquisition ordering to get
        # wrong). Never held across PostgreSQL/file I/O or broadcast calls -- only in-memory field
        # reads/writes happen inside it.
        self._approval_lock = threading.Lock()
        # V14.x: checkpoint-correctness fix. create_task() can reassign self._active_task to a
        # brand-new Task on another thread between a transition finishing and its checkpoint being
        # written -- _save_checkpoint() must therefore never implicitly trust self._active_task.
        # Separately, two checkpoint writes for the SAME task can be in flight concurrently (e.g.
        # an approval and a near-simultaneous cancellation); _checkpoint_seq_counter hands out a
        # strictly increasing number per checkpoint ATTEMPT, captured at snapshot time (inside
        # _approval_lock for the four approval methods, so it reflects true mutation order even
        # though the write itself happens later, unlocked). _checkpoint_latest_seq tracks the
        # highest seq actually accepted per task_id so a write with a lower seq -- a stale
        # snapshot that lost the race to reach disk/DB first -- is skipped rather than overwriting
        # newer data with older, regardless of which write physically executes first.
        # _checkpoint_seq_lock only ever guards the trivial counter increment; _checkpoint_write_lock
        # guards the compare-and-skip plus the actual I/O. Neither ever acquires _approval_lock, so
        # _approval_lock -> _checkpoint_seq_lock is the only nesting order used anywhere, and it
        # cannot deadlock.
        self._checkpoint_seq_lock = threading.Lock()
        self._checkpoint_write_lock = threading.Lock()
        self._checkpoint_seq_counter = 0
        self._checkpoint_latest_seq: Dict[str, int] = {}

    def set_state_broadcaster(self, broadcaster: Callable[[Dict[str, Any]], None]) -> None:
        """Registers a callback for broadcasting task state changes to WebSocket clients."""
        self._state_broadcaster = broadcaster

    def _broadcast_task_state(self, event_type: str, **extra) -> None:
        """Broadcasts task state change to registered WebSocket clients."""
        if not self._state_broadcaster or not self._active_task:
            return
        try:
            from observability.telemetry import emit
            name_map = {
                "TASK_CREATED": "task.created",
                "PLAN_SET": "task.planning",
                "TASK_COMPLETED": "task.completed",
                "TASK_PARTIAL": "task.partial_success",
                "TASK_PAUSED": "task.paused",
                "TASK_FAILED": "task.failed",
                "TASK_CANCELLED": "task.cancelled",
            }
            emit(
                name_map.get(event_type, "task.running"),
                "task",
                component="task_engine",
                operation=event_type.lower(),
                attributes={"event": name_map.get(event_type, event_type.lower())[:40]},
            )
            payload = {
                "type": "task_state",
                "event": event_type,
                "task_id": self._active_task.task_id,
                "status": self._active_task.status.value,
                "current_step": self._active_task.current_step,
                "progress": self._active_task.progress,
                "resume_available": self._active_task.resume_available,
                "timestamp": time.strftime("%H:%M:%S"),
                "ts_unix_ms": int(time.time() * 1000),
            }
            if "step_count" in extra:
                payload["step_count"] = extra["step_count"]
            if "task_type" in extra:
                payload["task_type"] = extra["task_type"]
            self._state_broadcaster(payload)
        except Exception:
            pass

    @property
    def active_task(self) -> Optional[Task]:
        return self._active_task

    def get_active_task(self) -> Optional[Task]:
        return self._active_task

    def create_task(self, goal: str, task_type: str = "QUERY") -> Task:
        """Initializes a new autonomous task and marks it active."""
        task_id = f"task_{int(time.time())}_{uuid.uuid4().hex[:6]}"
        task = Task(task_id=task_id, goal=goal, task_type=task_type, status=TaskStatus.CREATED)
        self._active_task = task
        self._task_history.insert(0, task)
        if len(self._task_history) > self._max_history:
            self._task_history.pop()

        state_machine.transition_to(DoomState.PLANNING, f"Planning: {goal[:40]}...", task_id=task_id)
        from core.reliability.correlation import get_current_correlation
        from observability.telemetry import emit
        c = get_current_correlation()
        c.task_id = task_id
        emit("task.created", "task", component="task_engine", operation="create", attributes={"event": "task.created"})
        self._broadcast_task_state("TASK_CREATED", task_type=task_type)
        return task

    def set_plan_steps(self, step_descriptions: List[str], plan: Optional[Dict[str, Any]] = None) -> None:
        """Sets planned steps for the active task."""
        if not self._active_task:
            return
        steps = []
        for idx, desc in enumerate(step_descriptions):
            steps.append(TaskStep(index=idx + 1, description=desc, status=StepStatus.PENDING))
        if steps:
            steps[0].status = StepStatus.RUNNING
            steps[0].started_at = time.strftime("%H:%M:%S")
            self._active_task.current_step = steps[0].description
        self._active_task.steps = steps
        self._active_task.plan = plan
        self._active_task.status = TaskStatus.RUNNING
        self._update_progress()
        state_machine.transition_to(DoomState.EXECUTING, self._active_task.current_step, task_id=self._active_task.task_id)
        self._save_checkpoint()
        self._broadcast_task_state("PLAN_SET", step_count=len(steps))

    def advance_step(self, step_index: int, tool_name: Optional[str] = None, output: Optional[str] = None, success: bool = True, artifacts: Optional[List[Dict[str, Any]]] = None) -> None:
        """Marks a step completed and moves to the next."""
        if not self._active_task or not self._active_task.steps:
            return

        for s in self._active_task.steps:
            if s.index == step_index:
                s.status = StepStatus.SUCCEEDED if success else StepStatus.FAILED
                s.tool_name = tool_name
                s.tool_output = output
                s.error = None if success else output
                s.completed_at = time.strftime("%H:%M:%S")
                if artifacts:
                    s.artifacts = artifacts
            elif s.index == step_index + 1:
                s.status = StepStatus.RUNNING
                s.started_at = time.strftime("%H:%M:%S")
                self._active_task.current_step = s.description

        if tool_name and tool_name not in self._active_task.tools_used:
            self._active_task.tools_used.append(tool_name)

        self._active_task.updated_at = time.strftime("%H:%M:%S")
        self._update_progress()
        self._save_checkpoint()
        self._broadcast_task_state("STEP_ADVANCED", step_index=step_index, tool_name=tool_name, success=success)

    def mark_step_blocked(self, step_index: int, reason: str) -> None:
        """Marks a step as blocked (e.g., waiting for provider)."""
        if not self._active_task or not self._active_task.steps:
            return
        for s in self._active_task.steps:
            if s.index == step_index:
                s.status = StepStatus.BLOCKED
                s.error = reason
                s.completed_at = time.strftime("%H:%M:%S")
        self._active_task.updated_at = time.strftime("%H:%M:%S")
        self._update_progress()
        self._save_checkpoint()
        self._broadcast_task_state("STEP_BLOCKED", step_index=step_index, reason=reason)

    def record_tool_call(self, tool_name: str, model_name: Optional[str] = None) -> None:
        """Logs a tool or model execution in the active task."""
        if not self._active_task:
            return
        if tool_name and tool_name not in self._active_task.tools_used:
            self._active_task.tools_used.append(tool_name)
        if model_name and model_name not in self._active_task.models_used:
            self._active_task.models_used.append(model_name)

    def complete_task(self, final_result: str, final_response_status: FinalResponseStatus = FinalResponseStatus.SUCCESS, termination_reason: Optional[str] = None) -> None:
        """Marks active task as successfully completed."""
        if not self._active_task:
            return
        self._active_task.status = TaskStatus.COMPLETED
        self._active_task.progress = 100
        self._active_task.result = final_result
        self._active_task.final_response_status = final_response_status
        self._active_task.termination_reason = termination_reason
        self._active_task.duration_ms = round((time.time() - self._active_task.start_time) * 1000, 2)
        for s in self._active_task.steps:
            if s.status in (StepStatus.PENDING, StepStatus.RUNNING):
                s.status = StepStatus.SUCCEEDED

        state_machine.transition_to(DoomState.COMPLETED, "Goal accomplished, Boss.", task_id=self._active_task.task_id)
        self._save_checkpoint()
        self._broadcast_task_state("TASK_COMPLETED", result=final_result, final_status=final_response_status.value)
        completed_id = self._active_task.task_id
        _emit_task_status_safe(completed_id, TaskStatus.COMPLETED.value)
        self._active_task = None
        state_machine.transition_to(DoomState.IDLE, "Standing by, Boss.")

    def complete_task_partial(self, final_result: str, termination_reason: Optional[str] = None) -> None:
        """Marks active task as partially completed (some steps succeeded, others blocked/failed)."""
        if not self._active_task:
            return
        self._active_task.status = TaskStatus.PARTIAL_SUCCESS
        self._active_task.result = final_result
        self._active_task.final_response_status = FinalResponseStatus.PARTIAL_SUCCESS
        self._active_task.termination_reason = termination_reason
        self._active_task.duration_ms = round((time.time() - self._active_task.start_time) * 1000, 2)

        state_machine.transition_to(DoomState.COMPLETED, f"Partially completed: {termination_reason}", task_id=self._active_task.task_id)
        self._save_checkpoint()
        self._broadcast_task_state("TASK_PARTIAL", result=final_result, termination_reason=termination_reason)
        completed_id = self._active_task.task_id
        self._active_task = None
        state_machine.transition_to(DoomState.IDLE, "Standing by, Boss.")

    def pause_task(self, reason: str) -> None:
        """Pauses the active task (e.g., for provider outage)."""
        if not self._active_task:
            return
        self._active_task.status = TaskStatus.PAUSED
        self._active_task.termination_reason = reason
        self._active_task.final_response_status = FinalResponseStatus.BLOCKED
        self._active_task.resume_available = True
        state_machine.transition_to(DoomState.PROCESSING, f"Paused: {reason}", task_id=self._active_task.task_id)
        self._save_checkpoint()
        self._broadcast_task_state("TASK_PAUSED", reason=reason, resume_available=True)

    def fail_task(self, error_message: str) -> None:
        """Marks active task as failed."""
        if not self._active_task:
            return
        self._active_task.status = TaskStatus.FAILED
        self._active_task.error = error_message
        self._active_task.final_response_status = FinalResponseStatus.FAILED
        self._active_task.duration_ms = round((time.time() - self._active_task.start_time) * 1000, 2)
        state_machine.transition_to(DoomState.ERROR, f"Task failure: {error_message[:40]}", task_id=self._active_task.task_id)
        self._save_checkpoint()
        self._broadcast_task_state("TASK_FAILED", error=error_message)
        failed_id = self._active_task.task_id
        _emit_task_status_safe(failed_id, TaskStatus.FAILED.value)
        self._active_task = None
        state_machine.transition_to(DoomState.IDLE, "Standing by, Boss.")

    def _new_pending_approval(self, tool_name: str, tool_args: Dict[str, Any],
                              operation_id: Optional[str] = None) -> Tuple[Dict[str, Any], str]:
        """The ONE constructor of a legacy pending approval (V14.4 D4: the resume path uses it too).
        Bound to task + tool + args, unguessable (random nonce), requester-bound, time-stamped."""
        import hashlib
        import secrets
        args_repr = json.dumps(tool_args, sort_keys=True, default=str)
        op_token = hashlib.sha256(
            f"{self._active_task.task_id}::{tool_name}::{args_repr}::{secrets.token_hex(16)}".encode()).hexdigest()[:32]
        requester = _LEGACY_REQUESTER.get() or {}
        return {
            "name": tool_name,
            "args": tool_args,
            "operation_id": operation_id or f"op_{time.time_ns()}",
            "operation_token": op_token,
            "timestamp": time.time(),
            "requester_owner": requester.get("owner_id", ""),
            "requester_session": requester.get("session_id", ""),
        }, op_token

    def require_user_approval(self, tool_name: str, tool_args: Dict[str, Any], operation_id: Optional[str] = None) -> str:
        """Pauses task execution until user authorizes a high-risk tool. Returns operation token."""
        with self._approval_lock:
            if not self._active_task:
                return ""
            self._active_task.status = TaskStatus.WAITING_FOR_APPROVAL
            self._active_task.user_approval_required = True
            pending, op_token = self._new_pending_approval(tool_name, tool_args, operation_id)
            self._active_task.pending_tool_call = pending
            task_id, checkpoint, seq = self._snapshot_checkpoint_locked(self._active_task)

        state_machine.transition_to(
            DoomState.WAITING_FOR_APPROVAL,
            f"Authorization required: {tool_name}",
            task_id=task_id
        )
        self._write_checkpoint(task_id, checkpoint, seq)
        _emit_task_status_safe(task_id, TaskStatus.WAITING_FOR_APPROVAL.value)
        return op_token

    def approve_task_action(self, task_id: str, operation_token: Optional[str] = None, *,
                            approver_owner: Optional[str] = None, approver_session: str = "") -> Tuple[bool, str]:
        """
        Validates approval binding, guards against stale approvals, changed actions,
        or approving a non-waiting task.

        V14.1: the operation token is mandatory; the approver must be the owner (the HTTP
        route passes the authenticated session owner; omitted = trusted in-process caller,
        i.e. the configured owner) and, when the request was made from a session, the
        approval must come from that same session.
        """
        with self._approval_lock:
            task = self._active_task if (self._active_task and self._active_task.task_id == task_id) else self.get_task_by_id(task_id)
            if not task:
                return False, "Task not found"
            if task.status != TaskStatus.WAITING_FOR_APPROVAL:
                return False, f"Task is not waiting for approval (current status: {task.status.value})"
            if not task.pending_tool_call:
                return False, "No pending action awaiting approval"

            # Check for stale approval (older than 10 minutes)
            req_time = task.pending_tool_call.get("timestamp", 0)
            if req_time and (time.time() - req_time > 600.0):
                return False, "Approval has expired (stale > 10m)"

            # V14.1: operation token is mandatory and must match (constant-time)
            import hmac
            expected_token = str(task.pending_tool_call.get("operation_token") or "")
            if not operation_token or not expected_token:
                return False, "Approval token required"
            if not hmac.compare_digest(str(operation_token).encode(), expected_token.encode()):
                return False, "Approval token mismatch: underlying action or arguments changed"

            # V14.1: owner + session binding
            from proactive.config import OWNER_ID
            owner = OWNER_ID if approver_owner is None else str(approver_owner)
            required_owner = str(task.pending_tool_call.get("requester_owner") or OWNER_ID)
            if not owner or owner != required_owner:
                return False, "Approver is not the task owner"
            required_session = str(task.pending_tool_call.get("requester_session") or "")
            if required_session and str(approver_session or "") != required_session:
                return False, "Approval must come from the requesting session"

            task.user_approval_required = False
            task.pending_tool_call = None
            task.status = TaskStatus.RUNNING
            cp_task_id, checkpoint, seq = self._snapshot_checkpoint_locked(task)

        state_machine.transition_to(DoomState.EXECUTING, "Action approved by Boss.", task_id=task_id)
        self._write_checkpoint(cp_task_id, checkpoint, seq)
        return True, "Approved"

    def cancel_task(self, task_id: str, reason: str = "User cancellation") -> Optional[Task]:
        """
        Transitions task to CANCELLING -> CANCELLED.
        Drains active execution and reconciles state.
        """
        with self._approval_lock:
            task = self._active_task if (self._active_task and self._active_task.task_id == task_id) else self.get_task_by_id(task_id)
            if not task:
                return None

            task.status = TaskStatus.CANCELLING
            for s in task.steps:
                if s.status in (StepStatus.PENDING, StepStatus.RUNNING, StepStatus.BLOCKED):
                    s.status = StepStatus.FAILED
                    s.error = f"Cancelled: {reason}"

            task.status = TaskStatus.CANCELLED
            task.final_response_status = FinalResponseStatus.CANCELLED
            task.termination_reason = reason
            task.error = reason
            task.resume_available = False
            # V14.x: a pending approval can never outlive the task it belonged to -- clearing it
            # here (not just gating on status elsewhere) makes "pending_tool_call is non-null iff
            # status == WAITING_FOR_APPROVAL" a true invariant, and closes the race where an
            # approve_task_action() call that read the old state just before this cancellation
            # would otherwise find a stale-but-still-present token.
            task.pending_tool_call = None
            task.user_approval_required = False
            task.updated_at = time.strftime("%H:%M:%S")
            cp_task_id, checkpoint, seq = self._snapshot_checkpoint_locked(task)

        state_machine.transition_to(DoomState.CANCELLING, f"Cancelling task: {reason}", task_id=task_id)
        self._broadcast_task_state("TASK_CANCELLING", reason=reason)
        self._write_checkpoint(cp_task_id, checkpoint, seq)
        state_machine.transition_to(DoomState.CANCELLED, f"Task cancelled: {reason}", task_id=task_id)
        self._broadcast_task_state("TASK_CANCELLED", reason=reason)

        if self._active_task and self._active_task.task_id == task_id:
            self._active_task = None
            state_machine.transition_to(DoomState.IDLE, "Standing by, Boss.")

        return task

    def resume_task(self, task_id: str) -> Optional[Task]:
        """Resumes a paused/failed task from checkpoint."""
        with self._approval_lock:
            # Find task in history
            target_task = None
            for t in self._task_history:
                if t.task_id == task_id:
                    target_task = t
                    break

            if not target_task:
                # Try loading from checkpoint file
                target_task = self._load_checkpoint(task_id)
                if not target_task:
                    return None

            # Restore as active task
            self._active_task = target_task

            if target_task.status == TaskStatus.WAITING_FOR_APPROVAL:
                # V14.x: a repeated/raced resume call on a task that is ALREADY waiting for
                # approval must never regenerate the pending approval -- _new_pending_approval()
                # mints a brand-new token every time, which would silently invalidate whatever
                # the owner is in the middle of approving with the OLD token. No-op: hand back
                # the task completely unchanged; no new checkpoint/broadcast, since nothing moved.
                return target_task

            self._active_task.status = TaskStatus.RUNNING
            self._active_task.resume_available = False
            self._active_task.updated_at = time.strftime("%H:%M:%S")

            # Find first incomplete step
            next_step = None
            for s in self._active_task.steps:
                if s.status in (StepStatus.PENDING, StepStatus.RUNNING, StepStatus.BLOCKED):
                    next_step = s
                    break

            needs_approval = False
            if next_step and next_step.tool_name:
                # V3.3 Security: Check if next action requires approval before resuming
                from tools.base import RiskLevel
                from core.tool_registry import tool_registry
                tool_obj = tool_registry.get_tool(next_step.tool_name)
                if tool_obj and tool_obj.get_effective_risk() in (RiskLevel.HIGH, RiskLevel.CRITICAL):
                    needs_approval = True
                    next_step.status = StepStatus.BLOCKED
                    self._active_task.status = TaskStatus.WAITING_FOR_APPROVAL
                    self._active_task.user_approval_required = True
                    # V14.4 (D4): a resumed approval is a real approval: token, requester binding, timestamp.
                    self._active_task.pending_tool_call, _op_token = self._new_pending_approval(
                        next_step.tool_name, next_step.tool_args or {})

            if not needs_approval and next_step:
                next_step.status = StepStatus.RUNNING
                next_step.started_at = time.strftime("%H:%M:%S")
                self._active_task.current_step = next_step.description

            cp_task_id, checkpoint, seq = self._snapshot_checkpoint_locked(self._active_task)

        # -- outside the lock: I/O, broadcasting, state_machine mirror. Same branches, same
        # messages/kwargs, same relative ordering as before this change -- only the in-memory
        # decision above is now atomic. --
        if needs_approval:
            state_machine.transition_to(
                DoomState.WAITING_FOR_APPROVAL,
                f"Resumed: Authorization required for {next_step.tool_name}",
                task_id=task_id
            )
            self._write_checkpoint(cp_task_id, checkpoint, seq)
            self._broadcast_task_state("TASK_RESUMED_APPROVAL_REQUIRED", tool_name=next_step.tool_name)
            return self._active_task

        if next_step:
            state_machine.transition_to(DoomState.EXECUTING, f"Resumed: {next_step.description}", task_id=task_id)
        else:
            state_machine.transition_to(DoomState.VERIFYING, "Resumed: verifying results", task_id=task_id)

        self._write_checkpoint(cp_task_id, checkpoint, seq)
        self._broadcast_task_state("TASK_RESUMED", resumed_from_step=next_step.description if next_step else "verification")
        return self._active_task

    def _update_progress(self) -> None:
        if not self._active_task or not self._active_task.steps:
            return
        total = len(self._active_task.steps)
        completed = sum(1 for s in self._active_task.steps if s.status in (StepStatus.SUCCEEDED, StepStatus.SKIPPED))
        self._active_task.progress = int((completed / total) * 100) if total > 0 else 0

    def _next_checkpoint_seq(self) -> int:
        """A strictly increasing number per checkpoint attempt, engine-wide (not per-task --
        a single monotonic source trivially totally-orders every checkpoint attempt across every
        task, and there is only ever one active task at a time in this engine anyway)."""
        with self._checkpoint_seq_lock:
            self._checkpoint_seq_counter += 1
            return self._checkpoint_seq_counter

    def _write_checkpoint(self, task_id: str, checkpoint: Dict[str, Any], seq: int) -> None:
        """The ONLY place that performs checkpoint I/O. Serializes writes for correctness, not
        merely mutual exclusion: a write whose seq is lower than the highest seq already accepted
        for this task_id is a stale snapshot that lost the race to reach this lock -- even though
        its underlying mutation may have happened earlier in wall-clock time, a HIGHER-seq write
        already recorded itself first, so this one is skipped rather than overwriting newer data
        with older. Never holds _approval_lock."""
        with self._checkpoint_write_lock:
            if seq < self._checkpoint_latest_seq.get(task_id, -1):
                return
            self._checkpoint_latest_seq[task_id] = seq
            try:
                if postgres_manager.is_connected():
                    postgres_manager.save_checkpoint(checkpoint)
            except Exception as e:
                print(f"[TASK ENGINE] PostgreSQL checkpoint save failed: {e}")
            try:
                checkpoint_file = os.path.join(self._checkpoint_dir, f"{task_id}.json")
                with open(checkpoint_file, "w", encoding="utf-8") as f:
                    json.dump(checkpoint, f, indent=2, default=str)
            except Exception as e:
                print(f"[TASK ENGINE] Local checkpoint save failed: {e}")

    def _snapshot_checkpoint_locked(self, task: Task) -> Tuple[str, Dict[str, Any], int]:
        """Must be called while still holding _approval_lock, immediately after a transition
        finalizes. Captures the checkpoint snapshot AND its ordering sequence number atomically
        with the mutation itself -- the snapshot can never be half-applied by a concurrent
        mutation on another thread, and the seq correctly reflects true mutation order even
        though the actual write (real I/O) happens later, outside the lock."""
        seq = self._next_checkpoint_seq()
        checkpoint = task.to_checkpoint()
        task.checkpoint = checkpoint
        return task.task_id, checkpoint, seq

    def _save_checkpoint(self, task: Optional[Task] = None) -> None:
        """Persists a checkpoint for the GIVEN task -- never implicitly self._active_task, which
        create_task() can reassign to a brand-new Task object on another thread between a
        transition finishing and this being called; checkpointing self._active_task unconditionally
        would then silently persist the WRONG task. Legacy (pre-V14.x, non-approval-lock) call
        sites pass no argument and keep their existing self._active_task-at-call-time behavior,
        unchanged -- they have no lock-release gap before this call, so there is nothing to
        re-target for them."""
        target = task if task is not None else self._active_task
        if not target:
            return
        seq = self._next_checkpoint_seq()
        checkpoint = target.to_checkpoint()
        target.checkpoint = checkpoint
        self._write_checkpoint(target.task_id, checkpoint, seq)

    def _load_checkpoint(self, task_id: str) -> Optional[Task]:
        """Loads task from checkpoint file."""
        checkpoint_file = os.path.join(self._checkpoint_dir, f"{task_id}.json")
        if not os.path.exists(checkpoint_file):
            return None
        
        try:
            with open(checkpoint_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            
            # Reconstruct Task from checkpoint
            task = Task(
                task_id=data["task_id"],
                goal=data["goal"],
                task_type=data["task_type"],
                status=TaskStatus(data["status"]),
                current_step=data["current_step"],
                steps=[],
                tools_used=[],
                models_used=data.get("models_used", []),
                created_at=data["created_at"],
                updated_at=data.get("updated_at", time.strftime("%H:%M:%S")),
                start_time=time.time(),  # Approximate
                termination_reason=data.get("termination_reason"),
                final_response_status=FinalResponseStatus(data.get("final_response_status", "success")),
                resume_available=data.get("resume_available", True),
            )
            
            # Restore steps with enum conversion
            def _restore_steps(step_list):
                for step_data in step_list:
                    # Convert string status to enum
                    if "status" in step_data and isinstance(step_data["status"], str):
                        step_data["status"] = StepStatus(step_data["status"])
                    if "verification_status" in step_data and isinstance(step_data["verification_status"], str):
                        step_data["verification_status"] = VerificationStatus(step_data["verification_status"])
                    step = TaskStep(**step_data)
                    task.steps.append(step)
            
            _restore_steps(data.get("completed_steps", []))
            _restore_steps(data.get("remaining_steps", []))
            _restore_steps(data.get("failed_steps", []))
            _restore_steps(data.get("blocked_steps", []))
            
            # Sort by index
            task.steps.sort(key=lambda s: s.index)
            return task
        except Exception as e:
            print(f"[TASK ENGINE] Checkpoint load failed: {e}")
            return Task(
                task_id=task_id,
                goal="Unknown (Corrupted Checkpoint)",
                status=TaskStatus.RECOVERY_REQUIRED,
                final_response_status=FinalResponseStatus.RECOVERY_REQUIRED,
                error=f"Corrupted checkpoint: {e}",
                resume_available=False
            )

    def get_task_by_id(self, task_id: str) -> Optional[Task]:
        """Retrieves a task from history by ID."""
        for t in self._task_history:
            if t.task_id == task_id:
                return t
        # Try loading from checkpoint
        return self._load_checkpoint(task_id)

    def get_active_task_dict(self) -> Optional[Dict[str, Any]]:
        return self._active_task.to_dict() if self._active_task else None

    def get_resumable_tasks(self) -> List[Dict[str, Any]]:
        """Returns list of tasks that can be resumed (status in PAUSED, FAILED, PARTIAL_SUCCESS or resume_available=True)."""
        resumable = []
        seen_ids = set()
        
        # Check active task if paused/failed
        if self._active_task and self._active_task.resume_available and self._active_task.status in (TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.PARTIAL_SUCCESS):
            resumable.append(self._active_task.to_dict())
            seen_ids.add(self._active_task.task_id)
            
        # Check history
        for t in self._task_history:
            if t.task_id not in seen_ids and t.resume_available and t.status in (TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.PARTIAL_SUCCESS):
                resumable.append(t.to_dict())
                seen_ids.add(t.task_id)
                
        # Check local checkpoints
        try:
            if os.path.exists(self._checkpoint_dir):
                for f in os.listdir(self._checkpoint_dir):
                    if f.endswith(".json"):
                        tid = f[:-5]
                        if tid not in seen_ids:
                            loaded = self._load_checkpoint(tid)
                            if loaded and loaded.resume_available and loaded.status in (TaskStatus.PAUSED, TaskStatus.FAILED, TaskStatus.PARTIAL_SUCCESS):
                                resumable.append(loaded.to_dict())
                                seen_ids.add(tid)
        except Exception:
            pass
            
        return resumable

    def get_history_dicts(self, limit: int = 15) -> List[Dict[str, Any]]:
        return [t.to_dict() for t in self._task_history[:limit]]


# Global Task Engine instance
task_engine = TaskEngine()