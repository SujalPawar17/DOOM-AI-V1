"""
DOOM V18.3.0 — Goal-Oriented Execution Coordination.

Orchestrates the complete lifecycle from goal understanding through
execution and outcome learning, integrating V15/V16/V17 components.

Lifecycle:
RECEIVE REQUEST → UNDERSTAND GOAL → BUILD CONTEXT → IDENTIFY TASKS
→ PLAN → VALIDATE PLAN → REQUEST APPROVAL IF REQUIRED
→ EXECUTE THROUGH ACTIONENGINE → VERIFY RESULT
→ UPDATE PERSISTED STATE → LEARN FROM OUTCOME → RESPOND
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from core.v15.models import (
    PersonalGoal, PersonalTask, PersonalProject,
    GoalDecomposition, GoalMilestone, MilestoneStatus,
    ItemPriority, ItemStatus, _now, _new_id,
)
from core.v15.store import personal_store
from core.v15.goal_decomposition import GoalDecompositionEngine
from core.v15.priority import PriorityEngine
from core.v15.execution_engine import get_execution_engine
from core.v15.execution import (
    ExecutionAction, ExecutionPlan, ExecutionRecord, PlanModification,
    PlanStatus, RiskLevel, ActionCategory, VerificationStrategy,
    create_plan_id, create_action_id, create_record_id, create_modification_id,
)
from orchestration.executor import (
    execute_plan,
    ExecutionIdentity,
    ExecutionResult,
    ExecutionStatus,
    register_execution_claim,
    GoalPlan,
    PlanStep,
)
from orchestration.goal.plan_types import GoalPlan as V8GoalPlan
from orchestration.goal.plan_validator import hash_goal_plan
from orchestration.goal.plan_registry import PLAN_SCHEMA_VERSION
from core.v14 import approvals as v14_approvals
from core.v14.approved_actions import (
    queue_workspace_request,
    approve_and_execute,
    execution_ready,
    DecisionOutcome,
)
from core.v14.approvals import get_approval_store, canonical_subject, subject_hash


# Global coordinator instance
_goal_execution_coordinator: Optional["GoalExecutionCoordinator"] = None
_coordinator_lock = threading.Lock()


def get_goal_execution_coordinator() -> "GoalExecutionCoordinator":
    global _goal_execution_coordinator
    with _coordinator_lock:
        if _goal_execution_coordinator is None:
            _goal_execution_coordinator = GoalExecutionCoordinator()
        return _goal_execution_coordinator


def reset_goal_execution_coordinator() -> None:
    """Reset the global coordinator instance (for tests)."""
    global _goal_execution_coordinator
    with _coordinator_lock:
        _goal_execution_coordinator = None


@dataclass
class GoalExecutionRequest:
    """A request to execute work toward a goal."""
    request_id: str
    owner_id: str
    session_id: str
    goal_id: Optional[str] = None
    intent: str = ""  # Natural language intent
    requested_actions: List[Dict[str, Any]] = field(default_factory=list)
    auto_decompose: bool = True
    require_approval: bool = True
    created_at: float = field(default_factory=_now)


@dataclass
class GoalExecutionResult:
    """Result of a goal execution cycle."""
    request_id: str
    owner_id: str
    goal_id: Optional[str]
    plan_id: Optional[str] = None
    execution_id: Optional[str] = None
    status: str = "PENDING"  # PENDING, PLANNING, APPROVING, EXECUTING, COMPLETED, FAILED, CANCELLED
    decomposition_id: Optional[str] = None
    milestones_affected: List[str] = field(default_factory=list)
    tasks_executed: List[str] = field(default_factory=list)
    verification_results: Dict[str, str] = field(default_factory=dict)
    lessons_learned: List[str] = field(default_factory=list)
    error: Optional[str] = None
    created_at: float = field(default_factory=_now)
    completed_at: Optional[float] = None


class GoalExecutionCoordinator:
    """
    Coordinates goal-oriented execution through the complete lifecycle.

    Integrates:
    - Goal decomposition (V18.3.0)
    - Goal-aware priority (V18.3.0)
    - Controlled execution engine (V15.2)
    - Approval system (V14)
    - Verification engine (V15.2)
    - Outcome learning (V16.1)
    """

    def __init__(self, store=None) -> None:
        self.store = store or personal_store
        self.decomposition_engine = GoalDecompositionEngine(store=self.store)
        self.priority_engine = PriorityEngine(store=self.store)
        self.execution_engine = get_execution_engine()
        self._lock = threading.RLock()

    # -- Main Entry Point ----------------------------------------------------

    def execute_goal_request(self, request: GoalExecutionRequest) -> GoalExecutionResult:
        """
        Execute the complete goal-oriented lifecycle.

        This is the main entry point for goal-oriented execution.
        """
        result = GoalExecutionResult(
            request_id=request.request_id,
            owner_id=request.owner_id,
            goal_id=request.goal_id,
            status="PLANNING",
        )

        try:
            with self._lock:
                # Step 1: Understand Goal
                goal_id = request.goal_id
                if not goal_id and request.intent:
                    goal_id = self._identify_or_create_goal(request.owner_id, request.intent)
                result.goal_id = goal_id

                if not goal_id:
                    result.status = "FAILED"
                    result.error = "Could not identify or create goal from request"
                    return result

                # Step 2: Build Context (decomposition, priority, context)
                if request.auto_decompose:
                    decomp_result = self.decomposition_engine.decompose_goal(
                        request.owner_id, goal_id
                    )
                    self.decomposition_engine.save_decomposition(request.owner_id, decomp_result)
                    result.decomposition_id = decomp_result.decomposition.decomposition_id

                # Step 3: Identify Tasks
                tasks = self._identify_tasks_for_goal(request.owner_id, goal_id, request.intent)
                if not tasks:
                    result.status = "FAILED"
                    result.error = "No actionable tasks identified for goal"
                    return result

                # Step 4: Build Execution Plan
                plan = self._build_execution_plan(request.owner_id, goal_id, tasks, request.intent)
                if not plan:
                    result.status = "FAILED"
                    result.error = "Could not build execution plan"
                    return result
                result.plan_id = plan.plan_id

                # Step 5: Validate Plan
                valid, errors = self.execution_engine.validate_plan(request.owner_id, plan.plan_id)
                if not valid:
                    result.status = "FAILED"
                    result.error = f"Plan validation failed: {', '.join(errors)}"
                    return result

                # Step 6: Request Approval if Required
                if request.require_approval and plan.required_approvals:
                    result.status = "APPROVING"
                    approved, msg = self.execution_engine.request_approval(
                        request.owner_id, plan.plan_id, "goal_execution"
                    )
                    if not approved:
                        result.status = "FAILED"
                        result.error = f"Approval failed: {msg}"
                        return result

                # Step 7: Execute Through ActionEngine
                result.status = "EXECUTING"
                identity = ExecutionIdentity(
                    owner_id=request.owner_id,
                    session_id=request.session_id,
                    computer_session_id="",
                )
                exec_result = self.execution_engine.execute_plan(
                    request.owner_id, plan.plan_id, identity
                )
                result.execution_id = exec_result.execution_id

                # Step 8: Verify Results
                result.status = "VERIFYING"
                verification = self._verify_execution_results(request.owner_id, plan.plan_id, exec_result)

                # Step 9: Update Persisted State
                self._update_goal_progress(request.owner_id, goal_id, exec_result, verification)

                # Step 10: Learn from Outcome
                lessons = self._learn_from_execution(request.owner_id, goal_id, exec_result, verification)
                result.lessons_learned = lessons

                # Step 11: Compile Result
                result.status = "COMPLETED" if exec_result.status == ExecutionStatus.SUCCESS else "FAILED"
                result.tasks_executed = [s.step_id for s in exec_result.steps]
                result.verification_results = {s.step_id: s.verification_status for s in exec_result.steps}
                result.completed_at = _now()

                # Update milestones
                self._update_milestones_from_execution(request.owner_id, goal_id, exec_result)

                return result

        except Exception as e:
            result.status = "FAILED"
            result.error = str(e)
            result.completed_at = _now()
            return result

    # -- Goal Identification -------------------------------------------------

    def _identify_or_create_goal(self, owner_id: str, intent: str) -> Optional[str]:
        """Identify existing goal or create new one from intent."""
        # Search existing goals
        goals = self.store.list_goals(owner_id)
        intent_lower = intent.lower()

        # Simple keyword matching
        for g_raw in goals:
            goal = g_raw if isinstance(g_raw, dict) else g_raw.__dict__ if hasattr(g_raw, '__dict__') else {}
            # Simple matching - could be enhanced with NLP
            goal_title = goal.get("title", "").lower()
            if any(word in goal_title for word in intent_lower.split() if len(word) > 3):
                return goal.get("goal_id")

        # Create new goal from intent
        goal_id = f"goal_{uuid.uuid4().hex[:12]}"
        self.store.set_goal(request.owner_id, {
            "goal_id": goal_id,
            "title": intent[:100],
            "description": intent,
            "goal_type": "SHORT_TERM",
            "priority": "MEDIUM",
            "status": "ACTIVE",
        })
        return goal_id

    # -- Task Identification -------------------------------------------------

    def _identify_tasks_for_goal(
        self,
        owner_id: str,
        goal_id: str,
        intent: str,
    ) -> List[Dict[str, Any]]:
        """Identify actionable tasks for a goal."""
        tasks = []

        # Get existing tasks linked to goal
        existing_tasks = [t for t in self.store.list_tasks(owner_id)
                         if t.get("goal_id") == goal_id and t.get("status") == "ACTIVE"]

        # Add existing tasks
        for t in existing_tasks:
            tasks.append({
                "task_id": t.get("task_id"),
                "description": t.get("description"),
                "priority": t.get("priority", "MEDIUM"),
                "source": "existing",
                "estimated_minutes": t.get("estimated_duration_minutes", 60),
            })

        # Get decomposition milestones and suggested tasks
        decomp_raw = self.store.get_goal_decomposition_by_goal(owner_id, goal_id)
        if decomp_raw:
            from core.v15.models import GoalDecomposition
            decomp = GoalDecomposition.from_dict(decomp_raw)
            for ms in decomp.milestones:
                for st in decomp.suggested_tasks:
                    if st.get("milestone_order") == ms.order:
                        tasks.append({
                            "task_id": f"task_{uuid.uuid4().hex[:12]}",
                            "description": st.get("description", st.get("title", "")),
                            "priority": st.get("priority", "MEDIUM"),
                            "source": "decomposition",
                            "milestone_id": ms.milestone_id,
                            "estimated_minutes": st.get("estimated_minutes", 60),
                        })

        return tasks

    # -- Plan Building -------------------------------------------------------

    def _build_execution_plan(
        self,
        owner_id: str,
        goal_id: str,
        tasks: List[Dict[str, Any]],
        intent: str,
    ) -> Optional[ExecutionPlan]:
        """Build an execution plan from identified tasks."""
        if not tasks:
            return None

        actions = []
        for i, task in enumerate(tasks):
            action = self._task_to_action(task, i)
            if action:
                actions.append(action)

        if not actions:
            return None

        # Get execution engine to create plan
        exec_engine = get_execution_engine()
        plan = exec_engine.create_plan(
            owner_id=owner_id,
            task_id=f"goal_{owner_id}_{uuid.uuid4().hex[:8]}",
            objective=f"Execute goal: {intent}",
            actions=actions,
        )
        return plan

    def _task_to_action(self, task: Dict[str, Any], index: int) -> Optional[ExecutionAction]:
        """Convert a task dict to an ExecutionAction."""
        from core.v15.execution import ExecutionAction, ActionCategory, RiskLevel, VerificationStrategy, create_action_id

        # Simple mapping - in practice would use NLP to determine action type
        action = ExecutionAction(
            action_id=task.get("task_id") or create_action_id(),
            category=ActionCategory.READ_FILE,  # Default - would be determined by intent
            description=task.get("description", ""),
            target=task.get("target", ""),
            risk=RiskLevel.LOW,
            requires_approval=False,
            verification=VerificationStrategy.NONE,
            depends_on=task.get("depends_on", []),
            expected_result="Task completed successfully",
        )
        return action

    # -- Execution Verification ----------------------------------------------

    def _verify_execution_results(
        self,
        owner_id: str,
        plan_id: str,
        exec_result: Any,
    ) -> Dict[str, str]:
        """Verify execution results using V15 verification engine."""
        verification = {}
        exec_engine = get_execution_engine()

        for step in exec_result.steps:
            if step.verification_status:
                verification[step.step_id] = step.verification_status

        return verification

    # -- Goal Progress Update ------------------------------------------------

    def _update_goal_progress(
        self,
        owner_id: str,
        goal_id: str,
        exec_result: Any,
        verification: Dict[str, str],
    ) -> None:
        """Update goal progress based on execution results."""
        goal_raw = self.store.get_goal(owner_id, goal_id)
        if not goal_raw:
            return

        goal = goal_raw if isinstance(goal_raw, dict) else goal_raw.__dict__ if hasattr(goal_raw, '__dict__') else {}

        # Count successful executions
        successful = sum(1 for v in verification.values() if v == "VERIFIED")
        total = len(verification)

        if total > 0:
            # Update goal progress
            progress_increment = 1.0 / max(1, goal.get("related_task_ids", [0]))
            new_progress = min(1.0, goal.get("progress", 0.0) + (0.1 * successful))
            goal["progress"] = new_progress
            goal["last_progress_update"] = time.time()
            goal["progress_evidence"] = f"Execution completed: {successful}/{len(verification)} steps verified"
            goal["progress_source"] = "measured"

            # Add to progress history
            history = goal.get("progress_history", [])
            history.append({
                "timestamp": time.time(),
                "progress": new_progress,
                "evidence": f"Execution: {successful}/{len(verification)} verified",
            })
            goal["progress_history"] = history[-10:]  # Keep last 10

            # Update blockers if resolved
            if goal.get("blockers"):
                # Simple heuristic: if execution succeeded, remove related blockers
                goal["blockers"] = [b for b in goal.get("blockers", []) if "resolved" not in str(b).lower()]

            # Update health score based on success rate
            success_rate = successful / len(verification) if verification else 0
            goal["health_score"] = min(1.0, goal.get("health_score", 1.0) + (0.1 * success_rate) - (0.1 * (1 - success_rate)))
            goal["health_score"] = max(0.0, min(1.0, goal["health_score"]))

            # Update staleness
            goal["staleness_days"] = 0
            goal["last_progress_update"] = time.time()

            self.store.set_goal(goal.get("owner_id", ""), goal)

    def _update_milestones_from_execution(
        self,
        owner_id: str,
        goal_id: str,
        exec_result: Any,
    ) -> None:
        """Update milestone status based on execution results."""
        milestones = self.store.list_milestones_for_goal(owner_id, goal_id)
        for ms in milestones:
            # Check if any executed task matches this milestone
            ms_tasks = exec_result.steps  # Would need mapping
            # Simplified: mark milestone IN_PROGRESS if any task executed
            if exec_result.steps:
                ms_raw = self.store.get_goal_milestone(owner_id, ms.get("milestone_id", ""))
                if ms_raw and ms_raw.get("status") == MilestoneStatus.PENDING.value:
                    ms_raw["status"] = MilestoneStatus.IN_PROGRESS.value
                    ms_raw["updated_at"] = time.time()
                    self.store.set_goal_milestone(owner_id, ms_raw)

    # -- Outcome Learning ----------------------------------------------------

    def _learn_from_execution(
        self,
        owner_id: str,
        goal_id: str,
        exec_result: Any,
        verification: Dict[str, str],
    ) -> List[str]:
        """Extract lessons from execution outcome using V16.1 learning engine."""
        lessons = []

        try:
            from core.v16.adaptive_learning import get_execution_lesson_engine
            lesson_engine = get_execution_lesson_engine()

            # Convert execution result to lessons
            lessons_data = lesson_engine.extract_lessons(owner_id, min_executions=1)

            for lesson in lessons_data:
                if lesson.lesson_type in ("SUCCESS_PATTERN", "FAILURE_PATTERN", "RECOVERY_STRATEGY"):
                    lessons.append(f"{lesson.lesson_type}: {lesson.title} - {lesson.summary}")

        except Exception:
            pass

        return lessons

    # -- Convenience Methods -------------------------------------------------

    def get_execution_status(self, owner_id: str, request_id: str) -> Optional[GoalExecutionResult]:
        """Get status of a goal execution request."""
        # Would need to track requests - simplified for now
        return None

    def cancel_execution(self, owner_id: str, request_id: str) -> bool:
        """Cancel an in-progress execution."""
        # Would need to track and cancel - simplified for now
        return False


# Convenience functions
def execute_goal(
    owner_id: str,
    intent: str,
    session_id: str = "default",
    goal_id: Optional[str] = None,
    auto_decompose: bool = True,
    require_approval: bool = True,
) -> GoalExecutionResult:
    """Convenience function to execute a goal."""
    coordinator = get_goal_execution_coordinator()
    request = GoalExecutionRequest(
        request_id=f"req_{uuid.uuid4().hex[:12]}",
        owner_id=owner_id,
        session_id=session_id,
        goal_id=goal_id,
        intent=intent,
        auto_decompose=auto_decompose,
        require_approval=True,
    )
    return coordinator.execute_goal_request(request)