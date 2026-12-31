"""
DOOM V15.3 — Proactive Personal Intelligence: proactive intelligence engine.

Continuously evaluates owner context and identifies important changes in work,
goals, priorities, commitments, and projects. Produces structured, evidence-based
insights that are informational only — never executes, never auto-changes status.

Design principles:
- Deterministic rules for factual detection (deadlines, blockers, status changes).
- Local Ollama only for synthesis; never for authorization or fact-determination.
- All reads owner-scoped; cross-owner access impossible by design.
- Full lifecycle: DETECTED → VALIDATED → STORED → PRESENTED →
  ACKNOWLEDGED / DISMISSED / EXPIRED / RESOLVED.
- Deduplication with cooldown periods; dismissed insights don't reappear unchanged.
- No automatic execution; recommended actions go through V15.2 canonical lifecycle.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from core.v15.models import (
    PersonalGoal, PersonalProject, PersonalTask, PersonalDate, PersonalDecision,
    ProactiveInsight, PersonalContext, EvidenceSource, ItemStatus, ItemPriority,
    TaskSource, InsightType, InsightCategory, InsightSeverity, InsightStatus, _now,
)
from core.v15.store import personal_store
from core.v15.intelligence import (
    PersonalIntelligenceEngine, _days_until, _days_until_deadline, _parse_iso_date,
)
from core.v15.priority import PriorityEngine


@dataclass
class DailyBriefing:
    """A daily proactive briefing for an owner."""
    owner_id: str
    date: str  # ISO date
    top_priorities: List[Dict[str, Any]] = field(default_factory=list)
    upcoming_deadlines: List[Dict[str, Any]] = field(default_factory=list)
    important_blockers: List[Dict[str, Any]] = field(default_factory=list)
    project_changes: List[Dict[str, Any]] = field(default_factory=list)
    recommended_actions: List[Dict[str, Any]] = field(default_factory=list)
    insights: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "owner_id": self.owner_id,
            "date": self.date,
            "top_priorities": self.top_priorities,
            "upcoming_deadlines": self.upcoming_deadlines,
            "important_blockers": self.important_blockers,
            "project_changes": self.project_changes,
            "recommended_actions": self.recommended_actions,
            "insights": self.insights,
        }


@dataclass
class WeeklyBriefing:
    """A weekly proactive briefing for an owner."""
    owner_id: str
    week_start: str  # ISO date (Monday)
    week_end: str  # ISO date (Sunday)
    goal_progress: List[Dict[str, Any]] = field(default_factory=list)
    project_health: List[Dict[str, Any]] = field(default_factory=list)
    completed_commitments: List[Dict[str, Any]] = field(default_factory=list)
    overdue_work: List[Dict[str, Any]] = field(default_factory=list)
    upcoming_milestones: List[Dict[str, Any]] = field(default_factory=list)
    suggested_adjustments: List[Dict[str, Any]] = field(default_factory=list)
    insights: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "owner_id": self.owner_id,
            "week_start": self.week_start,
            "week_end": self.week_end,
            "goal_progress": self.goal_progress,
            "project_health": self.project_health,
            "completed_commitments": self.completed_commitments,
            "overdue_work": self.overdue_work,
            "upcoming_milestones": self.upcoming_milestones,
            "suggested_adjustments": self.suggested_adjustments,
            "insights": self.insights,
        }


# Global engine instance
_proactive_engine: Optional["ProactiveIntelligenceEngine"] = None
_engine_lock = __import__("threading").Lock()


def get_proactive_engine() -> "ProactiveIntelligenceEngine":
    global _proactive_engine
    with _engine_lock:
        if _proactive_engine is None:
            _proactive_engine = ProactiveIntelligenceEngine()
        return _proactive_engine


def reset_proactive_engine() -> None:
    """Reset the global proactive engine instance (for tests)."""
    global _proactive_engine
    with _engine_lock:
        _proactive_engine = None


class ProactiveIntelligenceEngine:
    """
    Central proactive intelligence engine.

    Evaluates owner context across goals, projects, tasks, deadlines,
    commitments, dependencies, blockers, and execution events to produce
    structured, evidence-based insights.

    All insights are informational only — never executes, never changes
    status automatically, never invents urgency.
    """

    def __init__(self, store=None, pi_engine=None) -> None:
        self.store = store or personal_store
        self.pi_engine = pi_engine or PersonalIntelligenceEngine(store=self.store)
        self.priority_engine = PriorityEngine(store=self.store)
        self._lock = __import__("threading").RLock()
        self._insight_cooldowns: Dict[str, float] = {}  # dedup_key -> cooldown_until

    # -- Insight Generation ---------------------------------------------------

    def generate_insights(self, owner_id: str) -> List[ProactiveInsight]:
        """
        Generate all proactive insights for an owner.

        Runs all detection categories, deduplicates, validates, and persists
        new insights. Returns the complete list of active (non-dismissed,
        non-expired) insights.

        Dismissed insights with matching dedup_keys are suppressed so they
        don't immediately reappear unchanged.
        """
        ctx = self.pi_engine.get_context(owner_id)
        now_ts = _now()
        all_insights: List[ProactiveInsight] = []

        # Load existing stored insights to check for dismissed ones
        stored_insights = []
        for ins_raw in self.store.list_insights(owner_id):
            ins = ProactiveInsight.from_dict(ins_raw)
            stored_insights.append(ins)

        # Build set of dismissed dedup_keys (these should not reappear)
        dismissed_dedup_keys = {
            ins.dedup_key for ins in stored_insights
            if ins.dismissed and ins.dedup_key
        }

        # Run all detection categories
        all_insights.extend(self._detect_deadline_awareness(owner_id, ctx, now_ts))
        all_insights.extend(self._detect_project_health(owner_id, ctx, now_ts))
        all_insights.extend(self._detect_goal_health(owner_id, ctx, now_ts))
        all_insights.extend(self._detect_priority_intelligence(owner_id, ctx, now_ts))
        all_insights.extend(self._detect_commitment_intelligence(owner_id, ctx, now_ts))
        all_insights.extend(self._detect_execution_intelligence(owner_id, ctx, now_ts))

        # Validate and set lifecycle status
        validated = []
        for ins in all_insights:
            # Suppress insights matching a dismissed dedup_key
            if ins.dedup_key and ins.dedup_key in dismissed_dedup_keys:
                continue
            ins.status = InsightStatus.VALIDATED.value
            validated.append(ins)

        # Deduplicate by dedup_key
        deduped = self._deduplicate_insights(validated)

        # Filter out insights in cooldown or expired
        active = []
        for ins in deduped:
            if ins.cooldown_until and now_ts < ins.cooldown_until:
                continue  # Still in cooldown
            if ins.expires_at and now_ts > ins.expires_at:
                ins.status = InsightStatus.EXPIRED.value
                continue  # Expired
            if ins.dismissed:
                continue  # Dismissed
            active.append(ins)

        # Prioritize
        prioritized = self._prioritize_insights(active)

        # Mark as STORED and persist new ones
        existing_titles = {
            i.get("title") for i in self.store.list_insights(owner_id)
        }
        for ins in prioritized:
            ins.status = InsightStatus.STORED.value
            if ins.title not in existing_titles:
                self.store.set_insight(owner_id, ins.to_dict())

        return prioritized

    # -- Detection Categories -------------------------------------------------

    def _detect_deadline_awareness(
        self,
        owner_id: str,
        ctx: PersonalContext,
        now_ts: float,
    ) -> List[ProactiveInsight]:
        """Category A: Deadline awareness — upcoming, overdue, milestones, incomplete prerequisites."""
        insights: List[ProactiveInsight] = []

        # Load ALL dates from store (not just upcoming, since context assembly
        # filters out past dates)
        all_dates = []
        for d_raw in self.store.list_dates(owner_id):
            d = PersonalDate.from_dict(d_raw)
            all_dates.append(d)

        # Check all dates for overdue and upcoming
        for d in all_dates:
            if not d.confirmed:
                continue
            ts = _parse_iso_date(d.date)
            if ts is None:
                continue
            days = _days_until(ts)
            if days is None:
                continue

            if days < 0:
                # Overdue
                insights.append(ProactiveInsight(
                    insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                    owner_id=owner_id,
                    insight_type=InsightType.DEADLINE_APPROACHING,
                    title=f"Overdue: {d.title}",
                    description=f"{d.title} was due on {d.date} ({abs(days)} day(s) ago).",
                    evidence=f"Confirmed {d.date_type.value} '{d.title}' dated {d.date} is past due.",
                    confidence=0.95,
                    category=InsightCategory.DEADLINE_AWARENESS.value,
                    severity=InsightSeverity.HIGH.value,
                    status=InsightStatus.DETECTED.value,
                    dedup_key=f"deadline_overdue:{d.date_id}",
                    expires_at=now_ts + 7 * 86400,  # Expire after 7 days
                    recommended_action=f"Address overdue item: {d.title}",
                    facts=[f"'{d.title}' due date {d.date} has passed"],
                    recommendations=[f"Complete or reschedule {d.title}"],
                ))
            elif 0 <= days <= 7:
                # Approaching
                insights.append(ProactiveInsight(
                    insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                    owner_id=owner_id,
                    insight_type=InsightType.DEADLINE_APPROACHING,
                    title=f"Deadline approaching: {d.title}",
                    description=f"{d.title} is due on {d.date} ({days} day(s) away).",
                    evidence=f"Confirmed {d.date_type.value} '{d.title}' dated {d.date}.",
                    confidence=0.9,
                    category=InsightCategory.DEADLINE_AWARENESS.value,
                    severity=InsightSeverity.MEDIUM.value if days > 2 else InsightSeverity.HIGH.value,
                    status=InsightStatus.DETECTED.value,
                    dedup_key=f"deadline_approaching:{d.date_id}",
                    expires_at=now_ts + 14 * 86400,
                    recommended_action=f"Prepare for upcoming deadline: {d.title}",
                    facts=[f"'{d.title}' due in {days} day(s) on {d.date}"],
                    recommendations=[f"Begin work on {d.title} before deadline"],
                ))

        # Tasks with deadlines that are overdue
        for t in ctx.active_tasks:
            if not t.deadline:
                continue
            days = _days_until_deadline(t.deadline)
            if days is None:
                continue
            if days < 0:
                insights.append(ProactiveInsight(
                    insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                    owner_id=owner_id,
                    insight_type=InsightType.DEADLINE_APPROACHING,
                    title=f"Overdue task: {t.description}",
                    description=f"Task '{t.description}' was due on {t.deadline} ({abs(days)} day(s) ago).",
                    evidence=f"Active task '{t.description}' with deadline {t.deadline} is past due.",
                    confidence=0.9,
                    category=InsightCategory.DEADLINE_AWARENESS.value,
                    severity=InsightSeverity.HIGH.value,
                    status=InsightStatus.DETECTED.value,
                    dedup_key=f"task_overdue:{t.task_id}",
                    expires_at=now_ts + 7 * 86400,
                    recommended_action=f"Address overdue task: {t.description}",
                    facts=[f"Task '{t.description}' deadline {t.deadline} has passed"],
                    recommendations=[f"Complete or reschedule task '{t.description}'"],
                ))
            elif days == 0:
                insights.append(ProactiveInsight(
                    insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                    owner_id=owner_id,
                    insight_type=InsightType.DEADLINE_APPROACHING,
                    title=f"Task due today: {t.description}",
                    description=f"Task '{t.description}' is due today ({t.deadline}).",
                    evidence=f"Active task '{t.description}' has deadline {t.deadline} which is today.",
                    confidence=0.95,
                    category=InsightCategory.DEADLINE_AWARENESS.value,
                    severity=InsightSeverity.CRITICAL.value,
                    status=InsightStatus.DETECTED.value,
                    dedup_key=f"task_due_today:{t.task_id}",
                    expires_at=now_ts + 2 * 86400,
                    recommended_action=f"Complete task today: {t.description}",
                    facts=[f"Task '{t.description}' due today"],
                    recommendations=[f"Prioritize {t.description} for today"],
                ))

        return insights

    def _detect_project_health(
        self,
        owner_id: str,
        ctx: PersonalContext,
        now_ts: float,
    ) -> List[ProactiveInsight]:
        """Category B: Project health — blocked, stale, milestones at risk, dependency waits."""
        insights: List[ProactiveInsight] = []

        for proj in ctx.active_projects:
            if not proj.confirmed:
                continue

            # Project stale (no recent activity)
            if proj.last_activity is None:
                insights.append(ProactiveInsight(
                    insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                    owner_id=owner_id,
                    insight_type=InsightType.PROJECT_STALE,
                    title=f"No recent activity on project: {proj.name}",
                    description=f"Project '{proj.name}' has no recorded last-activity timestamp.",
                    evidence=f"Project '{proj.name}' last_activity is None.",
                    confidence=0.7,
                    category=InsightCategory.PROJECT_HEALTH.value,
                    severity=InsightSeverity.MEDIUM.value,
                    status=InsightStatus.DETECTED.value,
                    dedup_key=f"project_stale:{proj.project_id}",
                    expires_at=now_ts + 30 * 86400,
                    recommended_action=f"Update activity for project: {proj.name}",
                    facts=[f"Project '{proj.name}' has no recorded activity"],
                    recommendations=[f"Record recent activity for {proj.name}"],
                ))

            # Project tasks blocked by dependencies
            blocked_tasks = []
            for t in ctx.active_tasks:
                if t.project_id == proj.project_id:
                    for dep_id in t.dependencies:
                        # Check if dependency is incomplete
                        dep_incomplete = True
                        for other_t in ctx.active_tasks:
                            if other_t.task_id == dep_id:
                                if other_t.status == ItemStatus.COMPLETED:
                                    dep_incomplete = False
                                break
                        if dep_incomplete:
                            blocked_tasks.append(t.description)
                            break

            if blocked_tasks:
                insights.append(ProactiveInsight(
                    insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                    owner_id=owner_id,
                    insight_type=InsightType.TASK_BLOCKED,
                    title=f"Project has blocked tasks: {proj.name}",
                    description=f"Project '{proj.name}' has {len(blocked_tasks)} task(s) waiting on incomplete dependencies.",
                    evidence=f"Tasks in project '{proj.name}' depend on incomplete work.",
                    confidence=0.85,
                    category=InsightCategory.PROJECT_HEALTH.value,
                    severity=InsightSeverity.HIGH.value,
                    status=InsightStatus.DETECTED.value,
                    dedup_key=f"project_blocked:{proj.project_id}",
                    expires_at=now_ts + 14 * 86400,
                    recommended_action=f"Resolve dependencies for blocked tasks in {proj.name}",
                    facts=[f"Project '{proj.name}' has blocked tasks: {', '.join(blocked_tasks[:3])}"],
                    recommendations=[f"Complete dependency tasks to unblock {proj.name}"],
                ))

        return insights

    def _detect_goal_health(
        self,
        owner_id: str,
        ctx: PersonalContext,
        now_ts: float,
    ) -> List[ProactiveInsight]:
        """Category C: Goal health — no next actions, no associated tasks, stalled, approaching target."""
        insights: List[ProactiveInsight] = []

        for goal in ctx.active_goals:
            if not goal.confirmed:
                continue

            # Goal with no next action (no related tasks)
            if not goal.related_task_ids:
                insights.append(ProactiveInsight(
                    insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                    owner_id=owner_id,
                    insight_type=InsightType.GOAL_NO_NEXT_ACTION,
                    title=f"Goal has no next action: {goal.title}",
                    description=f"Goal '{goal.title}' has no associated tasks.",
                    evidence=f"Goal '{goal.title}' related_task_ids is empty.",
                    confidence=0.8,
                    category=InsightCategory.GOAL_HEALTH.value,
                    severity=InsightSeverity.MEDIUM.value,
                    status=InsightStatus.DETECTED.value,
                    dedup_key=f"goal_no_next_action:{goal.goal_id}",
                    expires_at=now_ts + 30 * 86400,
                    recommended_action=f"Add next action for goal: {goal.title}",
                    facts=[f"Goal '{goal.title}' has no associated tasks"],
                    recommendations=[f"Create tasks for goal '{goal.title}'"],
                ))

            # Stalled progress (no progress and has target date approaching)
            if goal.progress == 0.0 and goal.target_date:
                days = _days_until_deadline(goal.target_date)
                if days is not None and 0 <= days <= 14:
                    insights.append(ProactiveInsight(
                        insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                        owner_id=owner_id,
                        insight_type=InsightType.PRIORITY_REVIEW,
                        title=f"Goal with no progress approaching target: {goal.title}",
                        description=f"Goal '{goal.title}' has 0% progress and target date {goal.target_date} ({days} day(s) away).",
                        evidence=f"Goal '{goal.title}' progress is 0.0 with target date {goal.target_date}.",
                    confidence=0.85,
                    category=InsightCategory.GOAL_HEALTH.value,
                    severity=InsightSeverity.HIGH.value,
                    status=InsightStatus.DETECTED.value,
                    dedup_key=f"goal_stalled:{goal.goal_id}",
                    expires_at=now_ts + 30 * 86400,
                    recommended_action=f"Start work on goal: {goal.title}",
                    facts=[f"Goal '{goal.title}' has 0% progress"],
                    recommendations=[f"Begin work on {goal.title} before {goal.target_date}"],
                ))

            # Goal approaching target date
            if goal.target_date:
                days = _days_until_deadline(goal.target_date)
                if days is not None and 0 <= days <= 7 and goal.progress < 1.0:
                    insights.append(ProactiveInsight(
                        insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                        owner_id=owner_id,
                        insight_type=InsightType.DEADLINE_APPROACHING,
                        title=f"Goal target date approaching: {goal.title}",
                        description=f"Goal '{goal.title}' target date is {goal.target_date} ({days} day(s) away) with {int(goal.progress * 100)}% progress.",
                        evidence=f"Goal '{goal.title}' target date {goal.target_date} with {int(goal.progress * 100)}% progress.",
                    confidence=0.9,
                    category=InsightCategory.GOAL_HEALTH.value,
                    severity=InsightSeverity.HIGH.value,
                    status=InsightStatus.DETECTED.value,
                    dedup_key=f"goal_target_approaching:{goal.goal_id}",
                    expires_at=now_ts + 14 * 86400,
                    recommended_action=f"Accelerate progress on goal: {goal.title}",
                    facts=[f"Goal '{goal.title}' target in {days} day(s)"],
                    recommendations=[f"Increase progress on {goal.title}"],
                ))

        return insights

    def _detect_priority_intelligence(
        self,
        owner_id: str,
        ctx: PersonalContext,
        now_ts: float,
    ) -> List[ProactiveInsight]:
        """Category D: Priority intelligence — unscheduled important tasks, conflicts, review needed."""
        insights: List[ProactiveInsight] = []

        # Use the priority engine to get calculated priorities
        calcs = self.priority_engine.calculate_all_task_priorities(owner_id)

        for calc in calcs:
            # High calculated priority but low owner priority (potential conflict)
            if (calc.calculated_priority in (ItemPriority.HIGH, ItemPriority.CRITICAL)
                    and calc.owner_priority in (ItemPriority.LOW, ItemPriority.MEDIUM)
                    and not calc.owner_confirmed):
                insights.append(ProactiveInsight(
                    insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                    owner_id=owner_id,
                    insight_type=InsightType.PRIORITY_REVIEW,
                    title=f"Priority mismatch: '{calc.title}'",
                    description=f"Task '{calc.title}' is calculated as {calc.calculated_priority.value} priority but owner set {calc.owner_priority.value}.",
                    evidence=f"Calculated score {calc.total_score}/100 suggests {calc.calculated_priority.value}; owner set {calc.owner_priority.value}.",
                    confidence=0.75,
                    category=InsightCategory.PRIORITY_INTELLIGENCE.value,
                    severity=InsightSeverity.MEDIUM.value,
                    status=InsightStatus.DETECTED.value,
                    dedup_key=f"priority_mismatch:{calc.item_id}",
                    expires_at=now_ts + 30 * 86400,
                    recommended_action=f"Review priority for: {calc.title}",
                    facts=[f"Task '{calc.title}' calculated {calc.calculated_priority.value}; owner set {calc.owner_priority.value}"],
                    recommendations=[f"Consider raising owner priority for {calc.title}"],
                ))

            # Important task with no deadline (might need scheduling)
            if calc.calculated_priority == ItemPriority.HIGH:
                # Check if the task has no deadline (unscheduled)
                task_raw = self.store.get_task(owner_id, calc.item_id)
                if task_raw:
                    task = PersonalTask.from_dict(task_raw)
                    if not task.deadline and task.owner_confirmed:
                        insights.append(ProactiveInsight(
                            insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                            owner_id=owner_id,
                            insight_type=InsightType.PRIORITY_REVIEW,
                            title=f"Important task without deadline: {task.description}",
                            description=f"High-priority task '{task.description}' has no deadline set.",
                            evidence=f"Task '{task.description}' is HIGH priority with no deadline.",
                    confidence=0.7,
                    category=InsightCategory.PRIORITY_INTELLIGENCE.value,
                    severity=InsightSeverity.MEDIUM.value,
                    status=InsightStatus.DETECTED.value,
                    dedup_key=f"task_no_deadline:{task.task_id}",
                    expires_at=now_ts + 30 * 86400,
                    recommended_action=f"Set deadline for: {task.description}",
                    facts=[f"Task '{task.description}' has no deadline"],
                    recommendations=[f"Assign a deadline to {task.description}"],
                ))

        return insights

    def _detect_commitment_intelligence(
        self,
        owner_id: str,
        ctx: PersonalContext,
        now_ts: float,
    ) -> List[ProactiveInsight]:
        """Category E: Commitment intelligence — conflicting, overdue, unconfirmed."""
        insights: List[ProactiveInsight] = []

        # Check for potentially conflicting commitments (same day deadlines)
        owner_tasks = [t for t in ctx.active_tasks if t.source == TaskSource.OWNER_ASSIGNED.value]
        deadlines_today: Dict[str, List[str]] = {}  # date -> [task descriptions]

        for t in owner_tasks:
            if not t.deadline:
                continue
            days = _days_until_deadline(t.deadline)
            if days is not None and days == 0:
                deadlines_today.setdefault(t.deadline, []).append(t.description)

        for date_str, tasks in deadlines_today.items():
            if len(tasks) > 1:
                insights.append(ProactiveInsight(
                    insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                    owner_id=owner_id,
                    insight_type=InsightType.COMMITMENT_CONFLICT,
                    title=f"Conflicting commitments on {date_str}",
                    description=f"{len(tasks)} owner-assigned commitments due on {date_str}: {', '.join(tasks[:3])}.",
                    evidence=f"Multiple owner-assigned tasks share deadline {date_str}.",
                    confidence=0.9,
                    category=InsightCategory.COMMITMENT_INTELLIGENCE.value,
                    severity=InsightSeverity.HIGH.value,
                    status=InsightStatus.DETECTED.value,
                    dedup_key=f"commitment_conflict:{date_str}",
                    expires_at=now_ts + 7 * 86400,
                    recommended_action=f"Review and reschedule commitments for {date_str}",
                    facts=[f"{len(tasks)} commitments due {date_str}"],
                    recommendations=[f"Reschedule or delegate some commitments for {date_str}"],
                ))

        # Overdue commitments (owner-assigned, active, past deadline)
        for t in owner_tasks:
            if not t.deadline:
                continue
            days = _days_until_deadline(t.deadline)
            if days is not None and days < 0:
                insights.append(ProactiveInsight(
                    insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                    owner_id=owner_id,
                    insight_type=InsightType.COMMITMENT_CONFLICT,
                    title=f"Overdue commitment: {t.description}",
                    description=f"Owner-assigned commitment '{t.description}' was due on {t.deadline} ({abs(days)} day(s) ago).",
                    evidence=f"Owner-assigned task '{t.description}' deadline {t.deadline} has passed.",
                    confidence=0.95,
                    category=InsightCategory.COMMITMENT_INTELLIGENCE.value,
                    severity=InsightSeverity.HIGH.value,
                    status=InsightStatus.DETECTED.value,
                    dedup_key=f"commitment_overdue:{t.task_id}",
                    expires_at=now_ts + 14 * 86400,
                    recommended_action=f"Address overdue commitment: {t.description}",
                    facts=[f"Commitment '{t.description}' overdue by {abs(days)} day(s)"],
                    recommendations=[f"Complete or renegotiate {t.description}"],
                ))

        # Unconfirmed commitments requiring clarification
        for t in ctx.active_tasks:
            if t.source == TaskSource.INFERRED.value and not t.owner_confirmed:
                insights.append(ProactiveInsight(
                    insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                    owner_id=owner_id,
                    insight_type=InsightType.COMMITMENT_CONFLICT,
                    title=f"Unconfirmed commitment: {t.description}",
                    description=f"Inferred task '{t.description}' has not been confirmed by the owner.",
                    evidence=f"Task '{t.description}' was inferred (source={t.source.value}) and owner_confirmed=False.",
                    confidence=0.6,
                    category=InsightCategory.COMMITMENT_INTELLIGENCE.value,
                    severity=InsightSeverity.LOW.value,
                    status=InsightStatus.DETECTED.value,
                    dedup_key=f"commitment_unconfirmed:{t.task_id}",
                    expires_at=now_ts + 30 * 86400,
                    recommended_action=f"Confirm or reject: {t.description}",
                    facts=[f"Task '{t.description}' is inferred, not owner-confirmed"],
                    recommendations=[f"Explicitly confirm or reject {t.description}"],
                ))

        return insights

    def _detect_execution_intelligence(
        self,
        owner_id: str,
        ctx: PersonalContext,
        now_ts: float,
    ) -> List[ProactiveInsight]:
        """Category F: Execution intelligence — approved plans awaiting action, failed verification, partial completion."""
        insights: List[ProactiveInsight] = []

        # Import execution engine to check plan statuses
        try:
            from core.v15.execution_engine import get_execution_engine
            exec_engine = get_execution_engine()
            plans = exec_engine.list_plans(owner_id)

            # Approved plans not yet executed
            for plan in plans:
                if plan.status.value == "APPROVED":
                    insights.append(ProactiveInsight(
                        insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                        owner_id=owner_id,
                        insight_type=InsightType.PRIORITY_REVIEW,
                        title=f"Approved plan awaiting execution: {plan.objective}",
                        description=f"Plan '{plan.objective}' ({len(plan.actions)} action(s)) is approved but not yet executed.",
                        evidence=f"Plan {plan.plan_id} status is APPROVED with no execution_id.",
                    confidence=0.9,
                    category=InsightCategory.EXECUTION_INTELLIGENCE.value,
                    severity=InsightSeverity.MEDIUM.value,
                    status=InsightStatus.DETECTED.value,
                    dedup_key=f"plan_approved:{plan.plan_id}",
                    expires_at=now_ts + 7 * 86400,
                    recommended_action=f"Execute approved plan: {plan.objective}",
                    facts=[f"Plan '{plan.objective}' is approved but not executed"],
                    recommendations=[f"Execute plan {plan.plan_id}"],
                ))

                # Failed execution
                if plan.status.value == "FAILED":
                    insights.append(ProactiveInsight(
                        insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                        owner_id=owner_id,
                        insight_type=InsightType.TASK_BLOCKED,
                        title=f"Execution failed: {plan.objective}",
                        description=f"Plan '{plan.objective}' execution failed. Review verification results before retrying.",
                        evidence=f"Plan {plan.plan_id} status is FAILED.",
                    confidence=0.95,
                    category=InsightCategory.EXECUTION_INTELLIGENCE.value,
                    severity=InsightSeverity.HIGH.value,
                    status=InsightStatus.DETECTED.value,
                    dedup_key=f"plan_failed:{plan.plan_id}",
                    expires_at=now_ts + 14 * 86400,
                    recommended_action=f"Review and address failed plan: {plan.objective}",
                    facts=[f"Plan '{plan.objective}' execution failed"],
                    recommendations=[f"Investigate failure and consider re-planning {plan.objective}"],
                ))

                # Partially completed
                if plan.status.value == "PARTIAL":
                    insights.append(ProactiveInsight(
                        insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                        owner_id=owner_id,
                        insight_type=InsightType.TASK_BLOCKED,
                        title=f"Partially completed plan: {plan.objective}",
                        description=f"Plan '{plan.objective}' is partially completed — some actions succeeded, others failed or blocked.",
                        evidence=f"Plan {plan.plan_id} status is PARTIAL.",
                    confidence=0.9,
                    category=InsightCategory.EXECUTION_INTELLIGENCE.value,
                    severity=InsightSeverity.MEDIUM.value,
                    status=InsightStatus.DETECTED.value,
                    dedup_key=f"plan_partial:{plan.plan_id}",
                    expires_at=now_ts + 14 * 86400,
                    recommended_action=f"Review remaining actions for: {plan.objective}",
                    facts=[f"Plan '{plan.objective}' is partially completed"],
                    recommendations=[f"Complete remaining actions in plan {plan.plan_id}"],
                ))

        except Exception:
            # Execution engine may not be available; skip execution insights
            pass

        return insights

    # -- V18.3.0: Goal-Specific Proactive Detection ---------------------------

    def _detect_goal_milestone_risk(
        self,
        owner_id: str,
        ctx: PersonalContext,
        now_ts: float,
    ) -> List[ProactiveInsight]:
        """Category G: Goal milestone risk — upcoming milestone deadlines, stalled milestones."""
        insights: List[ProactiveInsight] = []
        
        # Check goal milestones for each active goal
        for goal in ctx.active_goals:
            if not goal.confirmed:
                continue
            
            # Check goal decomposition for milestones
            decomp_raw = self.store.get_goal_decomposition_by_goal(owner_id, goal.goal_id)
            if not decomp_raw:
                continue
            
            from core.v15.models import GoalDecomposition, GoalMilestone, MilestoneStatus
            decomp = GoalDecomposition.from_dict(decomp_raw)
            
            for ms in decomp.milestones:
                # Milestone deadline approaching
                if ms.target_date:
                    try:
                        ts = _parse_iso_date(ms.target_date)
                        if ts:
                            days = _days_until(ts)
                            if days is not None and 0 <= days <= 7:
                                if ms.status != MilestoneStatus.COMPLETED.value:
                                    insights.append(ProactiveInsight(
                                        insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                                        owner_id=owner_id,
                                        insight_type=InsightType.DEADLINE_APPROACHING,
                                        title=f"Milestone deadline approaching: {ms.title}",
                                        description=f"Milestone '{ms.title}' for goal '{goal.title}' is due on {ms.target_date} ({days} day(s) away).",
                                        evidence=f"Milestone '{ms.title}' for goal '{goal.title}' has target date {ms.target_date}.",
                                        confidence=0.9,
                                        category=InsightCategory.GOAL_HEALTH.value,
                                        severity=InsightSeverity.HIGH.value if days <= 2 else InsightSeverity.MEDIUM.value,
                                        status=InsightStatus.DETECTED.value,
                                        dedup_key=f"milestone_deadline:{ms.milestone_id}",
                                        expires_at=now_ts + 14 * 86400,
                                        recommended_action=f"Complete milestone: {ms.title}",
                                        facts=[f"Milestone '{ms.title}' due in {days} day(s)"],
                                        recommendations=[f"Complete milestone '{ms.title}' before {ms.target_date}"],
                                    ))
                    except Exception:
                        pass
                
                # Stalled milestone (IN_PROGRESS for too long)
                if ms.status == MilestoneStatus.IN_PROGRESS.value:
                    # Check if milestone has been in progress for more than 7 days
                    if ms.updated_at and (now_ts - ms.updated_at) > 7 * 86400:
                        insights.append(ProactiveInsight(
                            insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                            owner_id=owner_id,
                            insight_type=InsightType.TASK_BLOCKED,
                            title=f"Milestone stalled: {ms.title}",
                            description=f"Milestone '{ms.title}' for goal '{goal.title}' has been in progress for more than 7 days.",
                            evidence=f"Milestone '{ms.title}' status is IN_PROGRESS with no recent update.",
                            confidence=0.75,
                            category=InsightCategory.GOAL_HEALTH.value,
                            severity=InsightSeverity.MEDIUM.value,
                            status=InsightStatus.DETECTED.value,
                            dedup_key=f"milestone_stalled:{ms.milestone_id}",
                            expires_at=now_ts + 30 * 86400,
                            recommended_action=f"Check progress on milestone: {ms.title}",
                            facts=[f"Milestone '{ms.title}' in progress for >7 days"],
                            recommendations=[f"Review progress on {ms.title}"],
                        ))

    def _detect_goal_decomposition_gaps(
        self,
        owner_id: str,
        ctx: PersonalContext,
        now_ts: float,
    ) -> List[ProactiveInsight]:
        """Category H: Goal decomposition gaps — active goals without decompositions."""
        insights: List[ProactiveInsight] = []
        
        for goal in ctx.active_goals:
            if not goal.confirmed:
                continue
            
            # Check if goal has a decomposition
            decomp_raw = self.store.get_goal_decomposition_by_goal(owner_id, goal.goal_id)
            if not decomp_raw:
                # Goal has no decomposition
                if goal.target_date:
                    days = _days_until_deadline(goal.target_date)
                    if days is not None and days <= 14:
                        insights.append(ProactiveInsight(
                            insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                            owner_id=owner_id,
                            insight_type=InsightType.GOAL_NO_NEXT_ACTION,
                            title=f"Goal needs decomposition: {goal.title}",
                            description=f"Goal '{goal.title}' has no milestone decomposition but target date is in {days} day(s).",
                            evidence=f"Active goal '{goal.title}' with target date {goal.target_date} has no milestone decomposition.",
                            confidence=0.8,
                            category=InsightCategory.GOAL_HEALTH.value,
                            severity=InsightSeverity.HIGH.value if days <= 7 else InsightSeverity.MEDIUM.value,
                            status=InsightStatus.DETECTED.value,
                            dedup_key=f"goal_no_decomp:{goal.goal_id}",
                            expires_at=now_ts + 30 * 86400,
                            recommended_action=f"Decompose goal '{goal.title}' into milestones",
                            facts=[f"Goal '{goal.title}' has no milestone decomposition"],
                            recommendations=[f"Create milestones for goal '{goal.title}'"],
                        ))
                elif goal.progress == 0.0 and goal.priority in (ItemPriority.HIGH, ItemPriority.CRITICAL):
                    insights.append(ProactiveInsight(
                        insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                        owner_id=owner_id,
                        insight_type=InsightType.GOAL_NO_NEXT_ACTION,
                        title=f"High-priority goal needs decomposition: {goal.title}",
                        description=f"High-priority goal '{goal.title}' ({goal.priority.value}) has no milestone decomposition.",
                        evidence=f"Goal '{goal.title}' is {goal.priority.value} priority with 0% progress and no decomposition.",
                        confidence=0.75,
                        category=InsightCategory.GOAL_HEALTH.value,
                        severity=InsightSeverity.MEDIUM.value,
                        status=InsightStatus.DETECTED.value,
                        dedup_key=f"goal_no_decomp:{goal.goal_id}",
                        expires_at=now_ts + 30 * 86400,
                        recommended_action=f"Decompose goal '{goal.title}' into milestones",
                        facts=[f"Goal '{goal.title}' is {goal.priority.value} priority with no decomposition"],
                        recommendations=[f"Decompose '{goal.title}' into milestones"],
                    ))

    def _detect_goal_outcome_risk(
        self,
        owner_id: str,
        ctx: PersonalContext,
        now_ts: float,
    ) -> List[ProactiveInsight]:
        """Category I: Goal outcome risk — goals with execution but no verified outcomes."""
        insights: List[ProactiveInsight] = []
        
        # Get execution records for goals
        records = self.store.list_execution_records(owner_id)
        
        for goal in ctx.active_goals:
            if not goal.confirmed:
                continue
            
            # Find execution records for this goal
            goal_records = [
                r for r in records 
                if r.get("task_id") == goal.goal_id or r.get("plan_id") == goal.goal_id
            ]
            
            if not goal_records:
                continue
            
            # Check for executions without verification
            executed_unverified = [
                r for r in goal_records 
                if r.get("status") in ("COMPLETED", "PARTIAL") and r.get("verification") != "VERIFIED"
            ]
            
            if executed_unverified:
                insights.append(ProactiveInsight(
                    insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                    owner_id=owner_id,
                    insight_type=InsightType.PRIORITY_REVIEW,
                    title=f"Goal executions lack verification: {goal.title}",
                    description=f"Goal '{goal.title}' has {len(executed_unverified)} completed execution(s) without independent verification.",
                    evidence=f"Goal '{goal.title}' has {len(executed_unverified)} execution(s) without verification.",
                    confidence=0.85,
                    category=InsightCategory.GOAL_HEALTH.value,
                    severity=InsightSeverity.MEDIUM.value,
                    status=InsightStatus.DETECTED.value,
                    dedup_key=f"goal_unverified_exec:{goal.goal_id}",
                    expires_at=now_ts + 30 * 86400,
                    recommended_action=f"Verify outcomes for goal: {goal.title}",
                    facts=[f"Goal '{goal.title}' has {len(executed_unverified)} unverified executions"],
                    recommendations=[f"Run verification on completed executions for '{goal.title}'"],
                ))
            
            # Check for goal with high execution count but low progress
            if len(goal_records) > 3 and goal.progress < 0.3:
                insights.append(ProactiveInsight(
                    insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                    owner_id=owner_id,
                    insight_type=InsightType.PRIORITY_REVIEW,
                    title=f"High effort, low progress: {goal.title}",
                    description=f"Goal '{goal.title}' has {len(goal_records)} executions but only {int(goal.progress * 100)}% progress.",
                    evidence=f"Goal '{goal.title}' has {len(goal_records)} execution records but only {int(goal.progress * 100)}% progress.",
                    confidence=0.8,
                    category=InsightCategory.GOAL_HEALTH.value,
                    severity=InsightSeverity.HIGH.value,
                    status=InsightStatus.DETECTED.value,
                    dedup_key=f"goal_low_progress_high_effort:{goal.goal_id}",
                    expires_at=now_ts + 30 * 86400,
                    recommended_action=f"Review if executions are advancing goal: {goal.title}",
                    facts=[f"Goal '{goal.title}': {len(goal_records)} executions, {int(goal.progress * 100)}% progress"],
                    recommendations=[f"Review if work on '{goal.title}' is effectively advancing the goal"],
                ))

    # -- Deduplication -------------------------------------------------------

    def _deduplicate_insights(
        self,
        insights: List[ProactiveInsight],
    ) -> List[ProactiveInsight]:
        """Deduplicate insights by dedup_key. Keeps the highest-confidence variant."""
        seen: Dict[str, ProactiveInsight] = {}
        for ins in insights:
            key = ins.dedup_key or ins.title
            if key not in seen:
                seen[key] = ins
            else:
                existing = seen[key]
                if ins.confidence > existing.confidence:
                    seen[key] = ins
        return list(seen.values())

    # -- Prioritization -------------------------------------------------------

    def _prioritize_insights(
        self,
        insights: List[ProactiveInsight],
    ) -> List[ProactiveInsight]:
        """Prioritize insights by severity, deadline proximity, confidence, and relevance."""
        severity_order = {
            InsightSeverity.CRITICAL.value: 0,
            InsightSeverity.HIGH.value: 1,
            InsightSeverity.MEDIUM.value: 2,
            InsightSeverity.LOW.value: 3,
        }

        def sort_key(ins: ProactiveInsight) -> tuple:
            sev = severity_order.get(ins.severity or InsightSeverity.MEDIUM.value, 2)
            # Earlier deadlines first (negative days_until means overdue = most urgent)
            days_until = 9999
            if ins.expires_at is not None:
                days_until = int((ins.expires_at - _now()) // 86400)
            return (sev, days_until, -ins.confidence)

        return sorted(insights, key=sort_key)

    # -- Lifecycle Operations ------------------------------------------------

    def get_insights(
        self,
        owner_id: str,
        status_filter: Optional[str] = None,
        category_filter: Optional[str] = None,
        limit: int = 50,
    ) -> List[ProactiveInsight]:
        """Get insights for an owner with optional filtering."""
        all_insights = []
        for ins_raw in self.store.list_insights(owner_id):
            ins = ProactiveInsight.from_dict(ins_raw)
            if ins.dismissed:
                continue
            if ins.expires_at is not None and _now() > ins.expires_at:
                continue
            if status_filter and ins.status != status_filter:
                continue
            if category_filter and ins.category != category_filter:
                continue
            all_insights.append(ins)

        return self._prioritize_insights(all_insights)[:limit]

    def acknowledge_insight(self, owner_id: str, insight_id: str) -> bool:
        """Acknowledge an insight (owner has seen it)."""
        ins_raw = self.store.get_insight(owner_id, insight_id)
        if not ins_raw:
            return False
        ins = ProactiveInsight.from_dict(ins_raw)
        ins.acknowledged = True
        ins.status = InsightStatus.ACKNOWLEDGED.value
        self.store.set_insight(owner_id, ins.to_dict())
        return True

    def dismiss_insight(self, owner_id: str, insight_id: str) -> bool:
        """Dismiss an insight (won't reappear unchanged)."""
        ins_raw = self.store.get_insight(owner_id, insight_id)
        if not ins_raw:
            return False
        ins = ProactiveInsight.from_dict(ins_raw)
        ins.dismissed = True
        ins.status = InsightStatus.DISMISSED.value
        # Set cooldown so it doesn't immediately reappear
        ins.cooldown_until = _now() + 7 * 86400  # 7 days
        self.store.set_insight(owner_id, ins.to_dict())
        return True

    def resolve_insight(self, owner_id: str, insight_id: str) -> bool:
        """Mark an insight as resolved (underlying condition addressed)."""
        ins_raw = self.store.get_insight(owner_id, insight_id)
        if not ins_raw:
            return False
        ins = ProactiveInsight.from_dict(ins_raw)
        ins.resolved = True
        ins.status = InsightStatus.RESOLVED.value
        self.store.set_insight(owner_id, ins.to_dict())
        return True

    def expire_insights(self, owner_id: str) -> int:
        """Expire insights past their expiration time. Returns count expired."""
        count = 0
        now_ts = _now()
        for ins_raw in self.store.list_insights(owner_id):
            ins = ProactiveInsight.from_dict(ins_raw)
            if ins.expires_at is not None and now_ts > ins.expires_at and ins.status != InsightStatus.EXPIRED.value:
                ins.status = InsightStatus.EXPIRED.value
                self.store.set_insight(owner_id, ins.to_dict())
                count += 1
        return count

    # -- Briefings -----------------------------------------------------------

    def get_daily_briefing(self, owner_id: str) -> DailyBriefing:
        """Generate a daily proactive briefing."""
        from datetime import datetime, timezone
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        insights = self.generate_insights(owner_id)

        # Top priorities (high severity, not dismissed)
        top_priorities = []
        for ins in insights[:5]:
            if ins.severity in (InsightSeverity.CRITICAL.value, InsightSeverity.HIGH.value):
                top_priorities.append({
                    "title": ins.title,
                    "description": ins.description,
                    "severity": ins.severity,
                    "recommended_action": ins.recommended_action,
                })

        # Upcoming deadlines
        upcoming_deadlines = []
        for ins in insights:
            if ins.category == InsightCategory.DEADLINE_AWARENESS.value:
                upcoming_deadlines.append({
                    "title": ins.title,
                    "description": ins.description,
                    "severity": ins.severity,
                    "evidence": ins.evidence,
                })

        # Important blockers
        important_blockers = []
        for ins in insights:
            if ins.insight_type == InsightType.TASK_BLOCKED.value:
                important_blockers.append({
                    "title": ins.title,
                    "description": ins.description,
                    "evidence": ins.evidence,
                    "recommended_action": ins.recommended_action,
                })

        # Project changes (stale projects)
        project_changes = []
        for ins in insights:
            if ins.category == InsightCategory.PROJECT_HEALTH.value:
                project_changes.append({
                    "title": ins.title,
                    "description": ins.description,
                    "evidence": ins.evidence,
                })

        # Recommended actions
        recommended_actions = []
        for ins in insights:
            if ins.recommended_action:
                recommended_actions.append({
                    "action": ins.recommended_action,
                    "insight_title": ins.title,
                    "severity": ins.severity,
                })

        briefing = DailyBriefing(
            owner_id=owner_id,
            date=today,
            top_priorities=top_priorities,
            upcoming_deadlines=upcoming_deadlines[:5],
            important_blockers=important_blockers[:5],
            project_changes=project_changes[:5],
            recommended_actions=recommended_actions[:5],
            insights=[ins.to_dict() for ins in insights[:10]],
        )
        # Persist to store
        self.store.set_daily_briefing(owner_id, briefing.to_dict())
        return briefing

    def get_weekly_briefing(self, owner_id: str) -> WeeklyBriefing:
        """Generate a weekly proactive briefing."""
        import time as _time
        now_ts = _now()
        now_local = _time.localtime(now_ts)
        weekday = now_local.tm_wday  # Monday=0
        monday_ts = now_ts - weekday * 86400
        week_start = _time.strftime("%Y-%m-%d", _time.localtime(monday_ts))
        end_ts = monday_ts + 6 * 86400
        week_end = _time.strftime("%Y-%m-%d", _time.localtime(end_ts))

        insights = self.generate_insights(owner_id)

        # Goal progress
        goal_progress = []
        for ins in insights:
            if ins.category == InsightCategory.GOAL_HEALTH.value:
                goal_progress.append({
                    "title": ins.title,
                    "description": ins.description,
                    "confidence": ins.confidence,
                    "evidence": ins.evidence,
                })

        # Project health
        project_health = []
        for ins in insights:
            if ins.category == InsightCategory.PROJECT_HEALTH.value:
                project_health.append({
                    "title": ins.title,
                    "description": ins.description,
                    "severity": ins.severity,
                    "evidence": ins.evidence,
                })

        # Completed commitments
        completed_commitments = []
        for ins in insights:
            if ins.status == InsightStatus.RESOLVED.value:
                completed_commitments.append({
                    "title": ins.title,
                    "description": ins.description,
                })

        # Overdue work
        overdue_work = []
        for ins in insights:
            if ins.severity == InsightSeverity.HIGH.value and ins.category == InsightCategory.DEADLINE_AWARENESS.value:
                overdue_work.append({
                    "title": ins.title,
                    "description": ins.description,
                    "evidence": ins.evidence,
                })

        # Upcoming milestones
        upcoming_milestones = []
        for ins in insights:
            if ins.insight_type == InsightType.DEADLINE_APPROACHING.value:
                upcoming_milestones.append({
                    "title": ins.title,
                    "description": ins.description,
                    "severity": ins.severity,
                })

        # Suggested adjustments
        suggested_adjustments = []
        for ins in insights:
            if ins.category == InsightCategory.PRIORITY_INTELLIGENCE.value:
                suggested_adjustments.append({
                    "title": ins.title,
                    "description": ins.description,
                    "recommended_action": ins.recommended_action,
                })

        briefing = WeeklyBriefing(
            owner_id=owner_id,
            week_start=week_start,
            week_end=week_end,
            goal_progress=goal_progress[:10],
            project_health=project_health[:10],
            completed_commitments=completed_commitments[:10],
            overdue_work=overdue_work[:10],
            upcoming_milestones=upcoming_milestones[:10],
            suggested_adjustments=suggested_adjustments[:10],
            insights=[ins.to_dict() for ins in insights[:15]],
        )
        # Persist to store
        self.store.set_weekly_briefing(owner_id, briefing.to_dict())
        return briefing