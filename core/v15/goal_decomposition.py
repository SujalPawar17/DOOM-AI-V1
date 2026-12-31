"""
DOOM V18.3.0 — Intelligent Goal Decomposition.

Converts high-level goals into structured, actionable milestone-based plans
using existing V15/V16 context and deterministic reasoning.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from core.v15.models import (
    PersonalGoal, PersonalProject, PersonalTask, GoalMilestone, GoalDecomposition,
    ItemPriority, MilestoneStatus, _now, _new_id,
)
from core.v15.store import personal_store
from core.v15.intelligence import PersonalIntelligenceEngine
from core.v15.priority import PriorityEngine
from core.v16.adaptive_learning import get_pattern_detection_engine


# ============================================================================
# Decomposition Templates (deterministic, goal-type specific)
# ============================================================================

# Common milestone templates by goal type
MILESTONE_TEMPLATES: Dict[str, List[Dict[str, Any]]] = {
    "PROFESSIONAL": [
        {"title": "Define scope and requirements", "order": 1, "estimated_days": 3},
        {"title": "Break down into tasks", "order": 2, "estimated_days": 2},
        {"title": "Execute core work", "order": 3, "estimated_days": 14},
        {"title": "Review and validate", "order": 4, "estimated_days": 3},
        {"title": "Document and handoff", "order": 5, "estimated_days": 2},
    ],
    "LEARNING": [
        {"title": "Gather resources and prerequisites", "order": 1, "estimated_days": 2},
        {"title": "Complete foundational modules", "order": 2, "estimated_days": 14},
        {"title": "Practice with exercises/projects", "order": 3, "estimated_days": 21},
        {"title": "Build capstone project", "order": 4, "estimated_days": 14},
        {"title": "Review and consolidate knowledge", "order": 5, "estimated_days": 7},
    ],
    "PERSONAL": [
        {"title": "Clarify desired outcome", "order": 1, "estimated_days": 1},
        {"title": "Identify first concrete step", "order": 2, "estimated_days": 1},
        {"title": "Establish routine/habit", "order": 3, "estimated_days": 21},
        {"title": "Track progress and adjust", "order": 4, "estimated_days": 30},
        {"title": "Achieve target outcome", "order": 5, "estimated_days": 0},
    ],
    "FINANCIAL": [
        {"title": "Assess current state", "order": 1, "estimated_days": 2},
        {"title": "Create budget/plan", "order": 2, "estimated_days": 3},
        {"title": "Implement changes", "order": 3, "estimated_days": 30},
        {"title": "Monitor and adjust", "order": 4, "estimated_days": 60},
        {"title": "Reach target", "order": 5, "estimated_days": 0},
    ],
    "SHORT_TERM": [
        {"title": "Clarify objective", "order": 1, "estimated_days": 1},
        {"title": "Identify immediate actions", "order": 2, "estimated_days": 1},
        {"title": "Execute actions", "order": 3, "estimated_days": 7},
        {"title": "Verify completion", "order": 4, "estimated_days": 1},
    ],
    "LONG_TERM": [
        {"title": "Define vision and milestones", "order": 1, "estimated_days": 3},
        {"title": "Complete first milestone", "order": 2, "estimated_days": 30},
        {"title": "Complete mid-term milestones", "order": 3, "estimated_days": 90},
        {"title": "Final push and completion", "order": 4, "estimated_days": 30},
    ],
}


# ============================================================================
# Goal Decomposition Engine
# ============================================================================

@dataclass
class DecompositionResult:
    """Result of a goal decomposition."""
    decomposition: GoalDecomposition
    milestones: List[Dict[str, Any]]  # suggested milestones with details
    suggested_tasks: List[Dict[str, Any]]  # template tasks for each milestone
    dependencies: List[Dict[str, str]]  # milestone dependencies
    reasoning: str  # human-readable explanation
    confidence: float


class GoalDecompositionEngine:
    """
    Decomposes high-level goals into structured milestone-based plans.

    Uses:
    - Goal type templates (deterministic)
    - Existing V15 context (projects, tasks, patterns)
    - V16 learned patterns (preferences, workflows)
    - Priority intelligence for sequencing

    Never executes. Only produces structured decomposition for owner review.
    """

    def __init__(self, store=None) -> None:
        self.store = store or personal_store
        self.pi_engine = PersonalIntelligenceEngine(store=self.store)
        self.priority_engine = PriorityEngine(store=self.store)
        self.pattern_engine = get_pattern_detection_engine()

    # -- Public API ---------------------------------------------------------

    def decompose_goal(
        self,
        owner_id: str,
        goal_id: str,
        use_templates: bool = True,
        use_patterns: bool = True,
    ) -> DecompositionResult:
        """
        Decompose a goal into milestones and actionable tasks.

        Args:
            owner_id: Owner identifier
            goal_id: Goal to decompose
            use_templates: Apply goal-type templates
            use_patterns: Use V16 learned patterns

        Returns:
            DecompositionResult with full decomposition
        """
        goal_raw = self.store.get_goal(owner_id, goal_id)
        if not goal_raw:
            raise ValueError(f"Goal {goal_id} not found for owner {owner_id}")

        goal = goal_raw  # keep as dict for flexibility

        # Get context for informed decomposition
        context = self.pi_engine.get_context(owner_id)
        priorities = self.pi_engine.get_priorities(owner_id)
        blocked = self.pi_engine.get_blocked(owner_id)

        # Build decomposition
        milestones = self._build_milestones(goal, context, use_templates)
        suggested_tasks = self._suggest_tasks(goal, milestones, context, priorities)
        dependencies = self._build_dependencies(milestones, blocked)
        reasoning = self._build_reasoning(goal, milestones, context)

        # Calculate confidence based on data availability
        confidence = self._calculate_confidence(goal, context, use_templates, use_patterns)

        decomposition = GoalDecomposition(
            decomposition_id=f"dec_{uuid.uuid4().hex[:12]}",
            goal_id=goal_id,
            owner_id=owner_id,
            title=f"Decomposition: {goal.get('title', '')}",
            summary=f"Decomposed '{goal.get('title', '')}' into {len(milestones)} milestones",
            milestones=[],  # will be populated after
            suggested_tasks=suggested_tasks,
            dependencies=dependencies,
            status="DRAFT",
            confidence=confidence,
            created_by="decomposition_engine",
        )

        # Convert milestones to GoalMilestone objects
        milestone_objs = []
        for i, ms in enumerate(milestones):
            milestone_objs.append(GoalMilestone(
                milestone_id=f"ms_{uuid.uuid4().hex[:12]}",
                goal_id=goal_id,
                title=ms["title"],
                description=ms.get("description", ""),
                status=MilestoneStatus.PENDING,
                order=ms.get("order", i + 1),
                target_date=ms.get("target_date"),
                task_ids=ms.get("task_ids", []),
                depends_on_milestone_ids=ms.get("depends_on_milestone_ids", []),
                evidence_items=[],
                confidence=ms.get("confidence", 0.7),
            ))

        decomposition.milestones = milestone_objs

        return DecompositionResult(
            decomposition=decomposition,
            milestones=milestones,
            suggested_tasks=suggested_tasks,
            dependencies=dependencies,
            reasoning=reasoning,
            confidence=confidence,
        )

    def save_decomposition(self, owner_id: str, result: DecompositionResult) -> str:
        """Save decomposition to store, including milestones as separate entities."""
        decomp_id = self.store.set_goal_decomposition(owner_id, result.decomposition.to_dict())
        
        # Also save milestones as separate entities for querying
        for milestone in result.decomposition.milestones:
            ms_dict = milestone.to_dict()
            ms_dict["owner_id"] = owner_id
            ms_dict["goal_id"] = result.decomposition.goal_id
            ms_dict["decomposition_id"] = result.decomposition.decomposition_id
            self.store.set_goal_milestone(owner_id, ms_dict)
        
        return decomp_id

    def get_saved_decomposition(self, owner_id: str, goal_id: str) -> Optional[DecompositionResult]:
        """Retrieve saved decomposition for a goal."""
        decomp_raw = self.store.get_goal_decomposition_by_goal(owner_id, goal_id)
        if not decomp_raw:
            return None

        # Reconstruct milestones
        milestones = [GoalMilestone.from_dict(m) for m in decomp_raw.get("milestones", [])]
        decomp_raw["milestones"] = milestones
        decomp = GoalDecomposition.from_dict(decomp_raw)

        return DecompositionResult(
            decomposition=decomp,
            milestones=[m.to_dict() for m in milestones],
            suggested_tasks=decomp.suggested_tasks,
            dependencies=decomp.dependencies,
            reasoning="",  # not stored
            confidence=decomp.confidence,
        )

    def update_milestone_status(
        self,
        owner_id: str,
        milestone_id: str,
        status: str,
        completion_evidence: str = "",
        evidence_items: Optional[List[str]] = None,
    ) -> bool:
        """Update a milestone's status."""
        ms_raw = self.store.get_goal_milestone(owner_id, milestone_id)
        if not ms_raw:
            return False

        ms_raw["status"] = status
        ms_raw["updated_at"] = time.time()
        if status == MilestoneStatus.COMPLETED.value:
            ms_raw["completed_at"] = time.time()
            ms_raw["completion_evidence"] = completion_evidence
        if evidence_items:
            ms_raw["evidence_items"] = list(set(ms_raw.get("evidence_items", []) + evidence_items))

        self.store.set_goal_milestone(owner_id, ms_raw)
        return True

    def get_milestone_progress(self, owner_id: str, goal_id: str) -> Dict[str, Any]:
        """Get milestone progress summary for a goal."""
        milestones = self.store.list_milestones_for_goal(owner_id, goal_id)
        if not milestones:
            return {"total": 0, "completed": 0, "in_progress": 0, "pending": 0, "blocked": 0}

        total = len(milestones)
        completed = sum(1 for m in milestones if m.get("status") == MilestoneStatus.COMPLETED.value)
        in_progress = sum(1 for m in milestones if m.get("status") == MilestoneStatus.IN_PROGRESS.value)
        pending = sum(1 for m in milestones if m.get("status") == MilestoneStatus.PENDING.value)
        blocked = sum(1 for m in milestones if m.get("status") == MilestoneStatus.BLOCKED.value)

        return {
            "total": total,
            "completed": completed,
            "in_progress": in_progress,
            "pending": pending,
            "blocked": blocked,
            "progress_pct": (completed / total * 100) if total > 0 else 0,
        }

    # -- Internal decomposition logic ---------------------------------------

    def _build_milestones(
        self,
        goal: Dict[str, Any],
        context: Any,
        use_templates: bool,
    ) -> List[Dict[str, Any]]:
        """Build milestone list for a goal."""
        goal_type = goal.get("goal_type", "SHORT_TERM")
        title = goal.get("title", "")
        target_date = goal.get("target_date")

        milestones = []

        if use_templates and goal_type in MILESTONE_TEMPLATES:
            template = MILESTONE_TEMPLATES[goal_type]
            for tmpl in template:
                ms = {
                    "title": tmpl["title"],
                    "description": f"{tmpl['title']} for goal: {title}",
                    "order": tmpl["order"],
                    "estimated_days": tmpl.get("estimated_days", 7),
                    "task_ids": [],
                    "depends_on_milestone_ids": [],
                    "confidence": 0.8,
                }
                # Calculate target date if goal has target date
                if target_date and tmpl.get("estimated_days", 0) > 0:
                    try:
                        from datetime import datetime, timedelta
                        base = datetime.fromisoformat(target_date[:10])
                        ms_date = base - timedelta(days=sum(t.get("estimated_days", 0) for t in template[:tmpl["order"]]))
                        ms["target_date"] = ms_date.date().isoformat()
                    except Exception:
                        pass
                milestones.append(ms)

        # If no template or goal type not found, create generic milestones
        if not milestones:
            milestones = [
                {"title": "Define scope and requirements", "order": 1, "estimated_days": 3, "task_ids": [], "depends_on_milestone_ids": [], "confidence": 0.7},
                {"title": "Break down into actionable tasks", "order": 2, "estimated_days": 2, "task_ids": [], "depends_on_milestone_ids": [], "confidence": 0.7},
                {"title": "Execute core work", "order": 3, "estimated_days": 14, "task_ids": [], "depends_on_milestone_ids": [], "confidence": 0.6},
                {"title": "Review and validate", "order": 4, "estimated_days": 3, "task_ids": [], "depends_on_milestone_ids": [], "confidence": 0.7},
                {"title": "Complete and verify", "order": 5, "estimated_days": 2, "task_ids": [], "depends_on_milestone_ids": [], "confidence": 0.7},
            ]

        # Add dependency chain (each milestone depends on previous)
        for i in range(1, len(milestones)):
            milestones[i]["depends_on_milestone_ids"] = [f"ms_{i}"]  # will be resolved after creation

        return milestones

    def _suggest_tasks(
        self,
        goal: Dict[str, Any],
        milestones: List[Dict[str, Any]],
        context: Any,
        priorities: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """Suggest concrete tasks for each milestone."""
        tasks = []

        # Use existing tasks linked to goal as starting point
        existing_tasks = []
        for t in context.active_tasks:
            # Handle both dict and PersonalTask objects
            task_goal_id = t.goal_id if hasattr(t, 'goal_id') else t.get("goal_id")
            task_status = t.status if hasattr(t, 'status') else t.get("status")
            if task_goal_id == goal.get("goal_id") and task_status == "ACTIVE":
                existing_tasks.append(t)

        for ms in milestones:
            ms_order = ms.get("order", 1)
            ms_title = ms.get("title", "")

            # Generate template tasks for this milestone
            ms_tasks = self._generate_tasks_for_milestone(ms, goal)

            # Add existing tasks that match this milestone
            for task in existing_tasks:
                # Handle both dict and PersonalTask objects
                task_desc = task.description if hasattr(task, 'description') else task.get("description", "")
                task_priority = task.priority if hasattr(task, 'priority') else task.get("priority", "MEDIUM")
                task_est = task.estimated_duration_minutes if hasattr(task, 'estimated_duration_minutes') else task.get("estimated_duration_minutes")
                task_deps = task.dependencies if hasattr(task, 'dependencies') else task.get("dependencies", [])
                task_id = task.task_id if hasattr(task, 'task_id') else task.get("task_id")

                tasks.append({
                    "title": task_desc,
                    "milestone_order": ms_order,
                    "milestone_title": ms_title,
                    "task_id": task_id,
                    "priority": task_priority,
                    "estimated_minutes": task_est,
                    "dependencies": task_deps,
                    "source": "existing",
                    "description": task_desc,
                })

            for t in ms_tasks:
                tasks.append({
                    "title": t,
                    "milestone_order": ms_order,
                    "milestone_title": ms_title,
                    "priority": "MEDIUM",
                    "estimated_minutes": 60,
                    "dependencies": [],
                    "source": "suggested",
                    "description": f"{t} (for milestone: {ms_title})",
                })

        return tasks

    def _generate_tasks_for_milestone(self, milestone: Dict[str, Any], goal: Dict[str, Any]) -> List[str]:
        """Generate template task titles for a milestone."""
        ms_title = milestone.get("title", "").lower()

        if "define" in ms_title or "scope" in ms_title or "clarify" in ms_title:
            return [
                "Write goal specification document",
                "Identify success criteria",
                "List assumptions and constraints",
            ]
        elif "break down" in ms_title or "task" in ms_title:
            return [
                "List all required subtasks",
                "Estimate effort for each subtask",
                "Identify dependencies between subtasks",
            ]
        elif "execute" in ms_title or "core work" in ms_title or "implement" in ms_title:
            return [
                "Execute primary work items",
                "Track progress daily",
                "Address blockers as they arise",
            ]
        elif "review" in ms_title or "validate" in ms_title:
            return [
                "Review completed work against criteria",
                "Run validation tests/checks",
                "Document findings",
            ]
        elif "complete" in ms_title or "verify" in ms_title or "document" in ms_title:
            return [
                "Verify all success criteria met",
                "Document lessons learned",
                "Archive or handoff deliverables",
            ]
        elif "resource" in ms_title or "prerequisite" in ms_title:
            return [
                "Identify required resources",
                "Acquire or access resources",
                "Validate resource availability",
            ]
        elif "routine" in ms_title or "habit" in ms_title:
            return [
                "Define daily/weekly routine",
                "Set up tracking system",
                "Establish accountability",
            ]
        else:
            return [
                f"Complete {ms_title.lower()}",
                "Verify progress",
                "Update stakeholders",
            ]

    def _build_dependencies(
        self,
        milestones: List[Dict[str, Any]],
        blocked: List[Dict[str, Any]],
    ) -> List[Dict[str, str]]:
        """Build milestone dependencies."""
        deps = []

        # Sequential dependency chain
        for i in range(1, len(milestones)):
            deps.append({
                "from": f"ms_{i}",
                "to": f"ms_{i+1}",
                "type": "SEQUENTIAL",
                "reason": f"Milestone {i+1} requires completion of milestone {i}",
            })

        # Add blocked task dependencies
        for b in blocked:
            if b.get("kind") == "task":
                deps.append({
                    "from": f"task_{b.get('id', '')}",
                    "to": "dependent_milestones",
                    "type": "BLOCKED",
                    "reason": b.get("reason", "Blocked by dependency"),
                })

        return deps

    def _build_reasoning(
        self,
        goal: Dict[str, Any],
        milestones: List[Dict[str, Any]],
        context: Any,
    ) -> str:
        """Build human-readable reasoning for the decomposition."""
        lines = []
        lines.append(f"Goal: {goal.get('title', 'Unknown')}")
        lines.append(f"Type: {goal.get('goal_type', 'Unknown')}")
        lines.append(f"Priority: {goal.get('priority', 'Unknown')}")
        lines.append(f"Decomposed into {len(milestones)} milestones:")

        for ms in milestones:
            days = ms.get("estimated_days", 0)
            dep = " (depends on previous)" if ms.get("depends_on_milestone_ids") else ""
            lines.append(f"  {ms.get('order', '?')}. {ms.get('title', 'Unknown')} (~{days} days){dep}")

        total_days = sum(m.get("estimated_days", 0) for m in milestones)
        lines.append(f"\nEstimated total duration: {total_days} days")

        if goal.get("target_date"):
            lines.append(f"Target date: {goal['target_date']}")

        if context.active_tasks:
            related = []
            for t in context.active_tasks:
                task_goal_id = t.goal_id if hasattr(t, 'goal_id') else t.get("goal_id")
                if task_goal_id == goal.get("goal_id"):
                    related.append(t)
            if related:
                lines.append(f"\nLeverages {len(related)} existing active task(s).")

        return "\n".join(lines)

    def _calculate_confidence(
        self,
        goal: Dict[str, Any],
        context: Any,
        use_templates: bool,
        use_patterns: bool,
    ) -> float:
        """Calculate confidence in decomposition quality."""
        confidence = 0.5  # base

        if use_templates and goal.get("goal_type") in MILESTONE_TEMPLATES:
            confidence += 0.2

        if context.active_tasks:
            related = []
            for t in context.active_tasks:
                task_goal_id = t.goal_id if hasattr(t, 'goal_id') else t.get("goal_id")
                if task_goal_id == goal.get("goal_id"):
                    related.append(t)
            if related:
                confidence += 0.1

        if use_patterns:
            confidence += 0.1

        if goal.get("target_date"):
            confidence += 0.1

        if goal.get("description"):
            confidence += 0.05

        return min(1.0, confidence)


# Convenience function
def decompose_goal(
    owner_id: str,
    goal_id: str,
    use_templates: bool = True,
    use_patterns: bool = True,
    store=None,
) -> DecompositionResult:
    """Convenience function to decompose a goal."""
    engine = GoalDecompositionEngine(store=store)
    return engine.decompose_goal(owner_id, goal_id, use_templates, use_patterns)