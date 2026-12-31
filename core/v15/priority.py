"""
DOOM V15.1/V18.3.0 — Planning & Priority Intelligence: priority engine.

Explainable, deterministic priority calculation for tasks, goals, and projects.

Design principles:
- Deterministic scoring (no LLM-invented priorities).
- Every generated priority explains its reasoning.
- Owner's explicit priority is never overwritten.
- Separation: owner-confirmed priority / calculated priority / suggested priority / unknown priority.
- All reads are owner-scoped.

V18.3.0 extensions:
- Goal decomposition awareness (milestones, next actions)
- Blocker-aware prioritization
- Goal decomposition progress integration
- Milestone deadline awareness
- Next actionable step urgency
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from core.v15.intelligence import PersonalIntelligenceEngine
from core.v15.models import (
    PersonalGoal, PersonalProject, PersonalTask,
    ItemPriority, ItemStatus, TaskSource,
)
from core.v15.store import personal_store


# ---------------------------------------------------------------------------
# Weights (deterministic, sum to 100)
# ---------------------------------------------------------------------------

_OWNER_PRIORITY_WEIGHT = 35      # Owner's explicit priority dominates
_DEADLINE_WEIGHT = 20            # Deadline proximity / overdue
_PROJECT_IMPORTANCE_WEIGHT = 12  # Linked project's priority
_GOAL_IMPORTANCE_WEIGHT = 10     # Linked goal's priority
_DEPENDENCY_WEIGHT = 7           # Blocks others / is blocked
_EFFORT_WEIGHT = 3               # Estimated effort (shorter = slight boost)

# V18.3.0: Goal-oriented weights
_GOAL_DECOMPOSITION_WEIGHT = 5   # Goal decomposition progress
_BLOCKER_WEIGHT = 5              # Blocker severity
_MILESTONE_DEADLINE_WEIGHT = 3   # Milestone deadline awareness
_NEXT_ACTION_WEIGHT = 3          # Next actionable step urgency


def _priority_score(p: ItemPriority) -> int:
    """Convert ItemPriority to a 0-100 score."""
    return {
        ItemPriority.CRITICAL: 100,
        ItemPriority.HIGH: 75,
        ItemPriority.MEDIUM: 50,
        ItemPriority.LOW: 25,
    }.get(p, 50)


def _score_to_priority(score: int) -> ItemPriority:
    """Convert a 0-100 score back to ItemPriority."""
    if score >= 85:
        return ItemPriority.CRITICAL
    if score >= 65:
        return ItemPriority.HIGH
    if score >= 35:
        return ItemPriority.MEDIUM
    return ItemPriority.LOW


def _days_until_deadline(deadline: Optional[str]) -> Optional[int]:
    if not deadline:
        return None
    try:
        ts = time.mktime(time.strptime(deadline[:10], "%Y-%m-%d"))
        return int((ts - time.time()) // 86400)
    except (ValueError, TypeError):
        return None


@dataclass
class PriorityFactor:
    """A single factor contributing to a calculated priority."""
    name: str
    weight: int
    score: int  # 0-100
    contribution: int  # weight * score / 100
    reason: str


@dataclass
class PriorityCalculation:
    """Result of a priority calculation for one item."""
    item_id: str
    item_kind: str  # "task", "goal", "project"
    title: str
    owner_priority: Optional[ItemPriority]  # what the owner explicitly set
    calculated_priority: ItemPriority  # what the formula produces
    suggested_priority: ItemPriority  # recommended (respects owner priority if set)
    total_score: int  # 0-100
    factors: List[PriorityFactor] = field(default_factory=list)
    explanation: str = ""  # human-readable reasoning
    data_quality: str = "complete"  # "complete" / "partial" / "unknown"
    owner_confirmed: bool = False  # whether owner explicitly confirmed priority


class PriorityEngine:
    """
    Explainable, deterministic priority calculation.

    Never modifies stored data. Returns calculations only.
    """

    def __init__(self, store=None) -> None:
        self.store = store or personal_store

    # -- public API ---------------------------------------------------------

    def calculate_task_priority(self, owner_id: str, task_id: str) -> Optional[PriorityCalculation]:
        """Calculate the priority of a single task with full explanation."""
        task_raw = self.store.get_task(owner_id, task_id)
        if not task_raw:
            return None
        task = PersonalTask.from_dict(task_raw)

        # Load linked project and goal for context
        project = None
        if task.project_id:
            p_raw = self.store.get_project(owner_id, task.project_id)
            if p_raw:
                project = PersonalProject.from_dict(p_raw)
        goal = None
        if task.goal_id:
            g_raw = self.store.get_goal(owner_id, task.goal_id)
            if g_raw:
                goal = PersonalGoal.from_dict(g_raw)

        return self._build_task_calculation(owner_id, task, project, goal)

    def calculate_all_task_priorities(self, owner_id: str) -> List[PriorityCalculation]:
        """Calculate priorities for all active tasks of an owner."""
        calcs: List[PriorityCalculation] = []
        for t_raw in self.store.list_tasks(owner_id):
            task = PersonalTask.from_dict(t_raw)
            if task.status != ItemStatus.ACTIVE:
                continue
            calc = self.calculate_task_priority(owner_id, task.task_id)
            if calc:
                calcs.append(calc)
        calcs.sort(key=lambda c: -c.total_score)
        return calcs

    def calculate_goal_priority(self, owner_id: str, goal_id: str) -> Optional[PriorityCalculation]:
        """Calculate the priority of a single goal."""
        goal_raw = self.store.get_goal(owner_id, goal_id)
        if not goal_raw:
            return None
        goal = PersonalGoal.from_dict(goal_raw)
        return self._build_goal_calculation(owner_id, goal)

    def calculate_project_priority(self, owner_id: str, project_id: str) -> Optional[PriorityCalculation]:
        """Calculate the priority of a single project."""
        proj_raw = self.store.get_project(owner_id, project_id)
        if not proj_raw:
            return None
        proj = PersonalProject.from_dict(proj_raw)
        return self._build_project_calculation(owner_id, proj)

    # -- V18.3.0: Goal-aware priority calculations -----------------------------

    def calculate_task_priority_v1830(
        self,
        owner_id: str,
        task_id: str,
        include_goal_context: bool = True,
    ) -> Optional[PriorityCalculation]:
        """
        Calculate task priority with V18.3.0 goal context awareness.

        Includes: goal decomposition progress, blockers, milestone deadlines,
        next actionable step urgency.
        """
        base_calc = self.calculate_task_priority(owner_id, task_id)
        if not base_calc or not include_goal_context:
            return base_calc

        # Get task to access goal context
        task_raw = self.store.get_task(owner_id, task_id)
        if not task_raw:
            return base_calc
        task = PersonalTask.from_dict(task_raw)

        if not task.goal_id:
            return base_calc

        goal_raw = self.store.get_goal(owner_id, task.goal_id)
        if not goal_raw:
            return base_calc
        goal = PersonalGoal.from_dict(goal_raw)

        # Get goal decomposition if exists
        decomp_raw = self.store.get_goal_decomposition_by_goal(owner_id, task.goal_id)
        decomposition = None
        if decomp_raw:
            from core.v15.models import GoalDecomposition
            decomposition = GoalDecomposition.from_dict(decomp_raw)

        # Get milestones for this goal
        milestones = self.store.list_milestones_for_goal(owner_id, task.goal_id)

        # Build enhanced calculation with goal context
        return self._build_task_calculation_v1830(task, goal, milestones, base_calc)

    def calculate_goal_priority_v1830(
        self,
        owner_id: str,
        goal_id: str,
    ) -> Optional[PriorityCalculation]:
        """
        Calculate goal priority with V18.3.0 decomposition awareness.

        Includes: decomposition progress, blockers, health score, milestone deadlines.
        """
        base_calc = self.calculate_goal_priority(owner_id, goal_id)
        if not base_calc:
            return None

        goal_raw = self.store.get_goal(owner_id, goal_id)
        if not goal_raw:
            return base_calc
        goal = PersonalGoal.from_dict(goal_raw)

        # Get milestones
        milestones = self.store.list_milestones_for_goal(owner_id, goal_id)

        # Get decomposition
        decomp_raw = self.store.get_goal_decomposition_by_goal(owner_id, goal_id)
        decomposition = None
        if decomp_raw:
            from core.v15.models import GoalDecomposition
            decomposition = GoalDecomposition.from_dict(decomp_raw)

        return self._build_goal_calculation_v1830(goal, milestones, decomposition, base_calc)

    # -- Internal V18.3.0 calculation builders ---------------------------------

    def _build_task_calculation_v1830(
        self,
        task: PersonalTask,
        goal: PersonalGoal,
        milestones: List[Dict[str, Any]],
        base_calc: PriorityCalculation,
    ) -> PriorityCalculation:
        """Enhance base task calculation with V18.3.0 goal context."""
        # Start with base factors
        factors = list(base_calc.factors)
        score = base_calc.total_score

        # V18.3.0: Goal decomposition progress factor
        if goal.sub_goal_ids:
            completed_subs = sum(1 for sg_id in goal.sub_goal_ids
                                if self.store.get_goal(task.owner_id, sg_id) and
                                self.store.get_goal(task.owner_id, sg_id).get("status") == "COMPLETED")
            total_subs = len(goal.sub_goal_ids)
            if total_subs > 0:
                decomp_progress = completed_subs / total_subs
                decomp_score = int((1.0 - decomp_progress) * 100)  # less progress = higher priority
                decomp_contrib = int(_GOAL_DECOMPOSITION_WEIGHT * decomp_score / 100)
                factors = list(base_calc.factors)
                factors.append(PriorityFactor(
                    name="Goal decomposition progress",
                    weight=_GOAL_DECOMPOSITION_WEIGHT,
                    score=decomp_score,
                    contribution=decomp_contrib,
                    reason=f"Goal has {completed_subs}/{len(goal.sub_goal_ids)} sub-goals completed.",
                ))
                score = sum(f.contribution for f in factors)

        # V18.3.0: Blocker factor
        if goal.blockers:
            blocker_count = len(goal.blockers)
            blocker_score = min(100, 50 + blocker_count * 10)
            blocker_contrib = int(_BLOCKER_WEIGHT * blocker_score / 100)
            factors = list(base_calc.factors)
            factors.append(PriorityFactor(
                name="Goal blockers",
                weight=_BLOCKER_WEIGHT,
                score=blocker_score,
                contribution=blocker_contrib,
                reason=f"Goal has {blocker_count} active blocker(s): {', '.join(goal.blockers[:3])}",
            ))
            score = sum(f.contribution for f in factors)

        # V18.3.0: Milestone deadline awareness
        upcoming_milestone_deadlines = []
        for ms in milestones:
            if ms.get("target_date"):
                days = _days_until_deadline(ms["target_date"])
                if days is not None and days <= 14:
                    upcoming_milestone_deadlines.append((ms["title"], days))

        if upcoming_milestone_deadlines:
            min_days = min(d for _, d in upcoming_milestone_deadlines)
            ms_deadline_score, ms_deadline_reason = self._deadline_score(min_days)
            ms_contrib = int(_MILESTONE_DEADLINE_WEIGHT * ms_deadline_score / 100)
            factors.append(PriorityFactor(
                name="Milestone deadline",
                weight=_MILESTONE_DEADLINE_WEIGHT,
                score=ms_deadline_score,
                contribution=ms_contrib,
                reason=f"Nearest milestone deadline: {min_days} day(s) ({upcoming_milestone_deadlines[0][0]})",
            ))
            score = sum(f.contribution for f in factors)

        # V18.3.0: Next actionable step urgency
        if goal.next_action and goal.next_action_due:
            days = _days_until_deadline(goal.next_action_due)
            if days is not None and days <= 7:
                na_score, na_reason = self._deadline_score(days)
                na_contrib = int(_NEXT_ACTION_WEIGHT * na_score / 100)
                factors.append(PriorityFactor(
                    name="Next action urgency",
                    weight=_NEXT_ACTION_WEIGHT,
                    score=na_score,
                    contribution=na_contrib,
                    reason=f"Next action '{goal.next_action}' due in {days} day(s).",
                ))
                score = sum(f.contribution for f in factors)

        calculated = _score_to_priority(score)
        suggested = base_calc.owner_priority if base_calc.owner_confirmed else calculated

        return PriorityCalculation(
            item_id=base_calc.item_id,
            item_kind=base_calc.item_kind,
            title=base_calc.title,
            owner_priority=base_calc.owner_priority,
            calculated_priority=calculated,
            suggested_priority=suggested,
            total_score=min(100, max(0, score)),
            factors=factors,
            explanation=self._build_explanation_v1830("task", base_calc.title, factors, calculated,
                                                      base_calc.owner_priority, base_calc.owner_confirmed,
                                                      goal_context=True),
            data_quality=base_calc.data_quality,
        )

    def _build_goal_calculation_v1830(
        self,
        goal: PersonalGoal,
        milestones: List[Dict[str, Any]],
        decomposition: Optional[Any],
        base_calc: PriorityCalculation,
    ) -> PriorityCalculation:
        """Enhance base goal calculation with V18.3.0 decomposition context."""
        factors = list(base_calc.factors)
        score = base_calc.total_score

        # V18.3.0: Decomposition progress factor
        if decomposition and decomposition.milestones:
            completed = sum(1 for m in decomposition.milestones
                          if m.status == "COMPLETED")
            total = len(decomposition.milestones)
            if total > 0:
                decomp_progress = completed / total
                # Less progress = higher priority (needs attention)
                decomp_score = int((1.0 - decomp_progress) * 100)
                decomp_contrib = int(_GOAL_DECOMPOSITION_WEIGHT * decomp_score / 100)
                factors.append(PriorityFactor(
                    name="Decomposition progress",
                    weight=_GOAL_DECOMPOSITION_WEIGHT,
                    score=decomp_score,
                    contribution=decomp_contrib,
                    reason=f"Goal decomposition: {completed}/{total} milestones completed ({int(decomp_progress * 100)}%).",
                ))
                score = sum(f.contribution for f in factors)

        # V18.3.0: Blocker factor
        if goal.blockers:
            blocker_count = len(goal.blockers)
            blocker_score = min(100, 60 + blocker_count * 10)
            blocker_contrib = int(_BLOCKER_WEIGHT * blocker_score / 100)
            factors.append(PriorityFactor(
                name="Active blockers",
                weight=_BLOCKER_WEIGHT,
                score=blocker_score,
                contribution=blocker_contrib,
                reason=f"Goal has {blocker_count} blocker(s): {', '.join(goal.blockers[:3])}",
            ))
            score = sum(f.contribution for f in factors)

        # V18.3.0: Health score factor (inverse - lower health = higher priority)
        if goal.health_score < 1.0:
            health_score = int((1.0 - goal.health_score) * 100)
            health_contrib = int(_GOAL_DECOMPOSITION_WEIGHT * health_score / 100)
            factors.append(PriorityFactor(
                name="Goal health",
                weight=_GOAL_DECOMPOSITION_WEIGHT,
                score=health_score,
                contribution=health_contrib,
                reason=f"Goal health score: {goal.health_score:.2f} (lower = needs attention).",
            ))
            score = sum(f.contribution for f in factors)

        # V18.3.0: Milestone deadline awareness
        upcoming_milestone_deadlines = []
        for ms in milestones:
            if ms.get("target_date"):
                days = _days_until_deadline(ms["target_date"])
                if days is not None and days <= 14:
                    upcoming_milestone_deadlines.append((ms["title"], days))

        if upcoming_milestone_deadlines:
            min_days = min(d for _, d in upcoming_milestone_deadlines)
            ms_deadline_score, ms_deadline_reason = self._deadline_score(min_days)
            ms_contrib = int(_MILESTONE_DEADLINE_WEIGHT * ms_deadline_score / 100)
            factors.append(PriorityFactor(
                name="Milestone deadline",
                weight=_MILESTONE_DEADLINE_WEIGHT,
                score=ms_deadline_score,
                contribution=ms_contrib,
                reason=f"Nearest milestone deadline: {min_days} day(s) ({upcoming_milestone_deadlines[0][0]})",
            ))
            score = sum(f.contribution for f in factors)

        # V18.3.0: Next actionable step urgency
        if goal.next_action and goal.next_action_due:
            days = _days_until_deadline(goal.next_action_due)
            if days is not None and days <= 7:
                na_score, na_reason = self._deadline_score(days)
                na_contrib = int(_NEXT_ACTION_WEIGHT * na_score / 100)
                factors.append(PriorityFactor(
                    name="Next action urgency",
                    weight=_NEXT_ACTION_WEIGHT,
                    score=na_score,
                    contribution=na_contrib,
                    reason=f"Next action '{goal.next_action}' due in {days} day(s).",
                ))
                score = sum(f.contribution for f in factors)

        calculated = _score_to_priority(score)
        suggested = goal.priority if goal.confirmed else calculated

        return PriorityCalculation(
            item_id=base_calc.item_id,
            item_kind=base_calc.item_kind,
            title=base_calc.title,
            owner_priority=base_calc.owner_priority,
            calculated_priority=calculated,
            suggested_priority=suggested,
            total_score=min(100, max(0, score)),
            factors=factors,
            explanation=self._build_explanation_v1830("goal", base_calc.title, factors, calculated,
                                                      goal.priority, goal.confirmed,
                                                      goal_context=True),
            data_quality=base_calc.data_quality,
            owner_confirmed=goal.confirmed,
        )

    def _build_explanation_v1830(
        self,
        kind: str,
        title: str,
        factors: List[PriorityFactor],
        calculated: ItemPriority,
        owner_priority: ItemPriority,
        owner_confirmed: bool,
        goal_context: bool = False,
    ) -> str:
        """Enhanced explanation builder with goal context."""
        lines: List[str] = []
        lines.append(f"{kind.title()}: {title}")
        lines.append(f"Calculated priority: {calculated.value.lower()} "
                     f"(score: {sum(f.contribution for f in factors)}/100).")
        if owner_confirmed:
            lines.append(f"Owner-confirmed priority: {owner_priority.value.lower()} "
                         f"(owner's explicit choice is respected).")
        else:
            lines.append(f"Suggested priority: {calculated.value.lower()} "
                         f"(not yet confirmed by the owner).")
        if goal_context:
            lines.append("Goal context: V18.3.0 decomposition/blocker/milestone factors applied.")
        lines.append("")
        lines.append("Reasoning:")
        for f in factors:
            if f.contribution > 0:
                lines.append(f"  • {f.name}: {f.reason}")
            else:
                lines.append(f"  • {f.name}: {f.reason} (no contribution).")
        return "\n".join(lines)

    # -- internal calculation builders --------------------------------------

    def _build_task_calculation(
        self,
        owner_id: str,
        task: PersonalTask,
        project: Optional[PersonalProject],
        goal: Optional[PersonalGoal],
    ) -> PriorityCalculation:
        factors: List[PriorityFactor] = []
        score = 0

        # 1. Owner's explicit priority (weight 40)
        owner_priority = task.priority
        owner_score = _priority_score(owner_priority)
        owner_contrib = int(_OWNER_PRIORITY_WEIGHT * owner_score / 100)
        score += owner_contrib
        factors.append(PriorityFactor(
            name="Owner's explicit priority",
            weight=_OWNER_PRIORITY_WEIGHT,
            score=owner_score,
            contribution=owner_contrib,
            reason=f"Task is explicitly set to {owner_priority.value.lower()} priority by the owner.",
        ))

        # 2. Deadline proximity / overdue (weight 25)
        days = _days_until_deadline(task.deadline)
        deadline_score, deadline_reason = self._deadline_score(days)
        deadline_contrib = int(_DEADLINE_WEIGHT * deadline_score / 100)
        score += deadline_contrib
        factors.append(PriorityFactor(
            name="Deadline proximity",
            weight=_DEADLINE_WEIGHT,
            score=deadline_score,
            contribution=deadline_contrib,
            reason=deadline_reason,
        ))

        # 3. Project importance (weight 15)
        if project:
            proj_score = _priority_score(project.priority)
            proj_contrib = int(_PROJECT_IMPORTANCE_WEIGHT * proj_score / 100)
            score += proj_contrib
            factors.append(PriorityFactor(
                name="Project importance",
                weight=_PROJECT_IMPORTANCE_WEIGHT,
                score=proj_score,
                contribution=proj_contrib,
                reason=f"Part of project '{project.name}' ({project.priority.value.lower()} priority).",
            ))
        else:
            factors.append(PriorityFactor(
                name="Project importance",
                weight=_PROJECT_IMPORTANCE_WEIGHT,
                score=0,
                contribution=0,
                reason="Not linked to a project.",
            ))

        # 4. Goal importance (weight 10)
        if goal:
            goal_score = _priority_score(goal.priority)
            goal_contrib = int(_GOAL_IMPORTANCE_WEIGHT * goal_score / 100)
            score += goal_contrib
            factors.append(PriorityFactor(
                name="Goal importance",
                weight=_GOAL_IMPORTANCE_WEIGHT,
                score=goal_score,
                contribution=goal_contrib,
                reason=f"Contributes to goal '{goal.title}' ({goal.priority.value.lower()} priority).",
            ))
        else:
            factors.append(PriorityFactor(
                name="Goal importance",
                weight=_GOAL_IMPORTANCE_WEIGHT,
                score=0,
                contribution=0,
                reason="Not linked to a goal.",
            ))

        # 5. Dependencies / blocked status (weight 7)
        dep_score, dep_reason = self._dependency_score(task, project)
        dep_contrib = int(_DEPENDENCY_WEIGHT * dep_score / 100)
        score += dep_contrib
        factors.append(PriorityFactor(
            name="Dependencies",
            weight=_DEPENDENCY_WEIGHT,
            score=dep_score,
            contribution=dep_contrib,
            reason=dep_reason,
        ))

        # 6. Estimated effort (weight 3)
        effort_score, effort_reason = self._effort_score(task)
        effort_contrib = int(_EFFORT_WEIGHT * effort_score / 100)
        score += effort_contrib
        factors.append(PriorityFactor(
            name="Estimated effort",
            weight=_EFFORT_WEIGHT,
            score=effort_score,
            contribution=effort_contrib,
            reason=effort_reason,
        ))

        calculated = _score_to_priority(score)
        # Suggested priority respects owner's explicit choice
        if task.owner_confirmed:
            suggested = owner_priority  # owner confirmed, keep it
        else:
            suggested = calculated

        data_quality = "complete" if task.deadline or project or goal else "partial"

        return PriorityCalculation(
            item_id=task.task_id,
            item_kind="task",
            title=task.description,
            owner_priority=owner_priority,
            calculated_priority=calculated,
            suggested_priority=suggested,
            total_score=min(100, max(0, score)),
            factors=factors,
            explanation=self._build_explanation("task", task.description, factors, calculated, owner_priority, task.owner_confirmed),
            data_quality=data_quality,
            owner_confirmed=task.owner_confirmed,
        )

    def _build_goal_calculation(
        self,
        owner_id: str,
        goal: PersonalGoal,
    ) -> PriorityCalculation:
        factors: List[PriorityFactor] = []
        score = 0

        owner_score = _priority_score(goal.priority)
        owner_contrib = int(_OWNER_PRIORITY_WEIGHT * owner_score / 100)
        score += owner_contrib
        factors.append(PriorityFactor(
            name="Owner's explicit priority",
            weight=_OWNER_PRIORITY_WEIGHT,
            score=owner_score,
            contribution=owner_contrib,
            reason=f"Goal is explicitly set to {goal.priority.value.lower()} priority by the owner.",
        ))

        days = _days_until_deadline(goal.target_date)
        deadline_score, deadline_reason = self._deadline_score(days)
        deadline_contrib = int(_DEADLINE_WEIGHT * deadline_score / 100)
        score += deadline_contrib
        factors.append(PriorityFactor(
            name="Target date proximity",
            weight=_DEADLINE_WEIGHT,
            score=deadline_score,
            contribution=deadline_contrib,
            reason=deadline_reason,
        ))

        # Progress factor: less progress = slightly higher priority
        progress_score = int((1.0 - goal.progress) * 100)
        progress_contrib = int(_PROJECT_IMPORTANCE_WEIGHT * progress_score / 100)
        score += progress_contrib
        factors.append(PriorityFactor(
            name="Remaining progress",
            weight=_PROJECT_IMPORTANCE_WEIGHT,
            score=progress_score,
            contribution=progress_contrib,
            reason=f"Goal is {int(goal.progress * 100)}% complete; {int((1.0 - goal.progress) * 100)}% remains.",
        ))

        calculated = _score_to_priority(score)
        suggested = goal.priority if goal.confirmed else calculated

        return PriorityCalculation(
            item_id=goal.goal_id,
            item_kind="goal",
            title=goal.title,
            owner_priority=goal.priority,
            calculated_priority=calculated,
            suggested_priority=suggested,
            total_score=min(100, max(0, score)),
            factors=factors,
            explanation=self._build_explanation("goal", goal.title, factors, calculated, goal.priority, goal.confirmed),
            data_quality="complete" if goal.target_date else "partial",
            owner_confirmed=goal.confirmed,
        )

    def _build_project_calculation(
        self,
        owner_id: str,
        project: PersonalProject,
    ) -> PriorityCalculation:
        factors: List[PriorityFactor] = []
        score = 0

        owner_score = _priority_score(project.priority)
        owner_contrib = int(_OWNER_PRIORITY_WEIGHT * owner_score / 100)
        score += owner_contrib
        factors.append(PriorityFactor(
            name="Owner's explicit priority",
            weight=_OWNER_PRIORITY_WEIGHT,
            score=owner_score,
            contribution=owner_contrib,
            reason=f"Project is explicitly set to {project.priority.value.lower()} priority by the owner.",
        ))

        # Activity factor: stale = lower priority
        activity_score = 50 if project.last_activity else 20
        activity_contrib = int(_DEADLINE_WEIGHT * activity_score / 100)
        score += activity_contrib
        factors.append(PriorityFactor(
            name="Recent activity",
            weight=_DEADLINE_WEIGHT,
            score=activity_score,
            contribution=activity_contrib,
            reason=f"Last activity: {project.last_activity or 'never recorded'}",
        ))

        calculated = _score_to_priority(score)
        suggested = project.priority if project.confirmed else calculated

        return PriorityCalculation(
            item_id=project.project_id,
            item_kind="project",
            title=project.name,
            owner_priority=project.priority,
            calculated_priority=calculated,
            suggested_priority=suggested,
            total_score=min(100, max(0, score)),
            factors=factors,
            explanation=self._build_explanation("project", project.name, factors, calculated, project.priority, project.confirmed),
            data_quality="partial",
            owner_confirmed=project.confirmed,
        )

    # -- factor calculators -------------------------------------------------

    @staticmethod
    def _deadline_score(days: Optional[int]) -> tuple[int, str]:
        """Return (0-100 score, reason) for deadline proximity."""
        if days is None:
            return 0, "No deadline set."
        if days < 0:
            return 100, f"Overdue by {abs(days)} day(s)."
        if days == 0:
            return 100, "Due today."
        if days <= 1:
            return 90, f"Due in {days} day(s)."
        if days <= 3:
            return 75, f"Due in {days} day(s)."
        if days <= 7:
            return 55, f"Due in {days} day(s)."
        if days <= 14:
            return 35, f"Due in {days} day(s)."
        if days <= 30:
            return 20, f"Due in {days} day(s)."
        return 5, f"Due in {days} day(s) (distant)."

    @staticmethod
    def _dependency_score(task: PersonalTask, project: Optional[PersonalProject]) -> tuple[int, str]:
        """Return (0-100 score, reason) for dependency/blocked status."""
        if task.dependencies:
            return 30, f"Has {len(task.dependencies)} dependency(ies); may be waiting on other work."
        # If project links to this task and task is a key dependency, slight boost
        if project and task.task_id in project.task_ids:
            return 60, "Part of an active project's task list."
        return 50, "No blocking dependencies."

    @staticmethod
    def _effort_score(task: PersonalTask) -> tuple[int, str]:
        """Return (0-100 score, reason) for estimated effort."""
        if task.estimated_duration_minutes is None:
            return 50, "Estimated effort not specified."
        if task.estimated_duration_minutes <= 30:
            return 80, "Quick task (under 30 minutes)."
        if task.estimated_duration_minutes <= 120:
            return 60, "Moderate task (30 minutes to 2 hours)."
        if task.estimated_duration_minutes <= 240:
            return 40, "Longer task (2 to 4 hours)."
        return 25, f"Large task ({task.estimated_duration_minutes} minutes estimated)."

    # -- explanation builder ------------------------------------------------

    @staticmethod
    def _build_explanation(
        kind: str,
        title: str,
        factors: List[PriorityFactor],
        calculated: ItemPriority,
        owner_priority: ItemPriority,
        owner_confirmed: bool,
    ) -> str:
        lines: List[str] = []
        lines.append(f"{kind.title()}: {title}")
        lines.append(f"Calculated priority: {calculated.value.lower()} "
                     f"(score: {sum(f.contribution for f in factors)}/100).")
        if owner_confirmed:
            lines.append(f"Owner-confirmed priority: {owner_priority.value.lower()} "
                         f"(owner's explicit choice is respected).")
        else:
            lines.append(f"Suggested priority: {calculated.value.lower()} "
                         f"(not yet confirmed by the owner).")
        lines.append("")
        lines.append("Reasoning:")
        for f in factors:
            if f.contribution > 0:
                lines.append(f"  • {f.name}: {f.reason}")
            else:
                lines.append(f"  • {f.name}: {f.reason} (no contribution).")
        return "\n".join(lines)
