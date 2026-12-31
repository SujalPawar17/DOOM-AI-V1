"""
DOOM V15.1 — Planning & Priority Intelligence: deadline & commitment intelligence.

Deterministic deadline awareness: overdue tasks, upcoming deadlines, approaching
milestones, unconfirmed dates, schedule conflicts, and dependency threats.

Never silently converts an uncertain date into a confirmed deadline.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from core.v15.intelligence import _days_until_deadline, _parse_iso_date
from core.v15.models import PersonalDate, PersonalTask, PersonalGoal, ItemStatus, DateType
from core.v15.store import personal_store


@dataclass
class DeadlineItem:
    """A deadline-related item."""
    item_id: str
    item_kind: str  # "task", "goal", "date"
    title: str
    date: Optional[str]
    days_until: Optional[int]
    is_overdue: bool
    is_confirmed: bool
    priority: str
    source: str
    project_id: Optional[str]
    goal_id: Optional[str]


@dataclass
class DeadlineIntelligence:
    """Complete deadline picture for an owner."""
    overdue_tasks: List[DeadlineItem] = field(default_factory=list)
    upcoming_deadlines: List[DeadlineItem] = field(default_factory=list)
    approaching_milestones: List[DeadlineItem] = field(default_factory=list)
    unconfirmed_dates: List[DeadlineItem] = field(default_factory=list)
    schedule_conflicts: List[Dict[str, Any]] = field(default_factory=list)
    dependency_threats: List[Dict[str, Any]] = field(default_factory=list)
    summary: Dict[str, Any] = field(default_factory=dict)


class DeadlineEngine:
    """
    Deterministic deadline and commitment intelligence.

    All date calculations are deterministic. Uncertain dates are never
    treated as confirmed deadlines.
    """

    def __init__(self, store=None) -> None:
        self.store = store or personal_store

    def assess(self, owner_id: str, days_ahead: int = 30) -> DeadlineIntelligence:
        """Build a complete deadline picture."""
        now_ts = time.time()
        result = DeadlineIntelligence()

        # --- Tasks with deadlines ---
        for t_raw in self.store.list_tasks(owner_id):
            task = PersonalTask.from_dict(t_raw)
            if task.status != ItemStatus.ACTIVE:
                continue
            if not task.deadline:
                continue

            days = _days_until_deadline(task.deadline)
            is_overdue = days is not None and days < 0
            item = DeadlineItem(
                item_id=task.task_id,
                item_kind="task",
                title=task.description,
                date=task.deadline,
                days_until=days,
                is_overdue=is_overdue,
                is_confirmed=task.owner_confirmed,
                priority=task.priority.value,
                source=task.source.value,
                project_id=task.project_id,
                goal_id=task.goal_id,
            )

            if is_overdue:
                result.overdue_tasks.append(item)
            elif days is not None and 0 <= days <= days_ahead:
                result.upcoming_deadlines.append(item)

        # --- Goals with target dates ---
        for g_raw in self.store.list_goals(owner_id):
            goal = PersonalGoal.from_dict(g_raw)
            if goal.status != ItemStatus.ACTIVE:
                continue
            if not goal.target_date:
                continue

            days = _days_until_deadline(goal.target_date)
            is_overdue = days is not None and days < 0
            item = DeadlineItem(
                item_id=goal.goal_id,
                item_kind="goal",
                title=goal.title,
                date=goal.target_date,
                days_until=days,
                is_overdue=is_overdue,
                is_confirmed=goal.confirmed,
                priority=goal.priority.value,
                source=goal.source.value,
                project_id=None,
                goal_id=goal.goal_id,
            )

            if is_overdue:
                result.overdue_tasks.append(item)
            elif days is not None and 0 <= days <= days_ahead:
                result.upcoming_deadlines.append(item)

        # --- Personal dates (milestones, meetings, etc.) ---
        for d_raw in self.store.list_dates(owner_id):
            date = PersonalDate.from_dict(d_raw)
            days = _days_until_deadline(date.date)
            is_overdue = days is not None and days < 0
            item = DeadlineItem(
                item_id=date.date_id,
                item_kind="date",
                title=date.title,
                date=date.date,
                days_until=days,
                is_overdue=is_overdue,
                is_confirmed=date.confirmed,
                priority="MEDIUM",
                source=date.source.value,
                project_id=date.project_id,
                goal_id=date.goal_id,
            )

            if date.date_type == DateType.MILESTONE:
                if days is not None and 0 <= days <= days_ahead:
                    result.approaching_milestones.append(item)
            elif not date.confirmed:
                if days is not None and days >= 0:
                    result.unconfirmed_dates.append(item)

        # --- Sort all lists by days_until ---
        def sort_key(item: DeadlineItem) -> tuple:
            return (item.days_until is None, item.days_until or 9999, item.title.lower())

        result.overdue_tasks.sort(key=sort_key)
        result.upcoming_deadlines.sort(key=sort_key)
        result.approaching_milestones.sort(key=sort_key)
        result.unconfirmed_dates.sort(key=sort_key)

        # --- Dependency threats: tasks whose dependencies have approaching deadlines ---
        task_by_id: Dict[str, PersonalTask] = {}
        for t_raw in self.store.list_tasks(owner_id):
            t = PersonalTask.from_dict(t_raw)
            if t.status == ItemStatus.ACTIVE:
                task_by_id[t.task_id] = t

        for t in task_by_id.values():
            for dep_id in t.dependencies:
                dep = task_by_id.get(dep_id)
                if dep and dep.deadline:
                    dep_days = _days_until_deadline(dep.deadline)
                    if dep_days is not None and 0 <= dep_days <= 7:
                        result.dependency_threats.append({
                            "task_id": t.task_id,
                            "task_title": t.description,
                            "dependency_id": dep_id,
                            "dependency_title": dep.description,
                            "dependency_deadline": dep.deadline,
                            "dependency_days_until": dep_days,
                            "threat": "Dependency deadline approaching; may block this task.",
                        })

        # --- Schedule conflicts: multiple tasks due same day ---
        due_by_date: Dict[str, List[DeadlineItem]] = {}
        for item in result.upcoming_deadlines + result.overdue_tasks:
            if item.date:
                due_by_date.setdefault(item.date, []).append(item)

        for date_str, items in due_by_date.items():
            if len(items) > 1:
                result.schedule_conflicts.append({
                    "date": date_str,
                    "items": [
                        {"item_id": i.item_id, "title": i.title, "kind": i.item_kind}
                        for i in items
                    ],
                    "conflict": f"{len(items)} items due on {date_str}.",
                })

        # --- Summary ---
        result.summary = {
            "overdue_count": len(result.overdue_tasks),
            "upcoming_count": len(result.upcoming_deadlines),
            "milestones_count": len(result.approaching_milestones),
            "unconfirmed_count": len(result.unconfirmed_dates),
            "conflicts_count": len(result.schedule_conflicts),
            "dependency_threats_count": len(result.dependency_threats),
        }

        return result

    def summary_text(self, owner_id: str, days_ahead: int = 30) -> str:
        """Return a human-readable deadline summary."""
        intel = self.assess(owner_id, days_ahead)
        parts: List[str] = []

        if intel.overdue_tasks:
            parts.append("Overdue:")
            for item in intel.overdue_tasks[:5]:
                parts.append(f"  • {item.title} — was due {item.date} "
                             f"({abs(item.days_until or 0)} day(s) ago).")
        else:
            parts.append("No overdue items.")

        if intel.upcoming_deadlines:
            parts.append(f"Upcoming ({days_ahead} days):")
            for item in intel.upcoming_deadlines[:5]:
                marker = " (confirmed)" if item.is_confirmed else " (unconfirmed)"
                parts.append(f"  • {item.title} — {item.date} "
                             f"({item.days_until} day(s) away){marker}.")
        else:
            parts.append("No upcoming deadlines.")

        if intel.approaching_milestones:
            parts.append("Approaching milestones:")
            for m in intel.approaching_milestones[:3]:
                parts.append(f"  • {m.title} — {m.date} ({m.days_until} day(s) away).")

        if intel.dependency_threats:
            parts.append("Dependency threats:")
            for t in intel.dependency_threats[:3]:
                parts.append(f"  • '{t['task_title']}' depends on '{t['dependency_title']}' "
                             f"(due {t['dependency_deadline']}).")

        if intel.schedule_conflicts:
            parts.append("Schedule conflicts:")
            for c in intel.schedule_conflicts[:3]:
                parts.append(f"  • {c['conflict']}")

        return "\n".join(parts)
