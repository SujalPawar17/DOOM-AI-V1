"""
DOOM V15.1 — Planning & Priority Intelligence: goal progress.

Assesses goal progress using actual stored data. Distinguishes measured
progress from estimated progress. Never invents percentage completion.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from core.v15.intelligence import _days_until_deadline, _parse_iso_date
from core.v15.models import PersonalGoal, PersonalProject, PersonalTask, ItemStatus
from core.v15.store import personal_store


@dataclass
class GoalProgress:
    """Progress assessment for a single goal."""
    goal_id: str
    title: str
    status: str
    priority: str
    progress: float  # 0.0 to 1.0
    progress_source: str  # "measured" or "estimated"
    progress_evidence: str
    related_projects: List[Dict[str, Any]] = field(default_factory=list)
    related_tasks: List[Dict[str, Any]] = field(default_factory=list)
    completed_tasks: List[Dict[str, Any]] = field(default_factory=list)
    outstanding_tasks: List[Dict[str, Any]] = field(default_factory=list)
    blocked_tasks: List[Dict[str, Any]] = field(default_factory=list)
    blockers: List[str] = field(default_factory=list)
    next_actionable_step: Optional[str] = None
    last_confirmed_progress: Optional[str] = None
    target_date: Optional[str] = None
    days_until_target: Optional[int] = None
    is_on_track: bool = True
    confidence: str = "high"  # "high" / "medium" / "low"


class GoalProgressEngine:
    """
    Assesses goal progress using stored data only.

    Distinguishes measured progress (from completion_evidence, completed tasks)
    from estimated progress (stored progress field marked as "estimated").
    """

    def __init__(self, store=None) -> None:
        self.store = store or personal_store

    def assess_goal(self, owner_id: str, goal_id: str) -> Optional[GoalProgress]:
        """Assess progress for a single goal."""
        goal_raw = self.store.get_goal(owner_id, goal_id)
        if not goal_raw:
            return None
        goal = PersonalGoal.from_dict(goal_raw)

        # Load related projects
        related_projects: List[Dict[str, Any]] = []
        for pid in goal.related_project_ids:
            p_raw = self.store.get_project(owner_id, pid)
            if p_raw:
                related_projects.append({
                    "project_id": pid,
                    "name": p_raw.get("name", ""),
                    "status": p_raw.get("status", ""),
                })

        # Load related tasks
        related_tasks_raw: List[Dict[str, Any]] = []
        for tid in goal.related_task_ids:
            t_raw = self.store.get_task(owner_id, tid)
            if t_raw:
                related_tasks_raw.append(t_raw)

        completed_tasks: List[Dict[str, Any]] = []
        outstanding_tasks: List[Dict[str, Any]] = []
        blocked_tasks: List[Dict[str, Any]] = []
        blockers: List[str] = []

        # Build task lookup for dependency checking
        task_by_id: Dict[str, Dict[str, Any]] = {t.get("task_id", ""): t for t in related_tasks_raw}

        for t_raw in related_tasks_raw:
            task_info = {
                "task_id": t_raw.get("task_id", ""),
                "title": t_raw.get("description", ""),
                "status": t_raw.get("status", ""),
                "priority": t_raw.get("priority", ""),
                "deadline": t_raw.get("deadline"),
                "estimated_minutes": t_raw.get("estimated_duration_minutes"),
            }
            if t_raw.get("status") == ItemStatus.COMPLETED.value:
                completed_tasks.append(task_info)
            elif t_raw.get("status") == ItemStatus.ACTIVE.value:
                # Check if blocked by dependencies
                is_blocked = False
                block_reasons = []
                for dep_id in t_raw.get("dependencies", []):
                    dep = task_by_id.get(dep_id)
                    if dep is None:
                        is_blocked = True
                        block_reasons.append(f"Dependency '{dep_id}' not found")
                    elif dep.get("status") != ItemStatus.COMPLETED.value:
                        is_blocked = True
                        block_reasons.append(f"Dependency '{dep.get('description', dep_id)}' is {dep.get('status', 'unknown')}")
                if is_blocked:
                    blocked_tasks.append(task_info)
                    blockers.extend(block_reasons)
                else:
                    outstanding_tasks.append(task_info)

        # Determine next actionable step (first outstanding, unblocked task)
        next_actionable = None
        if outstanding_tasks:
            # Sort by deadline then priority
            def task_sort_key(t: Dict[str, Any]) -> tuple:
                days = _days_until_deadline(t.get("deadline"))
                days_key = days if days is not None else 9999
                prio_order = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
                prio = prio_order.get(t.get("priority", "MEDIUM"), 2)
                return (days_key, prio)
            outstanding_tasks.sort(key=task_sort_key)
            next_actionable = outstanding_tasks[0]["title"]

        # Determine progress source and confidence
        progress_source = goal.progress_source or "estimated"
        if progress_source == "measured" and goal.progress_evidence:
            confidence = "high"
        elif progress_source == "estimated":
            confidence = "medium"
        else:
            confidence = "low"

        # On-track assessment
        is_on_track = True
        if goal.target_date:
            days = _days_until_deadline(goal.target_date)
            if days is not None and days < 0:
                is_on_track = False  # target date passed
        if blocked_tasks and not completed_tasks:
            is_on_track = False  # blocked with no progress

        # Last confirmed progress
        last_confirmed = goal.progress_evidence if goal.progress_evidence else None

        return GoalProgress(
            goal_id=goal.goal_id,
            title=goal.title,
            status=goal.status.value,
            priority=goal.priority.value,
            progress=goal.progress,
            progress_source=progress_source,
            progress_evidence=goal.progress_evidence,
            related_projects=related_projects,
            related_tasks=[{
                "task_id": t.get("task_id", ""),
                "title": t.get("description", ""),
                "status": t.get("status", ""),
                "priority": t.get("priority", ""),
            } for t in related_tasks_raw],
            completed_tasks=completed_tasks,
            outstanding_tasks=outstanding_tasks,
            blocked_tasks=blocked_tasks,
            blockers=list(dict.fromkeys(blockers)),  # dedupe, preserve order
            next_actionable_step=next_actionable,
            last_confirmed_progress=last_confirmed,
            target_date=goal.target_date,
            days_until_target=_days_until_deadline(goal.target_date),
            is_on_track=is_on_track,
            confidence=confidence,
        )

    def assess_all_goals(self, owner_id: str) -> List[GoalProgress]:
        """Assess progress for all active goals of an owner."""
        results: List[GoalProgress] = []
        for g_raw in self.store.list_goals(owner_id):
            goal = PersonalGoal.from_dict(g_raw)
            if goal.status != ItemStatus.ACTIVE:
                continue
            assessment = self.assess_goal(owner_id, goal.goal_id)
            if assessment:
                results.append(assessment)
        # Sort: on-track goals first, then by priority, then by days until target
        prio_order = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
        results.sort(key=lambda g: (
            0 if g.is_on_track else 1,
            prio_order.get(g.priority, 2),
            g.days_until_target if g.days_until_target is not None else 9999,
        ))
        return results

    def summary(self, owner_id: str) -> Dict[str, Any]:
        """Return a summary of goal progress across all active goals."""
        assessments = self.assess_all_goals(owner_id)

        total = len(assessments)
        on_track = sum(1 for a in assessments if a.is_on_track)
        blocked = sum(1 for a in assessments if a.blocked_tasks)
        no_next_action = sum(1 for a in assessments if not a.next_actionable_step and a.outstanding_tasks)
        completed_count = sum(len(a.completed_tasks) for a in assessments)
        outstanding_count = sum(len(a.outstanding_tasks) for a in assessments)

        measured = sum(1 for a in assessments if a.progress_source == "measured")
        estimated = sum(1 for a in assessments if a.progress_source == "estimated")

        return {
            "total_active_goals": total,
            "on_track": on_track,
            "at_risk": total - on_track,
            "blocked": blocked,
            "no_next_action": no_next_action,
            "completed_tasks": completed_count,
            "outstanding_tasks": outstanding_count,
            "measured_progress": measured,
            "estimated_progress": estimated,
            "goals": [
                {
                    "goal_id": a.goal_id,
                    "title": a.title,
                    "priority": a.priority,
                    "progress": a.progress,
                    "progress_source": a.progress_source,
                    "is_on_track": a.is_on_track,
                    "next_actionable_step": a.next_actionable_step,
                    "blocked": len(a.blocked_tasks) > 0,
                }
                for a in assessments
            ],
        }
