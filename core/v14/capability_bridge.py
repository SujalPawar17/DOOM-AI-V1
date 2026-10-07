"""V14.7.3 capability bridge: the Cognitive OS must not answer by chat what the V8 core executes.

The V8-enabled core maps two natural-language intents onto real, low-risk capabilities:

    SYSTEM_STATUS -> system_read REPORT   (read-only telemetry)
    MEMORY_SAVE   -> memory_write SAVE    (the owner's explicit "remember that ..." request)

The V10 decision engine only plans multi-step goals, so in the Cognitive OS those two requests fell through to a
conversational answer: a made-up CPU figure, or "I'll remember that" without saving anything. This module reuses
the V8 classifier (process_goal) and planner (plan_goal) unchanged and hands the resulting plan to the normal V11
pipeline (Cost Guard -> executor -> verification -> experience). It adds no capability the V8 core does not already
have and bridges nothing else: any other intent, any plan with more than one step, any approval-requiring or
non-LOW plan, and any capability outside the allowlist yields None (the request stays conversational).
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from orchestration.goal.types import IntentClass

# V8 intent -> the only capability ids a bridged plan may contain.
BRIDGED_INTENTS: Dict[IntentClass, frozenset] = {
    IntentClass.SYSTEM_STATUS: frozenset({"system_read"}),
    IntentClass.MEMORY_SAVE: frozenset({"memory_write"}),
}
MAX_REQUEST_CHARS = 2048


def v8_capability_plan(text: Any, owner_id: str, session_id: str = "") -> Optional[Any]:
    """A V8 plan for a bridged intent, or None. Never executes, authorizes or writes anything."""
    if type(text) is not str or not text.strip() or type(owner_id) is not str or not owner_id:
        return None
    try:
        from orchestration.goal.kernel import process_goal
        from orchestration.goal.planner import plan_goal
        from orchestration.goal.planner_errors import PlannerStatus
        classified = process_goal(text[:MAX_REQUEST_CHARS], context={
            "owner_id": owner_id, "session_id": session_id or "", "computer_session_id": ""})
        goal = classified.goal
        if goal is None:
            return None
        allowed = BRIDGED_INTENTS.get(goal.normalized_intent)
        if allowed is None:
            return None
        proposal = plan_goal(goal, None)
        plan = proposal.plan
        if plan is None or proposal.status is not PlannerStatus.SUCCESS:
            return None
        if plan.owner_id != owner_id or plan.plan_risk != "LOW" or plan.approval_required:
            return None
        if len(plan.steps) != 1 or {s.capability_id for s in plan.steps} - allowed:
            return None
        if any(s.risk != "LOW" or s.approval_required for s in plan.steps):
            return None
        return plan
    except Exception:
        return None


def bridged_planning_result(text: Any, owner_id: str, session_id: str = "") -> Optional[Any]:
    """The V10.5 PlanningResult carrying the bridged plan, or None."""
    plan = v8_capability_plan(text, owner_id, session_id)
    if plan is None:
        return None
    from core.v10.planning_integration import PlanningResult
    return PlanningResult(planning_required=True, planning_successful=True, plan=plan, plan_id=plan.plan_id,
                          provenance={"source": "v14_capability_bridge",
                                      "intent": str(plan.steps[0].capability_id)})
