"""
DOOM V15.1 — Planning & Priority Intelligence: weekly planning & review.

Generates a weekly review using actual stored data: objectives, priorities,
deadlines, project progress, unfinished commitments, blockers, completed work,
and suggested next actions.

Never fabricates accomplishments or progress.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from core.v15.deadline import DeadlineEngine
from core.v15.goal_progress import GoalProgressEngine
from core.v15.intelligence import _days_until_deadline
from core.v15.models import PersonalGoal, PersonalProject, PersonalTask, ItemPriority, ItemStatus
from core.v15.priority import PriorityEngine
from core.v15.store import personal_store


@dataclass
class WeeklyReview:
    """A weekly review for an owner."""
    owner_id: str
    week_start: str  # ISO date (Monday)
    week_end: str  # ISO date (Sunday)
    objectives: List[Dict[str, Any]] = field(default_factory=list)
    priority_tasks: List[Dict[str, Any]] = field(default_factory=list)
    upcoming_deadlines: List[Dict[str, Any]] = field(default_factory=list)
    project_progress: List[Dict[str, Any]] = field(default_factory=list)
    unfinished_commitments: List[Dict[str, Any]] = field(default_factory=list)
    blockers: List[Dict[str, Any]] = field(default_factory=list)
    completed_work: List[Dict[str, Any]] = field(default_factory=list)
    suggested_next_actions: List[Dict[str, Any]] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    corrections_invited: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "owner_id": self.owner_id,
            "week_start": self.week_start,
            "week_end": self.week_end,
            "objectives": self.objectives,
            "priority_tasks": self.priority_tasks,
            "upcoming_deadlines": self.upcoming_deadlines,
            "project_progress": self.project_progress,
            "unfinished_commitments": self.unfinished_commitments,
            "blockers": self.blockers,
            "completed_work": self.completed_work,
            "suggested_next_actions": self.suggested_next_actions,
            "notes": self.notes,
            "corrections_invited": self.corrections_invited,
        }


class WeeklyReviewEngine:
    """
    Generates a weekly review using actual stored data.

    All data comes from the V15 store. Nothing is fabricated.
    """

    def __init__(self, store=None) -> None:
        self.store = store or personal_store
        self.priority_engine = PriorityEngine(store=store)
        self.goal_engine = GoalProgressEngine(store=store)
        self.deadline_engine = DeadlineEngine(store=store)

    def review_week(
        self,
        owner_id: str,
        week_start: Optional[str] = None,
    ) -> WeeklyReview:
        """Generate a weekly review for the given week (Monday start)."""
        now_ts = time.time()
        now_local = time.localtime(now_ts)

        if week_start is None:
            # Monday of current week
            weekday = now_local.tm_wday  # Monday=0
            monday_ts = now_ts - weekday * 86400
            week_start = time.strftime("%Y-%m-%d", time.localtime(monday_ts))

        # Compute week end (Sunday)
        start_ts = time.mktime(time.strptime(week_start, "%Y-%m-%d"))
        end_ts = start_ts + 6 * 86400
        week_end = time.strftime("%Y-%m-%d", time.localtime(end_ts))

        review = WeeklyReview(
            owner_id=owner_id,
            week_start=week_start,
            week_end=week_end,
        )

        # --- Objectives: active goals ---
        goals: List[PersonalGoal] = []
        for g_raw in self.store.list_goals(owner_id):
            goal = PersonalGoal.from_dict(g_raw)
            if goal.status != ItemStatus.ACTIVE:
                continue
            goals.append(goal)

        for goal in goals:
            review.objectives.append({
                "goal_id": goal.goal_id,
                "title": goal.title,
                "priority": goal.priority.value,
                "progress": goal.progress,
                "progress_source": goal.progress_source,
                "target_date": goal.target_date,
                "days_until_target": _days_until_deadline(goal.target_date),
            })

        # --- Priority tasks: top tasks by priority ---
        calcs = self.priority_engine.calculate_all_task_priorities(owner_id)
        for calc in calcs[:7]:  # top 7
            review.priority_tasks.append({
                "task_id": calc.item_id,
                "title": calc.title,
                "calculated_priority": calc.calculated_priority.value,
                "suggested_priority": calc.suggested_priority.value,
                "total_score": calc.total_score,
                "owner_confirmed": calc.owner_priority is not None,
                "explanation": calc.explanation,
            })

        # --- Upcoming deadlines (within this week + next week) ---
        deadline_intel = self.deadline_engine.assess(owner_id, days_ahead=14)
        for item in deadline_intel.upcoming_deadlines[:7]:
            review.upcoming_deadlines.append({
                "item_id": item.item_id,
                "kind": item.item_kind,
                "title": item.title,
                "date": item.date,
                "days_until": item.days_until,
                "is_confirmed": item.is_confirmed,
                "priority": item.priority,
            })

        # --- Project progress ---
        for p_raw in self.store.list_projects(owner_id):
            proj = PersonalProject.from_dict(p_raw)
            if proj.status != ItemStatus.ACTIVE:
                continue
            # Count tasks for this project
            project_tasks: List[PersonalTask] = []
            for t_raw in self.store.list_tasks(owner_id):
                task = PersonalTask.from_dict(t_raw)
                if task.project_id == proj.project_id:
                    project_tasks.append(task)
            completed = sum(1 for t in project_tasks if t.status == ItemStatus.COMPLETED)
            total = len(project_tasks)
            active = sum(1 for t in project_tasks if t.status == ItemStatus.ACTIVE)
            review.project_progress.append({
                "project_id": proj.project_id,
                "name": proj.name,
                "priority": proj.priority.value,
                "last_activity": proj.last_activity,
                "active_tasks": active,
                "completed_tasks": completed,
                "total_tasks": total,
            })

        # --- Unfinished commitments (owner-assigned, active) ---
        for t_raw in self.store.list_tasks(owner_id):
            task = PersonalTask.from_dict(t_raw)
            if task.source != "OWNER_ASSIGNED":
                continue
            if task.status == ItemStatus.COMPLETED:
                continue
            review.unfinished_commitments.append({
                "task_id": task.task_id,
                "title": task.description,
                "priority": task.priority.value,
                "deadline": task.deadline,
                "days_until": _days_until_deadline(task.deadline),
            })

        # --- Blockers (dependency threats) ---
        for threat in deadline_intel.dependency_threats[:5]:
            review.blockers.append({
                "task_id": threat["task_id"],
                "title": threat["task_title"],
                "reason": threat["threat"],
            })

        # --- Completed work ---
        for t_raw in self.store.list_tasks(owner_id):
            task = PersonalTask.from_dict(t_raw)
            if task.status != ItemStatus.COMPLETED:
                continue
            review.completed_work.append({
                "task_id": task.task_id,
                "title": task.description,
                "completion_evidence": task.completion_evidence,
                "actual_duration_minutes": task.actual_duration_minutes,
            })

        # --- Suggested next actions ---
        for calc in calcs[:5]:
            if calc.suggested_priority in (ItemPriority.HIGH, ItemPriority.CRITICAL):
                review.suggested_next_actions.append({
                    "task_id": calc.item_id,
                    "title": calc.title,
                    "reason": calc.explanation.split("\n")[0] if calc.explanation else "",
                    "priority": calc.suggested_priority.value,
                })

        # --- Notes ---
        notes: List[str] = []
        if deadline_intel.summary["overdue_count"] > 0:
            notes.append(f"{deadline_intel.summary['overdue_count']} overdue item(s) need attention.")
        if deadline_intel.summary["dependency_threats_count"] > 0:
            notes.append(f"{deadline_intel.summary['dependency_threats_count']} dependency threat(s) detected.")
        if not review.objectives:
            notes.append("No active goals recorded for this week.")
        if not review.priority_tasks:
            notes.append("No active tasks recorded.")
        review.notes = notes

        return review
