"""
DOOM V15.0/15.1/15.2 — Personal Intelligence Core: conversation integration.

Integrates Personal Intelligence into the existing conversation architecture
without creating a competing orchestrator.

Hooks into core/v14/request_triage.py by adding deterministic triage kinds
for personal-intelligence questions, answered before any model is consulted.
Falls back to the local Ollama model for synthesis when no deterministic
pattern matches.

Preserves:
- V8 fallback (submit_user_input -> _v8_process)
- V14 Cognitive OS supervision gate (DOOM_COGNITIVE_OS=1)
- Fast path for simple deterministic requests
- Owner-scoped security (every call takes owner_id)
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Dict, List, Optional

from core.v14.request_triage import Triage, TriageKind, ConversationReply
from core.v15.daily_planning import DailyPlanner
from core.v15.deadline import DeadlineEngine
from core.v15.goal_progress import GoalProgressEngine
from core.v15.intelligence import PersonalIntelligenceEngine
from core.v15.store import personal_store
from core.v15.weekly_review import WeeklyReviewEngine
from core.v15.execution_engine import get_execution_engine
from core.v15.proactive import get_proactive_engine


# Global engine instances
_pi_engine = PersonalIntelligenceEngine(store=personal_store)
_daily_planner = DailyPlanner(store=personal_store)
_deadline_engine = DeadlineEngine(store=personal_store)
_goal_engine = GoalProgressEngine(store=personal_store)
_weekly_engine = WeeklyReviewEngine(store=personal_store)
_proactive_engine = get_proactive_engine()


def _get_proactive_engine():
    """Get the current proactive engine instance (respects resets)."""
    return get_proactive_engine()


def _get_execution_engine():
    """Get the current execution engine instance (respects resets)."""
    return get_execution_engine()


def personal_intelligence_triage(owner_id: str, question: str) -> Optional[Triage]:
    """
    Determine if a question is a personal-intelligence or planning query
    and answer it.

    Returns a Triage if the question matches a PI/planning pattern, None
    otherwise. The caller (request_triage) should invoke this before the
    model path.
    """
    q = question.strip()
    q_lower = q.lower()

    pi_triggers = (
        # V15.0 context questions
        "what should i focus on",
        "focus on today",
        "current priorities",
        "what are my priorities",
        "which projects are active",
        "active projects",
        "current projects",
        "what commitments",
        "recent commitments",
        "deadlines are approaching",
        "upcoming deadlines",
        "approaching deadlines",
        "what is blocking",
        "blocking my",
        "blocked",
        "what did we decide",
        "decision about",
        "recent decisions",
        "summary of my work",
        "summarize my work",
        "overview of my work",
        "what am i working on",
        "current work",
        "what should i do next",
        "next action",
        "priorities",
        # V15.1 planning questions
        "plan my day",
        "plan today",
        "daily plan",
        "plan my next",
        "next two hours",
        "next four hours",
        "next eight hours",
        "what should i do today",
        "what is overdue",
        "overdue",
        "what is my highest priority",
        "highest priority",
        "top priority",
        "plan my week",
        "weekly review",
        "week review",
        "review my week",
        "which goal needs attention",
        "goal needs attention",
        "what can i postpone",
        "postpone",
        "why is this task important",
        "what changed since",
        "last review",
        # V15.2 execution questions
        "execute plan",
        "run plan",
        "proceed with plan",
        "approve plan",
        "reject plan",
        "create plan",
        "make plan",
        "show plan",
        "what is the plan",
        "verify execution",
        "check execution",
        "execution status",
        "run the plan",
        "start execution",
        "cancel plan",
        "modify plan",
        "change plan",
        "update plan",
        # V15.3 proactive intelligence questions
        "anything important",
        "important items",
        "proactive insights",
        "my insights",
        "dismiss this",
        "acknowledge this",
        "resolve this",
        "daily briefing",
        "weekly briefing",
        "good morning",
        "why is this urgent",
        "why urgent",
        "what needs attention",
        "what should i know",
        # V18.3.0 goal-oriented questions
        "what are my goals",
        "list my goals",
        "show my goals",
        "my goals",
        "goal progress",
        "progress on",
        "how is my goal",
        "goal status",
        "decompose goal",
        "break down goal",
        "break down my goal",
        "goal milestones",
        "milestones for",
        "milestones of",
        "goal deadlines",
        "deadlines for goal",
        "what next",
        "what should i do next",
        "next action",
        "next step",
        "goal blockers",
        "what is blocking",
        "blocked goals",
        "update milestone",
        "mark milestone",
        "complete milestone",
        "goal outcome",
        "goal outcome status",
        "outcome for goal",
        "verify goal",
        "verify goal completion",
        "complete goal",
        "goal insights",
        "outcome insights",
        "decomposition status",
        "which goals decomposed",
    )

    if not any(t in q_lower for t in pi_triggers):
        return None

    # V15.1: planning-specific handlers (deterministic, no model)
    if any(t in q_lower for t in ("plan my day", "plan today", "daily plan")):
        return _handle_daily_plan(owner_id, q)
    if any(t in q_lower for t in ("plan my next", "next two hours", "next four hours", "next eight hours")):
        return _handle_next_hours(owner_id, q)
    if any(t in q_lower for t in ("what is overdue", "overdue", "deadlines are approaching", "upcoming deadlines", "approaching deadlines")):
        return _handle_deadlines(owner_id, q)
    if any(t in q_lower for t in ("which goal needs attention", "goal needs attention")):
        return _handle_goal_attention(owner_id, q)
    if any(t in q_lower for t in ("plan my week", "weekly review", "week review", "review my week")):
        return _handle_weekly_review(owner_id, q)
    if any(t in q_lower for t in ("what can i postpone", "postpone")):
        return _handle_postpone(owner_id, q)
    if any(t in q_lower for t in ("why is this task important",)):
        return _handle_task_importance(owner_id, q)
    if any(t in q_lower for t in ("what changed since", "last review")):
        return _handle_changes(owner_id, q)

    # V15.2: execution-specific handlers (deterministic, no model)
    if any(t in q_lower for t in ("execute plan", "run plan", "proceed with plan", "run the plan", "start execution")):
        return _handle_execute_plan(owner_id, q)
    if any(t in q_lower for t in ("approve plan",)):
        return _handle_approve_plan(owner_id, q)
    if any(t in q_lower for t in ("reject plan",)):
        return _handle_reject_plan(owner_id, q)
    if any(t in q_lower for t in ("create plan", "make plan", "build plan")):
        return _handle_create_plan(owner_id, q)
    if any(t in q_lower for t in ("show plan", "what is the plan", "view plan")):
        return _handle_show_plan(owner_id, q)
    if any(t in q_lower for t in ("verify execution", "check execution", "execution status")):
        return _handle_verify_execution(owner_id, q)
    if any(t in q_lower for t in ("cancel plan", "stop plan")):
        return _handle_cancel_plan(owner_id, q)
    if any(t in q_lower for t in ("modify plan", "change plan", "update plan")):
        return _handle_modify_plan(owner_id, q)

    # V15.3: proactive intelligence handlers (deterministic, no model)
    if any(t in q_lower for t in ("anything important", "important items", "what needs attention", "what should i know")):
        return _handle_proactive_insights(owner_id, q)
    if any(t in q_lower for t in ("proactive insights", "my insights")):
        return _handle_proactive_insights(owner_id, q)
    if any(t in q_lower for t in ("dismiss this",)):
        return _handle_dismiss_insight(owner_id, q)
    if any(t in q_lower for t in ("acknowledge this",)):
        return _handle_acknowledge_insight(owner_id, q)
    if any(t in q_lower for t in ("resolve this",)):
        return _handle_resolve_insight(owner_id, q)
    if any(t in q_lower for t in ("daily briefing",)):
        return _handle_daily_briefing(owner_id, q)
    if any(t in q_lower for t in ("weekly briefing",)):
        return _handle_weekly_briefing(owner_id, q)
    if any(t in q_lower for t in ("good morning",)):
        return _handle_good_morning(owner_id, q)
    if any(t in q_lower for t in ("why is this urgent", "why urgent")):
        return _handle_why_urgent(owner_id, q)

    # V18.3.0: goal-oriented handlers
    if any(t in q_lower for t in ("what are my goals", "list my goals", "show my goals", "my goals")):
        return _handle_goal_list(owner_id, q)
    if any(t in q_lower for t in ("goal progress", "progress on", "how is my goal", "goal status")):
        return _handle_goal_progress(owner_id, q)
    if any(t in q_lower for t in ("decompose goal", "break down goal", "break down my goal")):
        return _handle_goal_decompose(owner_id, q)
    if any(t in q_lower for t in ("goal milestones", "milestones for", "milestones of")):
        return _handle_goal_milestones(owner_id, q)
    if any(t in q_lower for t in ("goal deadlines", "deadlines for goal")):
        return _handle_goal_deadlines(owner_id, q)
    if any(t in q_lower for t in ("what next", "what should i do next", "next action", "next step")):
        return _handle_what_next(owner_id, q)
    if any(t in q_lower for t in ("goal blockers", "what is blocking", "blocked goals")):
        return _handle_goal_blockers(owner_id, q)
    if any(t in q_lower for t in ("update milestone", "mark milestone", "complete milestone")):
        return _handle_goal_milestone_update(owner_id, q)
    if any(t in q_lower for t in ("goal outcome", "goal outcome status", "outcome for goal")):
        return _handle_goal_outcome(owner_id, q)
    if any(t in q_lower for t in ("verify goal", "verify goal completion", "complete goal")):
        return _handle_goal_verification(owner_id, q)
    if any(t in q_lower for t in ("goal insights", "outcome insights")):
        return _handle_goal_insights(owner_id, q)
    if any(t in q_lower for t in ("decomposition status", "which goals decomposed")):
        return _handle_goal_decompose_status(owner_id, q)

    # V15.0: general context answer via engine
    result = _pi_engine.answer(owner_id, question)

    return Triage(
        kind=TriageKind.CONVERSATION,
        text=result["answer"],
        diagnostic="v15_personal_intelligence",
        speak=True,
        response_status="SUCCESS",
    )


# ── V15.1 deterministic handlers ─────────────────────────────────────────

def _handle_daily_plan(owner_id: str, question: str) -> Triage:
    plan = _daily_planner.plan_day(owner_id)
    parts: List[str] = []
    parts.append(f"Daily plan for {plan.plan_date} ({plan.working_hours} hours):")
    if plan.planned_tasks:
        parts.append("Scheduled:")
        for t in plan.planned_tasks:
            start_h = t.scheduled_start_minutes // 60 if t.scheduled_start_minutes is not None else 0
            start_m = t.scheduled_start_minutes % 60 if t.scheduled_start_minutes is not None else 0
            end_h = t.scheduled_end_minutes // 60 if t.scheduled_end_minutes is not None else 0
            end_m = t.scheduled_end_minutes % 60 if t.scheduled_end_minutes is not None else 0
            parts.append(
                f"  • {t.title} — {t.estimated_minutes} min, "
                f"{start_h:02d}:{start_m:02d}–{end_h:02d}:{end_m:02d} "
                f"({t.priority})"
            )
    if plan.unallocated_tasks:
        parts.append("Not scheduled today:")
        for t in plan.unallocated_tasks[:5]:
            parts.append(f"  • {t['title']} — {t['reason']}")
    if plan.deadlines_today:
        parts.append("Due today: " + ", ".join(d["title"] for d in plan.deadlines_today))
    if plan.blockers:
        parts.append("Blocked: " + ", ".join(b["title"] for b in plan.blockers))
    parts.extend(plan.notes)
    parts.extend(plan.assumptions)
    return Triage(
        kind=TriageKind.CONVERSATION,
        text="\n".join(parts),
        diagnostic="v15_daily_plan",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_next_hours(owner_id: str, question: str) -> Triage:
    q_lower = question.lower()
    hours = 2
    if "four hours" in q_lower or "4 hours" in q_lower:
        hours = 4
    elif "eight hours" in q_lower or "8 hours" in q_lower:
        hours = 8
    plan = _daily_planner.plan_next_hours(owner_id, hours=hours)
    parts: List[str] = []
    parts.append(f"Next {hours} hour(s) plan for {plan.plan_date}:")
    if plan.planned_tasks:
        for t in plan.planned_tasks:
            start_h = t.scheduled_start_minutes // 60 if t.scheduled_start_minutes is not None else 0
            start_m = t.scheduled_start_minutes % 60 if t.scheduled_start_minutes is not None else 0
            end_h = t.scheduled_end_minutes // 60 if t.scheduled_end_minutes is not None else 0
            end_m = t.scheduled_end_minutes % 60 if t.scheduled_end_minutes is not None else 0
            parts.append(
                f"  • {t.title} — {t.estimated_minutes} min, "
                f"{start_h:02d}:{start_m:02d}–{end_h:02d}:{end_m:02d}"
            )
    if plan.unallocated_tasks:
        parts.append("Not scheduled (no time or blocked):")
        for t in plan.unallocated_tasks[:5]:
            parts.append(f"  • {t['title']} — {t['reason']}")
    parts.extend(plan.assumptions)
    return Triage(
        kind=TriageKind.CONVERSATION,
        text="\n".join(parts),
        diagnostic="v15_next_hours",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_deadlines(owner_id: str, question: str) -> Triage:
    text = _deadline_engine.summary_text(owner_id)
    return Triage(
        kind=TriageKind.CONVERSATION,
        text=text,
        diagnostic="v15_deadlines",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_goal_attention(owner_id: str, question: str) -> Triage:
    summary = _goal_engine.summary(owner_id)
    parts: List[str] = []
    parts.append(f"Goal attention ({summary['total_active_goals']} active goals):")
    if summary["goals"]:
        for g in summary["goals"][:7]:
            marker = " (on track)" if g["is_on_track"] else " (AT RISK)"
            parts.append(f"  • {g['title']} — {g['priority']} priority, "
                         f"{int(g['progress'] * 100)}%{marker}")
    else:
        parts.append("No active goals recorded.")
    if summary["blocked"] > 0:
        parts.append(f"{summary['blocked']} goal(s) have blocked tasks.")
    if summary["no_next_action"] > 0:
        parts.append(f"{summary['no_next_action']} goal(s) have no next action.")
    return Triage(
        kind=TriageKind.CONVERSATION,
        text="\n".join(parts),
        diagnostic="v15_goal_attention",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_weekly_review(owner_id: str, question: str) -> Triage:
    review = _weekly_engine.review_week(owner_id)
    parts: List[str] = []
    parts.append(f"Weekly review ({review.week_start} to {review.week_end}):")
    if review.objectives:
        parts.append("Objectives:")
        for o in review.objectives[:5]:
            parts.append(f"  • {o['title']} — {o['priority']}, "
                         f"{int(o['progress'] * 100)}% complete")
    if review.priority_tasks:
        parts.append("Priority tasks:")
        for t in review.priority_tasks[:5]:
            parts.append(f"  • {t['title']} — {t['suggested_priority']} priority")
    if review.upcoming_deadlines:
        parts.append("Upcoming deadlines:")
        for d in review.upcoming_deadlines[:5]:
            parts.append(f"  • {d['title']} — {d['date']} ({d['days_until']} day(s))")
    if review.blockers:
        parts.append("Blockers:")
        for b in review.blockers[:5]:
            parts.append(f"  • {b['title']} — {b['reason']}")
    if review.completed_work:
        parts.append("Completed this period:")
        for c in review.completed_work[:5]:
            parts.append(f"  • {c['title']}")
    parts.extend(review.notes)
    parts.append("Reply with corrections if anything needs updating.")
    return Triage(
        kind=TriageKind.CONVERSATION,
        text="\n".join(parts),
        diagnostic="v15_weekly_review",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_postpone(owner_id: str, question: str) -> Triage:
    # List lower-priority tasks that could be postponed
    calcs = _pi_engine.priority_engine.calculate_all_task_priorities(owner_id)
    low_priority = [c for c in calcs if c.calculated_priority.value == "LOW" and not c.owner_confirmed]
    parts: List[str] = []
    if low_priority:
        parts.append("Tasks that could be postponed (low priority, not owner-confirmed):")
        for c in low_priority[:5]:
            parts.append(f"  • {c.title}")
    else:
        parts.append("No low-priority, unconfirmed tasks found to postpone.")
    parts.append("Nothing is changed automatically — you decide what to postpone.")
    return Triage(
        kind=TriageKind.CONVERSATION,
        text="\n".join(parts),
        diagnostic="v15_postpone",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_task_importance(owner_id: str, question: str) -> Triage:
    # Explain why a task is important using priority calculation factors
    calcs = _pi_engine.priority_engine.calculate_all_task_priorities(owner_id)
    parts: List[str] = []
    if calcs:
        top = calcs[0]
        parts.append(f"Why '{top.title}' is important:")
        parts.append(top.explanation)
    else:
        parts.append("No tasks recorded to evaluate importance.")
    return Triage(
        kind=TriageKind.CONVERSATION,
        text="\n".join(parts),
        diagnostic="v15_task_importance",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_changes(owner_id: str, question: str) -> Triage:
    # Report what's changed: new tasks, updated goals, etc.
    ctx = _pi_engine.get_context(owner_id)
    parts: List[str] = []
    parts.append("Changes since your last context snapshot:")
    if ctx.active_tasks:
        parts.append(f"  • {len(ctx.active_tasks)} active task(s) recorded")
    if ctx.active_goals:
        parts.append(f"  • {len(ctx.active_goals)} active goal(s) recorded")
    if ctx.active_projects:
        parts.append(f"  • {len(ctx.active_projects)} active project(s) recorded")
    if ctx.upcoming_dates:
        parts.append(f"  • {len(ctx.upcoming_dates)} upcoming date(s)")
    if not ctx.active_tasks and not ctx.active_goals and not ctx.active_projects:
        parts.append("  No personal context recorded yet.")
    parts.append("No change history is stored; this is a snapshot of current state.")
    return Triage(
        kind=TriageKind.CONVERSATION,
        text="\n".join(parts),
        diagnostic="v15_changes",
        speak=True,
        response_status="SUCCESS",
    )


# ── V15.2 execution handlers ───────────────────────────────────────────────

def _handle_execute_plan(owner_id: str, question: str) -> Triage:
    """Execute the most recent approved plan for the owner."""
    engine = _get_execution_engine()
    plans = engine.list_plans(owner_id)
    approved_plans = [p for p in plans if p.status.value == "APPROVED"]
    if not approved_plans:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="No approved plan found to execute. Create and approve a plan first.",
            diagnostic="v15_execute_plan",
            speak=True,
            response_status="SUCCESS",
        )
    # Execute the most recent approved plan
    plan = approved_plans[0]
    from orchestration.executor import ExecutionIdentity
    identity = ExecutionIdentity(owner_id=owner_id, session_id="voice", computer_session_id="")
    result = engine.execute_plan(owner_id, plan.plan_id, identity)
    status_text = "completed successfully" if result.status.value == "SUCCESS" else f"failed: {result.status.value}"
    return Triage(
        kind=TriageKind.CONVERSATION,
        text=f"Plan '{plan.objective}' {status_text}. Execution ID: {result.execution_id}",
        diagnostic="v15_execute_plan",
        speak=True,
        response_status="SUCCESS" if result.status.value == "SUCCESS" else "STEP_FAILED",
    )


def _handle_approve_plan(owner_id: str, question: str) -> Triage:
    """Approve the most recent pending plan for the owner."""
    engine = _get_execution_engine()
    plans = engine.list_plans(owner_id)
    pending_plans = [p for p in plans if p.status.value == "PENDING_APPROVAL"]
    if not pending_plans:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="No plan pending approval. Create a plan first.",
            diagnostic="v15_approve_plan",
            speak=True,
            response_status="SUCCESS",
        )
    plan = pending_plans[0]
    ok, msg = engine.approve_plan(owner_id, plan.plan_id, "voice")
    return Triage(
        kind=TriageKind.CONVERSATION,
        text=f"Plan '{plan.objective}' {'approved' if ok else 'not approved'}: {msg}",
        diagnostic="v15_approve_plan",
        speak=True,
        response_status="SUCCESS" if ok else "STEP_FAILED",
    )


def _handle_reject_plan(owner_id: str, question: str) -> Triage:
    """Reject the most recent pending plan for the owner."""
    engine = _get_execution_engine()
    plans = engine.list_plans(owner_id)
    pending_plans = [p for p in plans if p.status.value == "PENDING_APPROVAL"]
    if not pending_plans:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="No plan pending approval to reject.",
            diagnostic="v15_reject_plan",
            speak=True,
            response_status="SUCCESS",
        )
    plan = pending_plans[0]
    ok, msg = engine.reject_plan(owner_id, plan.plan_id, "voice")
    return Triage(
        kind=TriageKind.CONVERSATION,
        text=f"Plan '{plan.objective}' {'rejected' if ok else 'not rejected'}: {msg}",
        diagnostic="v15_reject_plan",
        speak=True,
        response_status="SUCCESS" if ok else "STEP_FAILED",
    )


def _handle_create_plan(owner_id: str, question: str) -> Triage:
    """Create a new execution plan from the question."""
    # Extract intent from question
    intent = question
    for prefix in ("create plan", "make plan", "build plan", "plan to"):
        if intent.lower().startswith(prefix):
            intent = intent[len(prefix):].strip()
            break

    # Get or create a task_id
    task_id = f"task_{int(time.time())}_{uuid.uuid4().hex[:6]}"

    # Build plan from intent using engine
    engine = _get_execution_engine()
    plan = engine.build_plan_from_intent(owner_id, task_id, intent)
    if not plan:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="Could not create a plan from that request. Please be more specific about what you want to execute.",
            diagnostic="v15_create_plan",
            speak=True,
            response_status="SUCCESS",
        )

    # Validate the plan
    valid, errors = engine.validate_plan(owner_id, plan.plan_id)
    if not valid:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text=f"Plan created but validation failed: {', '.join(errors)}",
            diagnostic="v15_create_plan",
            speak=True,
            response_status="SUCCESS",
        )

    actions_text = "\n".join(f"  • {a.description} ({a.risk.value})" for a in plan.actions)
    return Triage(
        kind=TriageKind.CONVERSATION,
        text=f"Plan created for: {plan.objective}\nActions:\n{actions_text}\nPlan ID: {plan.plan_id}\nSay 'approve plan' to approve for execution.",
        diagnostic="v15_create_plan",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_show_plan(owner_id: str, question: str) -> Triage:
    """Show the most recent plan for the owner."""
    engine = _get_execution_engine()
    plans = engine.list_plans(owner_id)
    if not plans:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="No plans found. Create a plan first.",
            diagnostic="v15_show_plan",
            speak=True,
            response_status="SUCCESS",
        )
    plan = plans[0]
    status_val = plan.status.value if hasattr(plan.status, 'value') else str(plan.status)
    risk_val = plan.risk_level.value if hasattr(plan.risk_level, 'value') else str(plan.risk_level)
    actions_text = "\n".join(f"  • {a.description} ({a.risk.value}, {'needs approval' if a.requires_approval else 'auto'})" for a in plan.actions)
    return Triage(
        kind=TriageKind.CONVERSATION,
        text=f"Plan: {plan.objective}\nStatus: {status_val}\nRisk: {risk_val}\nActions:\n{actions_text}\nPlan ID: {plan.plan_id}",
        diagnostic="v15_show_plan",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_verify_execution(owner_id: str, question: str) -> Triage:
    """Verify the most recent execution."""
    engine = _get_execution_engine()
    plans = engine.list_plans(owner_id)
    executed_plans = [p for p in plans if p.status.value in ("COMPLETED", "PARTIAL", "FAILED")]
    if not executed_plans:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="No executed plans to verify.",
            diagnostic="v15_verify_execution",
            speak=True,
            response_status="SUCCESS",
        )
    plan = executed_plans[0]
    results = engine.verification.verify_plan(owner_id, plan.plan_id)
    return Triage(
        kind=TriageKind.CONVERSATION,
        text=f"Verification for plan '{plan.objective}': {results.get('note', 'Done')}",
        diagnostic="v15_verify_execution",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_cancel_plan(owner_id: str, question: str) -> Triage:
    """Cancel the most recent active plan."""
    engine = _get_execution_engine()
    plans = engine.list_plans(owner_id)
    active_plans = [p for p in plans if p.status.value in ("DRAFT", "VALIDATED", "PENDING_APPROVAL", "APPROVED")]
    if not active_plans:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="No active plan to cancel.",
            diagnostic="v15_cancel_plan",
            speak=True,
            response_status="SUCCESS",
        )
    plan = active_plans[0]
    # Cancel by updating status
    engine.update_plan(owner_id, plan.plan_id, status="CANCELLED")
    return Triage(
        kind=TriageKind.CONVERSATION,
        text=f"Plan '{plan.objective}' cancelled.",
        diagnostic="v15_cancel_plan",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_modify_plan(owner_id: str, question: str) -> Triage:
    """Request a modification to the most recent plan."""
    engine = _get_execution_engine()
    plans = engine.list_plans(owner_id)
    if not plans:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="No plan to modify.",
            diagnostic="v15_modify_plan",
            speak=True,
            response_status="SUCCESS",
        )
    plan = plans[0]
    status_val = plan.status.value if hasattr(plan.status, 'value') else str(plan.status)
    if status_val in ("EXECUTING", "COMPLETED", "CANCELLED"):
        return Triage(
            kind=TriageKind.CONVERSATION,
            text=f"Cannot modify plan in {status_val} state.",
            diagnostic="v15_modify_plan",
            speak=True,
            response_status="SUCCESS",
        )
    return Triage(
        kind=TriageKind.CONVERSATION,
        text=f"Plan '{plan.objective}' is in {status_val} state. Use the dashboard to modify specific actions, or create a new plan.",
        diagnostic="v15_modify_plan",
        speak=True,
        response_status="SUCCESS",
    )


# ── V15.3 proactive intelligence handlers ──────────────────────────────────

def _handle_proactive_insights(owner_id: str, question: str) -> Triage:
    """Retrieve the highest-value current proactive insights for the owner."""
    engine = _get_proactive_engine()
    insights = engine.get_insights(owner_id, limit=10)
    if not insights:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="No proactive insights at this time. Everything looks stable.",
            diagnostic="v15_proactive_insights",
            speak=True,
            response_status="SUCCESS",
        )
    parts: List[str] = []
    parts.append(f"Proactive insights ({len(insights)}):")
    for ins in insights[:7]:
        severity_marker = {
            "CRITICAL": " [CRITICAL]",
            "HIGH": " [HIGH]",
            "MEDIUM": " [MEDIUM]",
            "LOW": " [low]",
        }.get(ins.severity or "", "")
        parts.append(f"  • {ins.title}{severity_marker}")
        if ins.evidence:
            parts.append(f"    Evidence: {ins.evidence[:120]}")
        if ins.recommended_action:
            parts.append(f"    Suggested: {ins.recommended_action}")
    parts.append("Say 'dismiss this' to dismiss an insight, or 'acknowledge this' to acknowledge it.")
    return Triage(
        kind=TriageKind.CONVERSATION,
        text="\n".join(parts),
        diagnostic="v15_proactive_insights",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_dismiss_insight(owner_id: str, question: str) -> Triage:
    """Dismiss the most recent active proactive insight."""
    engine = _get_proactive_engine()
    insights = engine.get_insights(owner_id, limit=1)
    if not insights:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="No active insights to dismiss.",
            diagnostic="v15_dismiss_insight",
            speak=True,
            response_status="SUCCESS",
        )
    ins = insights[0]
    ok = engine.dismiss_insight(owner_id, ins.insight_id)
    return Triage(
        kind=TriageKind.CONVERSATION,
        text=f"Dismissed insight: {ins.title}" if ok else f"Could not dismiss: {ins.title}",
        diagnostic="v15_dismiss_insight",
        speak=True,
        response_status="SUCCESS" if ok else "STEP_FAILED",
    )


def _handle_acknowledge_insight(owner_id: str, question: str) -> Triage:
    """Acknowledge the most recent active proactive insight."""
    engine = _get_proactive_engine()
    insights = engine.get_insights(owner_id, limit=1)
    if not insights:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="No active insights to acknowledge.",
            diagnostic="v15_acknowledge_insight",
            speak=True,
            response_status="SUCCESS",
        )
    ins = insights[0]
    ok = engine.acknowledge_insight(owner_id, ins.insight_id)
    return Triage(
        kind=TriageKind.CONVERSATION,
        text=f"Acknowledged insight: {ins.title}" if ok else f"Could not acknowledge: {ins.title}",
        diagnostic="v15_acknowledge_insight",
        speak=True,
        response_status="SUCCESS" if ok else "STEP_FAILED",
    )


def _handle_resolve_insight(owner_id: str, question: str) -> Triage:
    """Mark the most recent active proactive insight as resolved."""
    engine = _get_proactive_engine()
    insights = engine.get_insights(owner_id, limit=1)
    if not insights:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="No active insights to resolve.",
            diagnostic="v15_resolve_insight",
            speak=True,
            response_status="SUCCESS",
        )
    ins = insights[0]
    ok = engine.resolve_insight(owner_id, ins.insight_id)
    return Triage(
        kind=TriageKind.CONVERSATION,
        text=f"Resolved insight: {ins.title}" if ok else f"Could not resolve: {ins.title}",
        diagnostic="v15_resolve_insight",
        speak=True,
        response_status="SUCCESS" if ok else "STEP_FAILED",
    )


def _handle_daily_briefing(owner_id: str, question: str) -> Triage:
    """Generate a daily proactive briefing."""
    engine = _get_proactive_engine()
    briefing = engine.get_daily_briefing(owner_id)
    parts: List[str] = []
    parts.append(f"Daily briefing for {briefing.date}:")
    if briefing.top_priorities:
        parts.append("Top priorities:")
        for p in briefing.top_priorities[:5]:
            parts.append(f"  • {p['title']} ({p.get('severity', '')})")
    if briefing.upcoming_deadlines:
        parts.append("Upcoming deadlines:")
        for d in briefing.upcoming_deadlines[:5]:
            parts.append(f"  • {d['title']}")
    if briefing.important_blockers:
        parts.append("Blockers:")
        for b in briefing.important_blockers[:5]:
            parts.append(f"  • {b['title']}")
    if briefing.recommended_actions:
        parts.append("Recommended actions:")
        for a in briefing.recommended_actions[:5]:
            parts.append(f"  • {a['action']}")
    if not briefing.top_priorities and not briefing.upcoming_deadlines and not briefing.important_blockers:
        parts.append("No urgent items today. Everything looks stable.")
    return Triage(
        kind=TriageKind.CONVERSATION,
        text="\n".join(parts),
        diagnostic="v15_daily_briefing",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_weekly_briefing(owner_id: str, question: str) -> Triage:
    """Generate a weekly proactive briefing."""
    engine = _get_proactive_engine()
    briefing = engine.get_weekly_briefing(owner_id)
    parts: List[str] = []
    parts.append(f"Weekly briefing ({briefing.week_start} to {briefing.week_end}):")
    if briefing.goal_progress:
        parts.append("Goal health:")
        for g in briefing.goal_progress[:5]:
            parts.append(f"  • {g['title']}")
    if briefing.project_health:
        parts.append("Project health:")
        for p in briefing.project_health[:5]:
            parts.append(f"  • {p['title']}")
    if briefing.overdue_work:
        parts.append("Overdue work:")
        for w in briefing.overdue_work[:5]:
            parts.append(f"  • {w['title']}")
    if briefing.upcoming_milestones:
        parts.append("Upcoming milestones:")
        for m in briefing.upcoming_milestones[:5]:
            parts.append(f"  • {m['title']}")
    if briefing.suggested_adjustments:
        parts.append("Suggested adjustments:")
        for s in briefing.suggested_adjustments[:5]:
            parts.append(f"  • {s['title']}")
    if not briefing.goal_progress and not briefing.project_health and not briefing.overdue_work:
        parts.append("No significant items this week. Everything looks stable.")
    return Triage(
        kind=TriageKind.CONVERSATION,
        text="\n".join(parts),
        diagnostic="v15_weekly_briefing",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_good_morning(owner_id: str, question: str) -> Triage:
    """Good morning handler — presents daily briefing if proactive briefings enabled."""
    engine = _get_proactive_engine()
    briefing = engine.get_daily_briefing(owner_id)
    parts: List[str] = []
    parts.append("Good morning!")
    if briefing.top_priorities:
        parts.append(f"Today's top priority: {briefing.top_priorities[0]['title']}")
    if briefing.upcoming_deadlines:
        parts.append(f"Upcoming: {briefing.upcoming_deadlines[0]['title']}")
    if briefing.important_blockers:
        parts.append(f"Blocker to address: {briefing.important_blockers[0]['title']}")
    if not briefing.top_priorities and not briefing.upcoming_deadlines and not briefing.important_blockers:
        parts.append("No urgent items today. Have a productive day!")
    return Triage(
        kind=TriageKind.CONVERSATION,
        text=" ".join(parts),
        diagnostic="v15_good_morning",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_why_urgent(owner_id: str, question: str) -> Triage:
    """Explain why the most recent insight is urgent, citing evidence."""
    engine = _get_proactive_engine()
    insights = engine.get_insights(owner_id, limit=1)
    if not insights:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="No active insights to explain.",
            diagnostic="v15_why_urgent",
            speak=True,
            response_status="SUCCESS",
        )
    ins = insights[0]
    parts: List[str] = []
    parts.append(f"Why '{ins.title}' needs attention:")
    parts.append(f"Evidence: {ins.evidence}")
    if ins.facts:
        parts.append(f"Confirmed facts: {'; '.join(ins.facts)}")
    if ins.inferences:
        parts.append(f"Inferences (not verified facts): {'; '.join(ins.inferences)}")
    if ins.recommended_action:
        parts.append(f"Suggested action: {ins.recommended_action}")
    parts.append(f"Confidence: {int(ins.confidence * 100)}%")
    if ins.confidence < 0.7:
        parts.append("Note: This is a lower-confidence observation, not a confirmed problem.")
    return Triage(
        kind=TriageKind.CONVERSATION,
        text=" ".join(parts),
        diagnostic="v15_why_urgent",
        speak=True,
        response_status="SUCCESS",
    )


# ── V18.3.0 Goal-Oriented Conversation Handlers ────────────────────────────

def _handle_goal_list(owner_id: str, question: str) -> Triage:
    """List all active goals with progress."""
    goals = personal_store.list_goals(owner_id)
    active_goals = [g for g in goals if g.get("status") == "ACTIVE"]
    
    parts: List[str] = []
    if not active_goals:
        parts.append("No active goals recorded. Tell me what you'd like to achieve.")
    else:
        parts.append(f"Active goals ({len(active_goals)}):")
        for g in active_goals:
            progress_pct = int(g.get("progress", 0) * 100)
            status_marker = " (on track)" if g.get("health_score", 1.0) > 0.7 else " (AT RISK)"
            parts.append(f"  • {g.get('title', '')} — {g.get('priority', '')} priority, {progress_pct}%{status_marker}")
            if g.get("next_action"):
                parts.append(f"    Next: {g['next_action']}")
            if g.get("blockers"):
                parts.append(f"    Blockers: {', '.join(g['blockers'][:3])}")
    return Triage(
        kind=TriageKind.CONVERSATION,
        text="\n".join(parts),
        diagnostic="v18_goal_list",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_goal_progress(owner_id: str, question: str) -> Triage:
    """Show detailed progress for a specific goal or all goals."""
    from core.v15.goal_progress import GoalProgressEngine
    engine = GoalProgressEngine()
    
    q_lower = question.lower()
    goal_id = None
    
    # Try to find a specific goal mentioned
    goals = personal_store.list_goals(owner_id)
    for g in goals:
        if g.get("title", "").lower() in question.lower():
            goal_id = g.get("goal_id")
            break
    
    if goal_id:
        progress = engine.assess_goal(owner_id, goal_id)
        if not progress:
            return Triage(
                kind=TriageKind.CONVERSATION,
                text="Could not assess goal progress.",
                diagnostic="v18_goal_progress",
                speak=True,
                response_status="SUCCESS",
            )
        
        parts = [f"Goal: {progress.title}"]
        parts.append(f"Status: {progress.status}")
        parts.append(f"Progress: {int(progress.progress * 100)}% ({progress.progress_source})")
        parts.append(f"Evidence: {progress.progress_evidence or 'none'}")
        
        if progress.related_tasks:
            parts.append(f"Related tasks ({len(progress.related_tasks)}):")
            for t in progress.related_tasks[:5]:
                parts.append(f"  • {t['title']} — {t['status']}")
        
        if progress.blocked_tasks:
            parts.append("Blocked tasks:")
            for t in progress.blocked_tasks:
                parts.append(f"  • {t['title']} — blocked by {t.get('blocked_by', 'unknown')}")
        
        if progress.next_actionable_step:
            parts.append(f"Next actionable step: {progress.next_actionable_step}")
        
        if progress.blockers:
            parts.append(f"Blockers: {', '.join(progress.blockers)}")
        
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="\n".join(parts),
            diagnostic="v18_goal_progress",
            speak=True,
            response_status="SUCCESS",
        )
    
    # Show summary for all goals
    summary = engine.summary(owner_id)
    parts = [f"Goal progress summary ({summary['total_active_goals']} active goals):"]
    if summary["goals"]:
        for g in summary["goals"]:
            marker = " ✓" if g["is_on_track"] else " ⚠"
            parts.append(f"  • {g['title']} — {g['priority']} priority, {int(g['progress'] * 100)}%{marker}")
    if summary["blocked"] > 0:
        parts.append(f"\n⚠ {summary['blocked']} goal(s) have blocked tasks.")
    if summary["no_next_action"] > 0:
        parts.append(f"⚠ {summary['no_next_action']} goal(s) have no next action.")
    
    return Triage(
        kind=TriageKind.CONVERSATION,
        text="\n".join(parts),
        diagnostic="v18_goal_progress",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_goal_decompose(owner_id: str, question: str) -> Triage:
    """Decompose a goal into milestones and tasks."""
    from core.v15.goal_decomposition import GoalDecompositionEngine
    engine = GoalDecompositionEngine()
    
    # Find the goal to decompose
    goals = personal_store.list_goals(owner_id)
    goal_id = None
    q_lower = question.lower()
    
    for g in personal_store.list_goals(owner_id):
        if g.get("title", "").lower() in question.lower():
            goal_id = g.get("goal_id")
            break
    
    if not goal_id:
        # Try to find by keywords
        for g in personal_store.list_goals(owner_id):
            if g.get("status") == "ACTIVE":
                if any(w in question.lower() for w in g.get("title", "").lower().split() if len(w) > 3):
                    goal_id = g.get("goal_id")
                    break
    
    if not goal_id:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="Could not identify which goal to decompose. Please specify the goal title.",
            diagnostic="v18_goal_decompose",
            speak=True,
            response_status="SUCCESS",
        )
    
    # Check if already decomposed
    existing = personal_store.get_goal_decomposition_by_goal(owner_id, goal_id)
    if existing:
        parts = [f"Goal already decomposed: {existing.get('title', '')}"]
        parts.append(f"Status: {existing.get('status', 'DRAFT')}")
        parts.append(f"Milestones: {len(existing.get('milestones', []))}")
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="\n".join(parts),
            diagnostic="v18_goal_decompose",
            speak=True,
            response_status="SUCCESS",
        )
    
    # Decompose
    result = engine.decompose_goal(owner_id, goal_id)
    engine.save_decomposition(owner_id, result)
    
    parts = [f"Decomposed goal: {result.decomposition.goal_id}"]
    parts.append(f"Confidence: {int(result.confidence * 100)}%")
    parts.append(f"Reasoning: {result.reasoning}")
    parts.append(f"\nMilestones ({len(result.milestones)}):")
    for ms in result.milestones:
        parts.append(f"  {ms['order']}. {ms['title']} (~{ms.get('estimated_days', '?')} days)")
    parts.append(f"\nSuggested tasks: {len(result.suggested_tasks)}")
    
    return Triage(
        kind=TriageKind.CONVERSATION,
        text="\n".join(parts),
        diagnostic="v18_goal_decompose",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_goal_milestones(owner_id: str, question: str) -> Triage:
    """Show milestones for a goal."""
    from core.v15.goal_decomposition import GoalDecompositionEngine
    
    # Find goal
    goal_id = None
    for g in personal_store.list_goals(owner_id):
        if g.get("title", "").lower() in question.lower():
            goal_id = g.get("goal_id")
            break
    
    if not goal_id:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="Could not identify which goal. Please specify the goal title.",
            diagnostic="v18_goal_milestones",
            speak=True,
            response_status="SUCCESS",
        )
    
    engine = GoalDecompositionEngine()
    milestones = engine.get_milestone_progress(owner_id, goal_id)
    
    parts = [f"Milestone progress for goal {goal_id}:"]
    parts.append(f"Total: {milestones['total']}, Completed: {milestones['completed']}, In Progress: {milestones['in_progress']}, Pending: {milestones['pending']}, Blocked: {milestones['blocked']}")
    parts.append(f"Progress: {milestones.get('progress_pct', 0)}%")
    
    # List milestones
    decomp = personal_store.get_goal_decomposition_by_goal(owner_id, goal_id)
    if decomp:
        for ms in decomp.get("milestones", []):
            status_marker = " ✓" if ms.get("status") == "COMPLETED" else " ⚠" if ms.get("status") == "BLOCKED" else " ○"
            parts.append(f"  {ms.get('order', '?')}. {ms.get('title', '')}{status_marker}")
            if ms.get("task_ids"):
                parts.append(f"    Tasks: {', '.join(ms['task_ids'])}")
    
    return Triage(
        kind=TriageKind.CONVERSATION,
        text="\n".join(parts),
        diagnostic="v18_goal_milestones",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_goal_deadlines(owner_id: str, question: str) -> Triage:
    """Show upcoming goal deadlines."""
    from core.v15.deadline import DeadlineEngine
    engine = DeadlineEngine()
    text = engine.summary_text(owner_id)
    return Triage(
        kind=TriageKind.CONVERSATION,
        text=text,
        diagnostic="v18_goal_deadlines",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_what_next(owner_id: str, question: str) -> Triage:
    """Suggest what to work on next based on goals and priorities."""
    from core.v15.priority import PriorityEngine
    from core.v15.goal_decomposition import GoalDecompositionEngine
    
    engine = PriorityEngine()
    decomp_engine = GoalDecompositionEngine()
    
    # Get prioritized tasks
    calcs = engine.calculate_all_task_priorities(owner_id)
    
    # Get goal decomposition for next actionable step
    goals = personal_store.list_goals(owner_id)
    next_actions = []
    
    for g in personal_store.list_goals(owner_id):
        if g.get("status") == "ACTIVE" and g.get("next_action"):
            next_actions.append(f"Goal '{g.get('title')}': {g.get('next_action')}")
    
    parts = ["What to work on next:"]
    
    if next_actions:
        parts.append("\nFrom your goals:")
        for a in next_actions[:3]:
            parts.append(f"  • {a}")
    
    if calcs:
        parts.append("\nTop priority tasks:")
        for c in calcs[:3]:
            parts.append(f"  • {c.title} ({c.calculated_priority.value})")
    
    # Add proactive insights
    from core.v15.proactive import get_proactive_engine
    proactive = get_proactive_engine()
    insights = proactive.get_insights(owner_id, limit=3)
    if insights:
        parts.append("\nProactive suggestions:")
        for ins in insights:
            parts.append(f"  • {ins.title} ({ins.severity})")
    
    if len(parts) == 1:
        parts.append("No active tasks or goals found. Tell me what you'd like to achieve.")
    
    return Triage(
        kind=TriageKind.CONVERSATION,
        text="\n".join(parts),
        diagnostic="v18_what_next",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_goal_blockers(owner_id: str, question: str) -> Triage:
    """Show blockers across all goals."""
    from core.v15.intelligence import PersonalIntelligenceEngine
    engine = PersonalIntelligenceEngine()
    
    blocked = engine.get_blocked(owner_id)
    
    if not blocked:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="No blocked items detected. Everything is flowing smoothly.",
            diagnostic="v18_goal_blockers",
            speak=True,
            response_status="SUCCESS",
        )
    
    parts = [f"Blocked items ({len(blocked)}):"]
    for b in blocked:
        parts.append(f"  • {b['title']} — {b['reason']}")
    
    return Triage(
        kind=TriageKind.CONVERSATION,
        text="\n".join(parts),
        diagnostic="v18_goal_blockers",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_goal_milestone_update(owner_id: str, question: str) -> Triage:
    """Update a milestone status."""
    from core.v15.goal_decomposition import GoalDecompositionEngine
    from core.v15.models import MilestoneStatus
    
    engine = GoalDecompositionEngine()
    
    # Parse question for milestone ID and status
    q_lower = question.lower()
    
    # Look for milestone ID pattern
    import re
    ms_match = re.search(r'ms_[a-f0-9]{12}', question)
    if not ms_match:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="Please specify the milestone ID (e.g., 'ms_abc123') and new status (completed/in_progress/blocked).",
            diagnostic="v18_milestone_update",
            speak=True,
            response_status="SUCCESS",
        )
    
    ms_id = ms_match.group(0)
    
    # Determine new status
    new_status = None
    if "completed" in q_lower or "done" in q_lower:
        new_status = MilestoneStatus.COMPLETED.value
    elif "in progress" in q_lower or "started" in q_lower:
        new_status = MilestoneStatus.IN_PROGRESS.value
    elif "blocked" in q_lower:
        new_status = MilestoneStatus.BLOCKED.value
    elif "pending" in q_lower:
        new_status = MilestoneStatus.PENDING.value
    
    if not new_status:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="Please specify a valid status: completed, in_progress, blocked, or pending.",
            diagnostic="v18_milestone_update",
            speak=True,
            response_status="SUCCESS",
        )
    
    # Get completion evidence
    evidence = ""
    if "evidence" in q_lower:
        evidence = question.split("evidence")[-1].strip()
    
    ok = engine.update_milestone_status(
        owner_id=owner_id,
        milestone_id=ms_id,
        status=new_status,
        completion_evidence=evidence,
    )
    
    if ok:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text=f"Milestone {ms_id} updated to {new_status}.",
            diagnostic="v18_milestone_update",
            speak=True,
            response_status="SUCCESS",
        )
    else:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text=f"Could not update milestone {ms_id}.",
            diagnostic="v18_milestone_update",
            speak=True,
            response_status="STEP_FAILED",
        )


def _handle_goal_outcome(owner_id: str, question: str) -> Triage:
    """Show outcome verification for a goal."""
    from core.v15.outcome_intelligence import get_goal_outcome_summary, get_outcome_insights
    
    # Find goal
    goal_id = None
    for g in personal_store.list_goals(owner_id):
        if g.get("title", "").lower() in question.lower():
            goal_id = g.get("goal_id")
            break
    
    if not goal_id:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="Could not identify which goal. Please specify the goal title.",
            diagnostic="v18_goal_outcome",
            speak=True,
            response_status="SUCCESS",
        )
    
    summary = get_goal_outcome_summary(owner_id, goal_id)
    insights = get_outcome_insights(owner_id)
    
    parts = [f"Outcome summary for goal: {goal_id}"]
    parts.append(f"Claims: {summary.total_claims}, Verified: {summary.verified_claims}")
    parts.append(f"Stages achieved: {', '.join(s.value for s in summary.stages_achieved) if summary.stages_achieved else 'none'}")
    parts.append(f"Progress delta: {summary.progress_delta:.1%}")
    parts.append(f"Completion verified: {'Yes' if summary.completion_verified else 'No'}")
    
    if insights:
        parts.append("\nInsights:")
        for ins in insights[:3]:
            parts.append(f"  • {ins['type']} ({ins['severity']}): {ins['message'][:80]}")
    
    return Triage(
        kind=TriageKind.CONVERSATION,
        text="\n".join(parts),
        diagnostic="v18_goal_outcome",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_goal_verification(owner_id: str, question: str) -> Triage:
    """Verify goal completion with evidence."""
    from core.v15.outcome_intelligence import verify_goal_completion, Evidence, EvidenceType
    
    # Find goal
    goal_id = None
    for g in personal_store.list_goals(owner_id):
        if g.get("title", "").lower() in question.lower():
            goal_id = g.get("goal_id")
            break
    
    if not goal_id:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="Could not identify which goal. Please specify the goal title.",
            diagnostic="v18_goal_verify",
            speak=True,
            response_status="SUCCESS",
        )
    
    # This is a template - in practice, evidence would come from actual execution
    return Triage(
        kind=TriageKind.CONVERSATION,
        text=(
            f"To verify completion of goal '{goal_id}', provide evidence of type:\n"
            f"  • GOAL_MILESTONE: Milestone completion evidence\n"
            f"  • METRIC_DELTA: Measured progress delta (e.g., progress went from 80% to 100%)\n"
            f"  • OWNER_CONFIRMATION: Your explicit confirmation\n\n"
            f"Current goal status: {personal_store.get_goal(owner_id, goal_id).get('status', 'UNKNOWN')}\n"
            f"Current progress: {personal_store.get_goal(owner_id, goal_id).get('progress', 0):.0%}\n\n"
            f"Use the dashboard or provide evidence via the API to verify completion."
        ),
        diagnostic="v18_goal_verify",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_goal_insights(owner_id: str, question: str) -> Triage:
    """Show outcome insights for goals."""
    from core.v15.outcome_intelligence import get_outcome_insights
    
    insights = get_outcome_insights(owner_id)
    
    if not insights:
        return Triage(
            kind=TriageKind.CONVERSATION,
            text="No outcome insights at this time. Everything looks good.",
            diagnostic="v18_goal_insights",
            speak=True,
            response_status="SUCCESS",
        )
    
    parts = [f"Goal outcome insights ({len(insights)}):"]
    for ins in insights:
        parts.append(f"  • {ins['type']} ({ins['severity']}): {ins['message'][:100]}")
        parts.append(f"    Action: {ins.get('action', 'N/A')}")
    
    return Triage(
        kind=TriageKind.CONVERSATION,
        text="\n".join(parts),
        diagnostic="v18_goal_insights",
        speak=True,
        response_status="SUCCESS",
    )


def _handle_goal_decompose_status(owner_id: str, question: str) -> Triage:
    """Show decomposition status for all goals."""
    decomp_count = 0
    total_goals = 0
    
    for g in personal_store.list_goals(owner_id):
        if g.get("status") == "ACTIVE":
            total_goals += 1
            decomp = personal_store.get_goal_decomposition_by_goal(owner_id, g.get("goal_id"))
            if decomp:
                decomp_count += 1
    
    parts = [f"Goal decomposition status: {decomp_count}/{total_goals} active goals decomposed"]
    
    for g in personal_store.list_goals(owner_id):
        if g.get("status") == "ACTIVE":
            decomp = personal_store.get_goal_decomposition_by_goal(owner_id, g.get("goal_id"))
            status = "Decomposed" if decomp else "Not decomposed"
            parts.append(f"  • {g.get('title', '')}: {status}")
            if decomp:
                ms_count = len(decomp.get("milestones", []))
                parts.append(f"    Milestones: {ms_count}")
    
    return Triage(
        kind=TriageKind.CONVERSATION,
        text="\n".join(parts),
        diagnostic="v18_goal_decompose_status",
        speak=True,
        response_status="SUCCESS",
    )


def record_personal_fact(owner_id: str, fact: str, source: str = "USER_CONVERSATION",
                         confidence: float = 0.5) -> bool:
    """Record an explicit owner-stated fact as a personal profile entry.

    Only called when the owner explicitly asks to be remembered something.
    Never auto-converts conversation details.
    """
    try:
        existing = personal_store.get_profile(owner_id)
        if existing:
            resp = existing.get("responsibilities", [])
            if isinstance(resp, list) and fact not in resp:
                resp.append(fact)
                existing["responsibilities"] = resp
                personal_store.set_profile(owner_id, existing)
            else:
                existing["responsibilities"] = [fact]
                personal_store.set_profile(owner_id, existing)
        else:
            from core.v15.models import PersonalProfile, EvidenceSource
            prof = PersonalProfile(
                owner_id=owner_id,
                responsibilities=[fact],
                source=EvidenceSource.USER_EXPLICIT if source == "USER_EXPLICIT" else EvidenceSource.USER_CONVERSATION,
                confidence=confidence,
                confirmed=(source == "USER_EXPLICIT"),
            )
            personal_store.set_profile(owner_id, prof.to_dict())
        return True
    except Exception:
        return False


def get_personal_context_dict(owner_id: str) -> Dict[str, Any]:
    """Return the assembled personal context as a dict (for dashboard/pipeline use)."""
    ctx = _pi_engine.get_context(owner_id)
    return ctx.to_dict()
    """Record an explicit owner-stated fact as a personal profile entry.

    Only called when the owner explicitly asks to be remembered something.
    Never auto-converts conversation details.
    """
    try:
        existing = personal_store.get_profile(owner_id)
        if existing:
            resp = existing.get("responsibilities", [])
            if isinstance(resp, list) and fact not in resp:
                resp.append(fact)
                existing["responsibilities"] = resp
                personal_store.set_profile(owner_id, existing)
            else:
                existing["responsibilities"] = [fact]
                personal_store.set_profile(owner_id, existing)
        else:
            from core.v15.models import PersonalProfile, EvidenceSource
            prof = PersonalProfile(
                owner_id=owner_id,
                responsibilities=[fact],
                source=EvidenceSource.USER_EXPLICIT if source == "USER_EXPLICIT" else EvidenceSource.USER_CONVERSATION,
                confidence=confidence,
                confirmed=(source == "USER_EXPLICIT"),
            )
            personal_store.set_profile(owner_id, prof.to_dict())
        return True
    except Exception:
        return False


def get_personal_context_dict(owner_id: str) -> Dict[str, Any]:
    """Return the assembled personal context as a dict (for dashboard/pipeline use)."""
    ctx = _pi_engine.get_context(owner_id)
    return ctx.to_dict()

