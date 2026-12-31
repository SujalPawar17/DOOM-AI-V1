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

