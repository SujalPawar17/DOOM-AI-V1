"""
DOOM V15.0 — Personal Intelligence Core: intelligence engine.

Assembles a unified picture of the owner's current situation from persisted
personal context (profile, goals, projects, tasks, decisions, dates) and
answers questions such as "what should I focus on today?".

Design principles:
- Reuse existing infrastructure (work_context, task_engine, memory manager)
  where it already exists; do not duplicate.
- Deterministic rules for high-confidence facts (confirmed deadlines, task
  status, project lifecycle).
- Local Ollama for reasoning and synthesis only; model output is never
  presented as a verified fact without supporting evidence.
- Every recommendation is traceable to stored context.
- Separation: known facts / owner-confirmed / inferences / recommendations /
  unknowns.
- Proactive insights are informational only — never execute, never auto-change
  status, never invent urgency.
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from core.v15.models import (
    PersonalProfile, PersonalGoal, PersonalProject, PersonalTask,
    PersonalDecision, PersonalDate, ProactiveInsight, PersonalContext,
    EvidenceSource, ItemStatus, ItemPriority, GoalType, TaskSource,
    DateType, DecisionStatus, InsightType, _now,
)
from core.v15.store import personal_store


# ---------------------------------------------------------------------------
# Local model access (Ollama only, HARD $0)
# ---------------------------------------------------------------------------

def _ollama_generate(prompt: str, model: str = "qwen2.5:0.5b",
                     temperature: float = 0.3, timeout_sec: int = 30) -> str:
    """Call local Ollama /api/generate. Returns empty string on failure."""
    import urllib.request
    import urllib.error

    base = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
    url = base.rstrip("/") + "/api/generate"
    payload = {
        "model": model,
        "prompt": prompt,
        "temperature": temperature,
        "stream": False,
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            body = resp.read().decode("utf-8")
            obj = json.loads(body)
            return str(obj.get("response", ""))
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Deterministic helpers
# ---------------------------------------------------------------------------

_PRIORITY_ORDER = {
    ItemPriority.CRITICAL: 0,
    ItemPriority.HIGH: 1,
    ItemPriority.MEDIUM: 2,
    ItemPriority.LOW: 3,
}


def _parse_iso_date(date_str: Optional[str]) -> Optional[float]:
    """Parse an ISO date string to a unix timestamp (midnight). Returns None on failure."""
    if not date_str:
        return None
    try:
        # Accept YYYY-MM-DD or full ISO
        return time.mktime(time.strptime(date_str[:10], "%Y-%m-%d"))
    except (ValueError, TypeError):
        return None


def _days_until(ts: Optional[float]) -> Optional[int]:
    if ts is None:
        return None
    now_ts = time.time()
    return int((ts - now_ts) // 86400)


def _days_until_deadline(deadline: Optional[str]) -> Optional[int]:
    """Parse a deadline string and return days until deadline. Returns None on failure."""
    if not deadline:
        return None
    try:
        ts = time.mktime(time.strptime(deadline[:10], "%Y-%m-%d"))
        now_ts = time.time()
        return int((ts - now_ts) // 86400)
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------------------
# PersonalIntelligenceEngine
# ---------------------------------------------------------------------------

class PersonalIntelligenceEngine:
    """
    Builds unified personal context and answers intelligence questions.

    All reads are owner-scoped. Cross-owner access is impossible by design:
    every method takes owner_id and the store only returns that owner's data.
    """

    def __init__(self, store=None) -> None:
        self.store = store or personal_store

    # -- context assembly ---------------------------------------------------

    def get_context(self, owner_id: str) -> PersonalContext:
        """Assemble unified personal context for an owner."""
        ctx = PersonalContext(owner_id=owner_id)

        # Profile
        prof_raw = self.store.get_profile(owner_id)
        if prof_raw:
            ctx.profile = PersonalProfile.from_dict(prof_raw)
            if prof_raw.get("background"):
                ctx.facts.append(f"Background: {prof_raw['background']}")
            if prof_raw.get("skills"):
                ctx.facts.append(f"Skills: {', '.join(prof_raw['skills'])}")
            if prof_raw.get("responsibilities"):
                ctx.facts.append(f"Responsibilities: {', '.join(prof_raw['responsibilities'])}")

        # Active goals
        for g in self.store.list_goals(owner_id):
            goal = PersonalGoal.from_dict(g)
            if goal.status != ItemStatus.ACTIVE:
                continue
            ctx.active_goals.append(goal)
            if goal.confirmed:
                ctx.facts.append(
                    f"Active goal ({goal.priority.value}): {goal.title}"
                )
            else:
                ctx.inferences.append(
                    f"Unconfirmed goal: {goal.title}"
                )

        # Active projects
        for p in self.store.list_projects(owner_id):
            proj = PersonalProject.from_dict(p)
            if proj.status != ItemStatus.ACTIVE:
                continue
            ctx.active_projects.append(proj)
            if proj.confirmed:
                ctx.facts.append(
                    f"Active project ({proj.priority.value}): {proj.name}"
                )

        # Active tasks
        for t in self.store.list_tasks(owner_id):
            task = PersonalTask.from_dict(t)
            if task.status != ItemStatus.ACTIVE:
                continue
            ctx.active_tasks.append(task)
            if task.owner_confirmed:
                ctx.facts.append(
                    f"Task ({task.source.value}, {task.priority.value}): {task.description}"
                )
            else:
                ctx.inferences.append(
                    f"Unconfirmed task ({task.source.value}): {task.description}"
                )

        # Upcoming dates (within 30 days, confirmed)
        now_ts = time.time()
        for d in self.store.list_dates(owner_id):
            date = PersonalDate.from_dict(d)
            ts = _parse_iso_date(date.date)
            if ts is not None and 0 <= (ts - now_ts) <= 30 * 86400:
                ctx.upcoming_dates.append(date)
                if date.confirmed:
                    ctx.facts.append(
                        f"Upcoming {date.date_type.value.lower()}: {date.title} on {date.date}"
                    )
                else:
                    ctx.inferences.append(
                        f"Unconfirmed date: {date.title} on {date.date}"
                    )

        # Recent decisions (active, last 90 days)
        ninety_days = 90 * 86400
        for dec in self.store.list_decisions(owner_id):
            decision = PersonalDecision.from_dict(dec)
            if decision.status != DecisionStatus.ACTIVE:
                continue
            ts = _parse_iso_date(decision.date)
            if ts is None or (now_ts - ts) <= ninety_days:
                ctx.recent_decisions.append(decision)
                if decision.confirmed:
                    ctx.facts.append(f"Decision: {decision.statement}")

        # Active insights (not dismissed)
        for ins in self.store.list_insights(owner_id):
            insight = ProactiveInsight.from_dict(ins)
            if not insight.dismissed:
                ctx.active_insights.append(insight)

        # Unknowns: what we don't have
        if not ctx.profile:
            ctx.unknowns.append("No personal profile set")
        if not ctx.active_goals:
            ctx.unknowns.append("No active goals recorded")
        if not ctx.active_projects:
            ctx.unknowns.append("No active projects recorded")
        if not ctx.active_tasks:
            ctx.unknowns.append("No active tasks recorded")
        if not ctx.upcoming_dates:
            ctx.unknowns.append("No upcoming dates or deadlines")

        return ctx

    # -- deterministic priority ranking ------------------------------------

    def get_priorities(self, owner_id: str) -> List[Dict[str, Any]]:
        """Return a deterministically ranked list of what the owner should focus on.

        Ranking factors (deterministic, no model):
        1. CRITICAL/HIGH priority items first
        2. Items with upcoming deadlines (soonest first)
        3. Owner-confirmed items before unconfirmed
        4. Tasks before goals before projects (actionable granularity)
        """
        ctx = self.get_context(owner_id)
        ranked: List[Dict[str, Any]] = []

        # Tasks with deadlines first
        for task in ctx.active_tasks:
            ts = _parse_iso_date(task.deadline)
            days = _days_until(ts) if ts is not None else None
            ranked.append({
                "kind": "task",
                "id": task.task_id,
                "title": task.description,
                "priority": task.priority.value,
                "source": task.source.value,
                "owner_confirmed": task.owner_confirmed,
                "project_id": task.project_id,
                "goal_id": task.goal_id,
                "deadline": task.deadline,
                "days_until": days,
                "status": task.status.value,
                "sort_key": (
                    _PRIORITY_ORDER.get(task.priority, 9),
                    days if days is not None else 9999,
                    0 if task.owner_confirmed else 1,
                ),
            })

        # Goals with target dates
        for goal in ctx.active_goals:
            ts = _parse_iso_date(goal.target_date)
            days = _days_until(ts) if ts is not None else None
            ranked.append({
                "kind": "goal",
                "id": goal.goal_id,
                "title": goal.title,
                "priority": goal.priority.value,
                "source": goal.source.value,
                "owner_confirmed": goal.confirmed,
                "project_ids": goal.related_project_ids,
                "task_ids": goal.related_task_ids,
                "target_date": goal.target_date,
                "days_until": days,
                "progress": goal.progress,
                "status": goal.status.value,
                "sort_key": (
                    _PRIORITY_ORDER.get(goal.priority, 9),
                    days if days is not None else 9999,
                    0 if goal.confirmed else 1,
                ),
            })

        # Projects
        for proj in ctx.active_projects:
            ranked.append({
                "kind": "project",
                "id": proj.project_id,
                "title": proj.name,
                "priority": proj.priority.value,
                "source": proj.source.value,
                "owner_confirmed": proj.confirmed,
                "task_ids": proj.task_ids,
                "last_activity": proj.last_activity,
                "status": proj.status.value,
                "sort_key": (
                    _PRIORITY_ORDER.get(proj.priority, 9),
                    9999,
                    0 if proj.confirmed else 1,
                ),
            })

        ranked.sort(key=lambda r: r["sort_key"])
        return ranked

    # -- blocked items ------------------------------------------------------

    def get_blocked(self, owner_id: str) -> List[Dict[str, Any]]:
        """Find tasks/goals that are blocked by incomplete dependencies."""
        ctx = self.get_context(owner_id)
        # Load all tasks (including completed) for dependency resolution
        all_tasks = []
        for t_raw in self.store.list_tasks(owner_id):
            task = PersonalTask.from_dict(t_raw)
            all_tasks.append(task)
        task_by_id = {t.task_id: t for t in all_tasks}
        blocked: List[Dict[str, Any]] = []

        for task in ctx.active_tasks:
            for dep_id in task.dependencies:
                dep = task_by_id.get(dep_id)
                if dep is None:
                    blocked.append({
                        "kind": "task",
                        "id": task.task_id,
                        "title": task.description,
                        "blocked_by": dep_id,
                        "reason": f"Dependency '{dep_id}' not found",
                    })
                elif dep.status != ItemStatus.COMPLETED:
                    blocked.append({
                        "kind": "task",
                        "id": task.task_id,
                        "title": task.description,
                        "blocked_by": dep_id,
                        "blocked_by_title": dep.description,
                        "reason": f"Dependency '{dep.description}' is {dep.status.value}",
                    })

        # Goals with no related tasks
        for goal in ctx.active_goals:
            if not goal.related_task_ids:
                blocked.append({
                    "kind": "goal",
                    "id": goal.goal_id,
                    "title": goal.title,
                    "reason": "No associated next action (no tasks linked)",
                })

        return blocked

    # -- upcoming dates -----------------------------------------------------

    def get_upcoming(self, owner_id: str, days: int = 30) -> List[Dict[str, Any]]:
        """Return confirmed and unconfirmed dates within the window."""
        ctx = self.get_context(owner_id)
        result: List[Dict[str, Any]] = []
        for d in ctx.upcoming_dates:
            ts = _parse_iso_date(d.date)
            days_until = _days_until(ts) if ts is not None else None
            result.append({
                "id": d.date_id,
                "title": d.title,
                "date": d.date,
                "type": d.date_type.value,
                "confirmed": d.confirmed,
                "source": d.source.value,
                "project_id": d.project_id,
                "goal_id": d.goal_id,
                "days_until": days_until,
            })
        result.sort(key=lambda r: (r["days_until"] is None, r["days_until"] or 9999))
        return result

    # -- proactive insights -------------------------------------------------

    def generate_insights(self, owner_id: str) -> List[ProactiveInsight]:
        """Generate evidence-based proactive insights (informational only).

        Never executes, never changes status, never invents urgency.
        """
        ctx = self.get_context(owner_id)
        insights: List[ProactiveInsight] = []
        now_ts = time.time()

        # Deadline approaching (within 7 days, confirmed)
        for d in ctx.upcoming_dates:
            if not d.confirmed:
                continue
            ts = _parse_iso_date(d.date)
            if ts is None:
                continue
            days = _days_until(ts)
            if days is not None and 0 <= days <= 7:
                insights.append(ProactiveInsight(
                    insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                    owner_id=owner_id,
                    insight_type=InsightType.DEADLINE_APPROACHING,
                    title=f"Deadline approaching: {d.title}",
                    description=f"{d.title} is due on {d.date} ({days} day(s) away).",
                    evidence=f"Confirmed {d.date_type.value.lower()} '{d.title}' dated {d.date}.",
                    confidence=0.95,
                ))

        # Project stale (no recent activity)
        for proj in ctx.active_projects:
            if not proj.confirmed:
                continue
            if proj.last_activity is None:
                insights.append(ProactiveInsight(
                    insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                    owner_id=owner_id,
                    insight_type=InsightType.PROJECT_STALE,
                    title=f"No recent activity on project: {proj.name}",
                    description=f"Project '{proj.name}' has no recorded last-activity timestamp.",
                    evidence=f"Project '{proj.name}' last_activity is None.",
                    confidence=0.7,
                ))

        # Task blocked
        blocked = self.get_blocked(owner_id)
        for b in blocked:
            if b["kind"] == "task":
                insights.append(ProactiveInsight(
                    insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                    owner_id=owner_id,
                    insight_type=InsightType.TASK_BLOCKED,
                    title=f"Task blocked: {b['title']}",
                    description=b.get("reason", ""),
                    evidence=f"Task '{b['title']}' is blocked by dependency status.",
                    confidence=0.85,
                ))

        # Goal with no next action
        for goal in ctx.active_goals:
            if not goal.confirmed:
                continue
            if not goal.related_task_ids:
                insights.append(ProactiveInsight(
                    insight_id=f"ins_{uuid.uuid4().hex[:12]}",
                    owner_id=owner_id,
                    insight_type=InsightType.GOAL_NO_NEXT_ACTION,
                    title=f"Goal has no next action: {goal.title}",
                    description=f"Goal '{goal.title}' has no associated tasks.",
                    evidence=f"Goal '{goal.title}' related_task_ids is empty.",
                    confidence=0.8,
                ))

        # Deduplicate by title
        seen: set = set()
        unique: List[ProactiveInsight] = []
        for ins in insights:
            if ins.title not in seen:
                seen.add(ins.title)
                unique.append(ins)

        # Persist new insights (not already stored)
        existing_titles = {i.get("title") for i in self.store.list_insights(owner_id)}
        for ins in unique:
            if ins.title not in existing_titles and not ins.dismissed:
                self.store.set_insight(owner_id, ins.to_dict())

        return unique

    # -- question answering -------------------------------------------------

    def answer(self, owner_id: str, question: str) -> Dict[str, Any]:
        """Answer a personal-intelligence question.

        Returns a dict with:
          - answer: the response text
          - context: assembled PersonalContext dict
          - facts: confirmed facts used
          - inferences: flagged inferences
          - unknowns: what we don't know
          - model_used: whether Ollama was consulted
        """
        ctx = self.get_context(owner_id)
        q_lower = question.lower()

        # Deterministic answers for common patterns
        if any(p in q_lower for p in ("what should i focus on", "focus on today", "priorities")):
            return self._answer_focus(owner_id, ctx, question)
        if any(p in q_lower for p in ("what are my current priorities", "current priorities")):
            return self._answer_focus(owner_id, ctx, question)
        if any(p in q_lower for p in ("which projects are active", "active projects", "current projects")):
            return self._answer_projects(owner_id, ctx)
        if any(p in q_lower for p in ("what commitments", "recent commitments")):
            return self._answer_commitments(owner_id, ctx)
        if any(p in q_lower for p in ("deadlines are approaching", "upcoming deadlines", "approaching")):
            return self._answer_dates(owner_id, ctx)
        if any(p in q_lower for p in ("blocking", "what is blocking", "blocked")):
            return self._answer_blocked(owner_id, ctx)
        if any(p in q_lower for p in ("what did we decide", "decision about", "decisions")):
            return self._answer_decisions(owner_id, ctx)
        if any(p in q_lower for p in ("summary", "summarize", "overview of my work")):
            return self._answer_summary(owner_id, ctx)
        if any(p in q_lower for p in ("what am i working on", "current work")):
            return self._answer_current_work(owner_id, ctx)

        # Fall back to local model with context
        return self._answer_with_model(owner_id, ctx, question)

    # -- deterministic answer builders -------------------------------------

    def _answer_focus(self, owner_id: str, ctx: PersonalContext,
                      question: str) -> Dict[str, Any]:
        priorities = self.get_priorities(owner_id)
        parts: List[str] = []
        facts: List[str] = []
        inferences: List[str] = []

        if not priorities:
            parts.append(
                "I don't have any active goals, projects, or tasks recorded for you yet. "
                "Tell me what you're working on and I'll track it."
            )
            ctx.unknowns.append("No priorities recorded")
            return {
                "answer": " ".join(parts),
                "context": ctx.to_dict(),
                "facts": facts,
                "inferences": inferences,
                "unknowns": list(ctx.unknowns),
                "model_used": False,
            }

        top = priorities[0]
        parts.append(
            f"Based on your recorded context, your top priority is: {top['title']} "
            f"({top['kind']}, {top['priority']} priority)."
        )
        facts.append(f"Top priority: {top['title']} ({top['priority']})")

        if top.get("days_until") is not None:
            parts.append(f"It is due in {top['days_until']} day(s).")
            facts.append(f"Deadline: {top['days_until']} day(s) away")

        if not top.get("owner_confirmed"):
            inferences.append("This priority is based on recorded context, not an explicit owner confirmation.")

        # List next few
        if len(priorities) > 1:
            parts.append("Up next: " + ", ".join(
                f"{p['title']} ({p['priority']})" for p in priorities[1:4]
            ))

        blocked = self.get_blocked(owner_id)
        if blocked:
            parts.append("Blocked items: " + ", ".join(
                b["title"] for b in blocked[:3]
            ))

        return {
            "answer": " ".join(parts),
            "context": ctx.to_dict(),
            "facts": facts,
            "inferences": inferences,
            "unknowns": list(ctx.unknowns),
            "model_used": False,
        }

    def _answer_projects(self, owner_id: str, ctx: PersonalContext) -> Dict[str, Any]:
        parts: List[str] = []
        facts: List[str] = []

        if not ctx.active_projects:
            parts.append("You have no active projects recorded.")
            return {
                "answer": " ".join(parts),
                "context": ctx.to_dict(),
                "facts": facts,
                "inferences": [],
                "unknowns": list(ctx.unknowns),
                "model_used": False,
            }

        parts.append("Your active projects:")
        for proj in ctx.active_projects:
            marker = " (confirmed)" if proj.confirmed else " (unconfirmed)"
            parts.append(f"• {proj.name}{marker} — {proj.priority.value} priority")
            facts.append(f"Active project: {proj.name} ({proj.priority.value})")

        return {
            "answer": " ".join(parts),
            "context": ctx.to_dict(),
            "facts": facts,
            "inferences": [],
            "unknowns": list(ctx.unknowns),
            "model_used": False,
        }

    def _answer_commitments(self, owner_id: str, ctx: PersonalContext) -> Dict[str, Any]:
        parts: List[str] = []
        facts: List[str] = []

        owner_tasks = [t for t in ctx.active_tasks if t.source == TaskSource.OWNER_ASSIGNED.value]
        if not owner_tasks:
            parts.append("You have no owner-assigned commitments recorded.")
        else:
            parts.append("Your owner-assigned commitments:")
            for t in owner_tasks:
                parts.append(f"• {t.description} ({t.priority.value})")
                facts.append(f"Commitment: {t.description}")

        return {
            "answer": " ".join(parts),
            "context": ctx.to_dict(),
            "facts": facts,
            "inferences": [],
            "unknowns": list(ctx.unknowns),
            "model_used": False,
        }

    def _answer_dates(self, owner_id: str, ctx: PersonalContext) -> Dict[str, Any]:
        parts: List[str] = []
        facts: List[str] = []

        if not ctx.upcoming_dates:
            parts.append("You have no upcoming dates or deadlines recorded.")
        else:
            parts.append("Upcoming dates:")
            for d in ctx.upcoming_dates:
                marker = " (confirmed)" if d.confirmed else " (unconfirmed)"
                parts.append(f"• {d.title} — {d.date} ({d.date_type.value.lower()}){marker}")
                facts.append(f"Date: {d.title} on {d.date} ({d.date_type.value})")

        return {
            "answer": " ".join(parts),
            "context": ctx.to_dict(),
            "facts": facts,
            "inferences": [],
            "unknowns": list(ctx.unknowns),
            "model_used": False,
        }

    def _answer_blocked(self, owner_id: str, ctx: PersonalContext) -> Dict[str, Any]:
        blocked = self.get_blocked(owner_id)
        parts: List[str] = []
        facts: List[str] = []

        if not blocked:
            parts.append("No blocked items detected.")
        else:
            parts.append("Blocked items:")
            for b in blocked:
                parts.append(f"• {b['title']} — {b['reason']}")
                facts.append(f"Blocked: {b['title']} ({b['reason']})")

        return {
            "answer": " ".join(parts),
            "context": ctx.to_dict(),
            "facts": facts,
            "inferences": [],
            "unknowns": list(ctx.unknowns),
            "model_used": False,
        }

    def _answer_decisions(self, owner_id: str, ctx: PersonalContext) -> Dict[str, Any]:
        parts: List[str] = []
        facts: List[str] = []

        if not ctx.recent_decisions:
            parts.append("No recent decisions recorded.")
        else:
            parts.append("Recent decisions:")
            for dec in ctx.recent_decisions:
                parts.append(f"• {dec.statement}" + (f" ({dec.date})" if dec.date else ""))
                facts.append(f"Decision: {dec.statement}")

        return {
            "answer": " ".join(parts),
            "context": ctx.to_dict(),
            "facts": facts,
            "inferences": [],
            "unknowns": list(ctx.unknowns),
            "model_used": False,
        }

    def _answer_summary(self, owner_id: str, ctx: PersonalContext) -> Dict[str, Any]:
        parts: List[str] = []
        facts: List[str] = []
        inferences: List[str] = []

        parts.append("Here's a summary of your current work and personal goals:")

        if ctx.profile:
            parts.append(f"Profile: {ctx.profile.background[:200]}")
            facts.append("Personal profile is set")

        if ctx.active_goals:
            parts.append(f"Active goals ({len(ctx.active_goals)}):")
            for g in ctx.active_goals:
                parts.append(f"• {g.title} ({g.priority.value}, {int(g.progress * 100)}%)")
                facts.append(f"Goal: {g.title}")
        else:
            parts.append("No active goals recorded.")

        if ctx.active_projects:
            parts.append(f"Active projects ({len(ctx.active_projects)}):")
            for p in ctx.active_projects:
                parts.append(f"• {p.name} ({p.priority.value})")
                facts.append(f"Project: {p.name}")
        else:
            parts.append("No active projects recorded.")

        if ctx.active_tasks:
            parts.append(f"Active tasks ({len(ctx.active_tasks)}):")
            for t in ctx.active_tasks:
                parts.append(f"• {t.description} ({t.source.value})")
                facts.append(f"Task: {t.description}")
        else:
            parts.append("No active tasks recorded.")

        if ctx.upcoming_dates:
            parts.append(f"Upcoming dates ({len(ctx.upcoming_dates)}):")
            for d in ctx.upcoming_dates:
                parts.append(f"• {d.title} on {d.date}")

        blocked = self.get_blocked(owner_id)
        if blocked:
            parts.append("Blocked: " + ", ".join(b["title"] for b in blocked))
            inferences.append("Some items are blocked by dependencies or missing next actions.")

        return {
            "answer": " ".join(parts),
            "context": ctx.to_dict(),
            "facts": facts,
            "inferences": inferences,
            "unknowns": list(ctx.unknowns),
            "model_used": False,
        }

    def _answer_current_work(self, owner_id: str, ctx: PersonalContext) -> Dict[str, Any]:
        # Reuse existing work_context if available
        try:
            from core.v14.work_context import work_context_store
            wc = work_context_store.snapshot(owner_id)
            project = getattr(wc, "project", None) if wc else None
            current_task = getattr(wc, "current_task", None) if wc else None
        except Exception:
            project = None
            current_task = None

        parts: List[str] = []
        facts: List[str] = []

        if project:
            parts.append(f"You're currently working on: {project}")
            facts.append(f"Current work context: {project}")
        if current_task:
            parts.append(f"Current task: {current_task}")
            facts.append(f"Current task: {current_task}")

        if ctx.active_projects:
            parts.append("Recorded active projects: " + ", ".join(p.name for p in ctx.active_projects))
        if ctx.active_tasks:
            parts.append("Recorded active tasks: " + ", ".join(t.description for t in ctx.active_tasks))

        if not project and not current_task and not ctx.active_projects and not ctx.active_tasks:
            parts.append("I don't have current work context recorded for you.")
            ctx.unknowns.append("No current work context")

        return {
            "answer": " ".join(parts),
            "context": ctx.to_dict(),
            "facts": facts,
            "inferences": [],
            "unknowns": list(ctx.unknowns),
            "model_used": False,
        }

    # -- model-backed fallback ---------------------------------------------

    def _answer_with_model(self, owner_id: str, ctx: PersonalContext,
                           question: str) -> Dict[str, Any]:
        """Use local Ollama to synthesize an answer from personal context.

        Model output is clearly framed as reasoning, not verified fact.
        """
        context_summary = []
        for f in ctx.facts:
            context_summary.append(f"[FACT] {f}")
        for i in ctx.inferences:
            context_summary.append(f"[INFERENCE] {i}")
        for u in ctx.unknowns:
            context_summary.append(f"[UNKNOWN] {u}")

        prompt = (
            "You are DOOM's personal intelligence layer. Answer the owner's question using only the "
            "provided context. Clearly separate confirmed facts from inferences. Do not invent dates, "
            "projects, or tasks. If something is not in the context, say you don't know.\n\n"
            "CONTEXT:\n" + "\n".join(context_summary) +
            "\n\nQUESTION: " + question +
            "\n\nAnswer:"
        )

        model_text = _ollama_generate(prompt)
        if not model_text:
            model_text = (
                "I couldn't reach the local model to synthesize an answer. "
                "Here's what I know from your recorded context:\n" +
                "\n".join(ctx.facts) +
                ("\n\nInferences: " + "; ".join(ctx.inferences) if ctx.inferences else "") +
                ("\n\nUnknowns: " + "; ".join(ctx.unknowns) if ctx.unknowns else "")
            )

        # Flag model output as inference, not fact
        inferences = list(ctx.inferences)
        inferences.append("[MODEL] " + model_text)

        return {
            "answer": model_text,
            "context": ctx.to_dict(),
            "facts": list(ctx.facts),
            "inferences": inferences,
            "unknowns": list(ctx.unknowns),
            "model_used": True,
        }
