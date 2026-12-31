"""
DOOM V15.1 — Planning & Priority Intelligence: daily planning.

Generates a realistic daily plan using available working time, existing
commitments, confirmed deadlines, task priority, dependencies, and estimated
task duration.

Never fabricates available time or task duration. If working hours are
unknown, the assumption is made explicit.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from core.v15.intelligence import _days_until_deadline, _parse_iso_date
from core.v15.models import PersonalTask, ItemPriority, ItemStatus
from core.v15.priority import PriorityEngine
from core.v15.store import personal_store


# Default assumptions (made explicit, not fabricated)
DEFAULT_WORKING_HOURS_PER_DAY = 8.0
DEFAULT_WORKING_START_HOUR = 9  # 9:00 AM
DEFAULT_WORKING_END_HOUR = 17   # 5:00 PM


@dataclass
class PlannedTask:
    """A single task placed in the daily plan."""
    task_id: str
    title: str
    priority: str
    estimated_minutes: Optional[int]
    scheduled_start_minutes: Optional[int]  # minutes from workday start
    scheduled_end_minutes: Optional[int]
    deadline: Optional[str]
    days_until_deadline: Optional[int]
    blocked: bool
    block_reason: Optional[str]
    dependencies: List[str]
    project_id: Optional[str]
    goal_id: Optional[str]
    source: str
    owner_confirmed: bool
    time_source: str  # "estimated" / "none" / "actual"


@dataclass
class DailyPlan:
    """A complete daily plan for an owner."""
    owner_id: str
    plan_date: str  # ISO date
    working_hours: float
    working_start_hour: int
    working_end_hour: int
    total_available_minutes: int
    scheduled_minutes: int
    unallocated_minutes: int
    planned_tasks: List[PlannedTask] = field(default_factory=list)
    unallocated_tasks: List[Dict[str, Any]] = field(default_factory=list)
    deadlines_today: List[Dict[str, Any]] = field(default_factory=list)
    blockers: List[Dict[str, Any]] = field(default_factory=list)
    assumptions: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "owner_id": self.owner_id,
            "plan_date": self.plan_date,
            "working_hours": self.working_hours,
            "working_start_hour": self.working_start_hour,
            "working_end_hour": self.working_end_hour,
            "total_available_minutes": self.total_available_minutes,
            "scheduled_minutes": self.scheduled_minutes,
            "unallocated_minutes": self.unallocated_minutes,
            "planned_tasks": [self._task_dict(t) for t in self.planned_tasks],
            "unallocated_tasks": self.unallocated_tasks,
            "deadlines_today": self.deadlines_today,
            "blockers": self.blockers,
            "assumptions": self.assumptions,
            "notes": self.notes,
        }

    @staticmethod
    def _task_dict(t: PlannedTask) -> Dict[str, Any]:
        return {
            "task_id": t.task_id,
            "title": t.title,
            "priority": t.priority,
            "estimated_minutes": t.estimated_minutes,
            "scheduled_start_minutes": t.scheduled_start_minutes,
            "scheduled_end_minutes": t.scheduled_end_minutes,
            "deadline": t.deadline,
            "days_until_deadline": t.days_until_deadline,
            "blocked": t.blocked,
            "block_reason": t.block_reason,
            "dependencies": t.dependencies,
            "project_id": t.project_id,
            "goal_id": t.goal_id,
            "source": t.source,
            "owner_confirmed": t.owner_confirmed,
            "time_source": t.time_source,
        }


class DailyPlanner:
    """
    Generates a realistic daily plan for an owner.

    Uses deterministic scheduling: highest priority first, respecting
    dependencies and deadlines. Never fabricates time or duration.
    """

    def __init__(self, store=None) -> None:
        self.store = store or personal_store
        self.priority_engine = PriorityEngine(store=store)

    def plan_day(
        self,
        owner_id: str,
        plan_date: Optional[str] = None,
        working_hours: Optional[float] = None,
        work_start_hour: Optional[int] = None,
        work_end_hour: Optional[int] = None,
    ) -> DailyPlan:
        """Generate a daily plan for the given date.

        If working_hours is not provided, a default assumption is used
        and documented in the plan's assumptions.
        """
        now_ts = time.time()
        if plan_date is None:
            plan_date = time.strftime("%Y-%m-%d", time.localtime(now_ts))

        # Resolve working hours (explicit or default assumption)
        if working_hours is None:
            working_hours = DEFAULT_WORKING_HOURS_PER_DAY
            start_hour = work_start_hour or DEFAULT_WORKING_START_HOUR
            end_hour = work_end_hour or DEFAULT_WORKING_END_HOUR
            assumptions = [
                f"Working hours not specified; assuming {working_hours} hours "
                f"({start_hour}:00–{end_hour}:00).",
            ]
        else:
            start_hour = work_start_hour or DEFAULT_WORKING_START_HOUR
            if work_end_hour is not None:
                end_hour = work_end_hour
            else:
                end_hour = start_hour + int(working_hours)
            assumptions = [
                f"Working hours: {working_hours} hours "
                f"({start_hour}:00–{end_hour}:00).",
            ]

        total_minutes = int((end_hour - start_hour) * 60)

        # Load all active tasks
        tasks: List[PersonalTask] = []
        for t_raw in self.store.list_tasks(owner_id):
            task = PersonalTask.from_dict(t_raw)
            if task.status != ItemStatus.ACTIVE:
                continue
            tasks.append(task)

        # Calculate priorities
        task_by_id: Dict[str, PersonalTask] = {t.task_id: t for t in tasks}
        calcs = self.priority_engine.calculate_all_task_priorities(owner_id)
        calc_by_id: Dict[str, Any] = {c.item_id: c for c in calcs}

        # Load ALL tasks (including completed) for dependency resolution
        all_task_by_id: Dict[str, PersonalTask] = {}
        for t_raw in self.store.list_tasks(owner_id):
            task = PersonalTask.from_dict(t_raw)
            all_task_by_id[task.task_id] = task

        # Determine deadlines today
        deadlines_today: List[Dict[str, Any]] = []
        for t in tasks:
            if not t.deadline:
                continue
            days = _days_until_deadline(t.deadline)
            if days == 0:
                deadlines_today.append({
                    "task_id": t.task_id,
                    "title": t.description,
                    "priority": t.priority.value,
                    "estimated_minutes": t.estimated_duration_minutes,
                })

        # Determine blockers
        blockers: List[Dict[str, Any]] = []
        for t in tasks:
            blocked_deps = []
            for dep_id in t.dependencies:
                dep = all_task_by_id.get(dep_id)
                if dep is None:
                    blocked_deps.append(f"Dependency '{dep_id}' not found")
                elif dep.status != ItemStatus.COMPLETED:
                    blocked_deps.append(f"Dependency '{dep.description}' is {dep.status.value}")
            if blocked_deps:
                blockers.append({
                    "task_id": t.task_id,
                    "title": t.description,
                    "blocked_reasons": blocked_deps,
                })

        # Schedule tasks: sort by priority score, then deadline, then blocked last
        schedulable: List[PersonalTask] = []
        blocked_tasks: List[PersonalTask] = []
        for t in tasks:
            is_blocked = any(b["task_id"] == t.task_id for b in blockers)
            if is_blocked:
                blocked_tasks.append(t)
            else:
                schedulable.append(t)

        def sort_key(t: PersonalTask) -> tuple:
            calc = calc_by_id.get(t.task_id)
            score = calc.total_score if calc else 50
            days = _days_until_deadline(t.deadline)
            days_key = days if days is not None else 9999
            return (-score, days_key, t.description.lower())

        schedulable.sort(key=sort_key)

        # Greedy scheduling
        current_minute = 0
        planned: List[PlannedTask] = []
        unallocated: List[Dict[str, Any]] = []

        for t in schedulable:
            est = t.estimated_duration_minutes
            if est is None or est <= 0:
                # No estimate: mark as unallocated (can't schedule without duration)
                unallocated.append({
                    "task_id": t.task_id,
                    "title": t.description,
                    "priority": t.priority.value,
                    "reason": "No estimated duration; cannot schedule.",
                    "estimated_minutes": None,
                })
                continue

            if current_minute + est > total_minutes:
                # Doesn't fit today
                unallocated.append({
                    "task_id": t.task_id,
                    "title": t.description,
                    "priority": t.priority.value,
                    "reason": f"Does not fit in remaining {total_minutes - current_minute} minute(s) today.",
                    "estimated_minutes": est,
                })
                continue

            planned.append(PlannedTask(
                task_id=t.task_id,
                title=t.description,
                priority=t.priority.value,
                estimated_minutes=est,
                scheduled_start_minutes=current_minute,
                scheduled_end_minutes=current_minute + est,
                deadline=t.deadline,
                days_until_deadline=_days_until_deadline(t.deadline),
                blocked=False,
                block_reason=None,
                dependencies=list(t.dependencies),
                project_id=t.project_id,
                goal_id=t.goal_id,
                source=t.source.value,
                owner_confirmed=t.owner_confirmed,
                time_source="estimated",
            ))
            current_minute += est

        # Blocked tasks go to unallocated with block reason
        for t in blocked_tasks:
            est = t.estimated_duration_minutes
            unallocated.append({
                "task_id": t.task_id,
                "title": t.description,
                "priority": t.priority.value,
                "reason": "Blocked by incomplete dependencies.",
                "estimated_minutes": est,
            })

        scheduled_minutes = sum(t.estimated_minutes or 0 for t in planned)
        unallocated_minutes = total_minutes - scheduled_minutes

        # Notes
        notes: List[str] = []
        if deadlines_today:
            notes.append(f"{len(deadlines_today)} deadline(s) due today.")
        if blocked_tasks:
            notes.append(f"{len(blocked_tasks)} task(s) blocked by dependencies.")
        if unallocated_minutes > 60:
            notes.append(f"{unallocated_minutes} minute(s) unallocated today "
                         f"(consider lower-priority tasks or breaks).")
        elif unallocated_minutes > 0:
            notes.append(f"{unallocated_minutes} minute(s) unallocated today.")

        return DailyPlan(
            owner_id=owner_id,
            plan_date=plan_date,
            working_hours=working_hours,
            working_start_hour=start_hour,
            working_end_hour=end_hour,
            total_available_minutes=total_minutes,
            scheduled_minutes=scheduled_minutes,
            unallocated_minutes=unallocated_minutes,
            planned_tasks=planned,
            unallocated_tasks=unallocated,
            deadlines_today=deadlines_today,
            blockers=blockers,
            assumptions=assumptions,
            notes=notes,
        )

    def plan_next_hours(
        self,
        owner_id: str,
        hours: float,
        start_from_now: bool = True,
    ) -> DailyPlan:
        """Plan the next N hours from now (or from workday start)."""
        now_ts = time.time()
        now_local = time.localtime(now_ts)
        plan_date = time.strftime("%Y-%m-%d", now_local)

        if start_from_now:
            # Start from current time, end at end of workday
            start_hour = now_local.tm_hour
            end_hour = DEFAULT_WORKING_END_HOUR
            # If past end of workday, schedule for tomorrow
            if start_hour >= end_hour:
                start_hour = DEFAULT_WORKING_START_HOUR
                end_hour = DEFAULT_WORKING_END_HOUR
                plan_date = time.strftime("%Y-%m-%d", time.localtime(now_ts + 86400))
            working_hours = end_hour - start_hour
        else:
            start_hour = DEFAULT_WORKING_START_HOUR
            end_hour = start_hour + int(hours)
            working_hours = hours

        return self.plan_day(
            owner_id=owner_id,
            plan_date=plan_date,
            working_hours=working_hours,
            work_start_hour=start_hour,
            work_end_hour=end_hour,
        )
