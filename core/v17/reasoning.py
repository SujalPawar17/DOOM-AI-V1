"""
DOOM V17.0 — Advanced Reasoning & Decision Intelligence: reasoning engine.

Core reasoning pipeline that understands problems, evaluates alternatives,
analyzes risks, and produces evidence-backed recommendations using V15/V16/V16.1 context.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from core.v15.models import (  # noqa: F811,F401
    PersonalProfile, PersonalGoal, PersonalProject, PersonalTask,
    PersonalDecision, PersonalDate, ProactiveInsight,
    EvidenceSource, ItemStatus, ItemPriority, GoalType, TaskSource,
    DateType, DecisionStatus, InsightType, InsightSeverity, InsightStatus,
    _now as _v15_now,
)
from core.v17.context_builder import (
    ContextBuilder,
    ReasoningContext as RC,
    _priority_base_score,
    _deadline_bonus,
    _urgency_label,
)
from core.v15.store import personal_store as v15_store  # noqa: F811,F401
from core.v16.store import get_v16_store  # noqa: F811,F401
from core.v16.models import MemoryRecord, MemoryType, _now as _v16_now  # noqa: F811,F401
from core.v16.adaptive_learning import PatternDetectionEngine, BehavioralPattern as V16BehavioralPattern  # noqa: F811,F401
from core.v14.approvals import approvals_enabled  # noqa: F811,F401

# Note: V17-relative imports (ContextBuilder, ReasoningContext, etc.) are
# done lazily inside methods to avoid circular imports during module loading.
# They are available from the core.v17 package after initialization.


def _enum_value(value: Any) -> Any:
    return value.value if hasattr(value, "value") else value


# ============================================================================
# V17 Reasoning Engine
# ============================================================================

class V17ReasoningEngine:
    """
    Advanced Reasoning & Decision Intelligence engine for DOOM V17.0.

    The complete reasoning pipeline:

    User Request
    → Intent and Problem Understanding
    → Context Collection (V15/V16/V16.1)
    → Memory Retrieval
    → Evidence Validation
    → Situation Analysis
    → Goal and Priority Evaluation
    → Alternative Generation
    → Risk and Consequence Analysis
    → Decision Evaluation
    → Recommendation
    → Optional Action Plan
    → Owner Approval via V14 infrastructure
    → Existing ActionEngine execution
    → Independent Verification
    → Learning from Verified Outcome
    """

    def __init__(self, owner_id: str, reasoning_mode: str = "STANDARD") -> None:
        self.owner_id = owner_id
        self.reasoning_mode = reasoning_mode
        self.v15_store = v15_store
        self.v16_store = get_v16_store()
        self._lock = __import__("threading").RLock()

    # -- Pipeline entry point --

    def reason(self, user_request: str, reasoning_mode: Optional[str] = None) -> Dict[str, Any]:
        """Execute the full reasoning pipeline for a user request."""
        mode = reasoning_mode or self.reasoning_mode
        with self._lock:
            return self._execute_pipeline(user_request, mode)

    def _execute_pipeline(self, user_request: str, mode: str) -> Dict[str, Any]:
        """Execute the full reasoning pipeline steps."""
        from core.v17.context_builder import ContextBuilder, ReasoningContext

        mode_enum = self._string_to_mode(mode)

        # Step 1: Intent and Problem Understanding
        problem_understanding = self._understand_problem(user_request, mode_enum)

        # Step 2: Context Collection
        ctx_builder = ContextBuilder(self.owner_id)
        context = ctx_builder.build_context(mode)

        # Step 3: Memory Retrieval
        memories = self._retrieve_memories(context, mode_enum)

        # Step 4: Evidence Validation
        evidence = self._validate_evidence(context, memories)

        # Step 5: Situation Analysis
        situation = self._analyze_situation(context, evidence, mode_enum)

        # Step 6: Goal and Priority Evaluation
        goal_eval = self._evaluate_goals_and_priorities(situation, context, mode_enum)

        # Step 7: Alternative Generation
        alternatives = self._generate_alternatives(goal_eval, context, mode_enum)

        # Step 8: Risk and Consequence Analysis
        risks = self._analyze_risks(alternatives, context, mode_enum)

        # Step 9: Decision Evaluation
        evaluation = self._evaluate_decisions(alternatives, risks, context, mode_enum)

        # Step 10: Recommendation
        recommendation = self._generate_recommendation(evaluation, context, mode_enum)

        # Step 11: Optional Action Plan
        action_plan = self._prepare_action_plan(recommendation, context, mode_enum)

        # Step 12: Compile result
        result = {
            "user_request": user_request,
            "mode": mode_enum,
            "problem_understanding": problem_understanding,
            "context_summary": self._summarize_context(context),
            "situation_analysis": situation,
            "goal_progress": context.goal_progress,
            "priority_intelligence": context.priority_intelligence,
            "proactive_insights": context.proactive_insights,
            "alternatives": alternatives,
            "risks": risks,
            "evaluation": evaluation,
            "recommendation": recommendation,
            "action_plan": action_plan,
            "reasoning_evidence": self._gather_evidence(context, memories, evaluation),
            "model_used": mode_enum != "FAST",
        }

        return result

    # -- Step 1: Intent and Problem Understanding --

    def _understand_problem(self, user_request: str, mode: str) -> Dict[str, Any]:
        """Understand the user's objective and the actual problem behind the request."""
        q_lower = user_request.lower().strip()

        # Extract intent
        intent = "unknown"
        if any(w in q_lower for w in ("focus", "prioritize", "what should i work on")):
            intent = "prioritization"
        elif any(w in q_lower for w in ("decide", "choice", "better approach")):
            intent = "decision"
        elif any(w in q_lower for w in ("risk", "what could go wrong")):
            intent = "risk_analysis"
        elif any(w in q_lower for w in ("goal", "long-term", "project")):
            intent = "goal_reflection"
        elif any(w in q_lower for w in ("explain", "why", "overview")):
            intent = "explanation"
        elif any(w in q_lower for w in ("help", "analyze", "situation")):
            intent = "analysis"

        # Extract key entities (goals, projects, tasks mentioned)
        mentioned_entities = self._extract_entities(user_request)

        # Extract constraints implicit in the request
        constraints = self._extract_constraints(user_request)

        return {
            "intent": intent,
            "user_request": user_request,
            "mentioned_entities": mentioned_entities,
            "constraints": constraints,
            "raw_text": user_request,
        }

    def _extract_entities(self, text: str) -> List[str]:
        """Extract goal IDs, project IDs, task IDs mentioned in text."""
        entities = []
        import re
        patterns = re.findall(r'(?:project|goal|task)[\s#]*(\w+)', text, re.IGNORECASE)
        entities.extend(patterns)
        return list(set(entities))

    def _extract_constraints(self, text: str) -> List[str]:
        """Extract implicit constraints from the user request."""
        constraints = []
        q_lower = text.lower()
        if "deadline" in q_lower or "due" in q_lower:
            constraints.append("deadline-sensitive")
        if "budget" in q_lower or "cost" in q_lower:
            constraints.append("cost-constrained")
        if "time" in q_lower:
            constraints.append("time-constrained")
        if "blocked" in q_lower or "depend" in q_lower:
            constraints.append("dependency-blocked")
        if "quality" in q_lower or "best" in q_lower:
            constraints.append("quality-focused")
        return constraints

    # -- Step 2: Context Collection -- (handled by ContextBuilder)

    # -- Step 3: Memory Retrieval --

    def _retrieve_memories(self, context: ReasoningContext, mode: str) -> List[Dict[str, Any]]:
        """Retrieve relevant memories based on the reasoning context."""
        memories: List[Dict[str, Any]] = []

        # Extract relevant goal and project IDs from context
        relevant_goal_ids: List[str] = []
        relevant_project_ids: List[str] = []

        # Collect goal and project IDs from context
        for g in context.active_goals:
            if g.goal_id:
                relevant_goal_ids.append(g.goal_id)
        for p in context.active_projects:
            if p.project_id:
                relevant_project_ids.append(p.project_id)

        # V16 memories - consolidated memories
        v16_memories = context.v16_memories

        # Filter memories by relevance to active goals/projects
        for mem in v16_memories:
            mem_tags = mem.get("tags", [])
            mem_project = mem.get("project_id", "")
            mem_goal = mem.get("goal_id", "")

            # Include if tags reference relevant entities
            if any(t in relevant_goal_ids + relevant_project_ids for t in mem_tags):
                memories.append(mem)
            elif mem_project in relevant_project_ids:
                memories.append(mem)
            elif mem_goal in relevant_goal_ids:
                memories.append(mem)

        # Also include V15 facts and inferences
        for fact in context.facts:
            if fact not in [m.get("title", "") for m in memories]:
                memories.append({
                    "memory_id": f"fact_{hashlib.sha256(fact.encode()).hexdigest()[:8]}",
                    "owner_id": self.owner_id,
                    "title": fact,
                    "summary": fact,
                    "content": fact,
                    "tags": ["fact"],
                    "project_id": "",
                    "goal_id": "",
                    "confidence": 0.8,
                    "created_at": time.time(),
                    "access_count": 0,
                    "last_accessed": 0,
                    "verification_status": "verified",
                })

        # If no specific memories matched, return what we have
        return memories

    # -- Step 4: Evidence Validation --

    def _validate_evidence(self, context: ReasoningContext, memories: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Validate evidence from retrieved memories and context."""
        evidence = {
            "confirmed_facts": [],
            "supported_inferences": [],
            "unsupported_claims": [],
            "memory_provenance": [],
        }

        # Validate facts from V15 context
        for fact in context.facts:
            evidence["confirmed_facts"].append({
                "text": fact,
                "source": "V15_context",
                "verified": True,
            })

        # Validate memories - check provenance
        for mem in memories:
            mem_id = mem.get("memory_id", "")
            mem_owner = mem.get("owner_id", "")
            mem_tags = mem.get("tags", [])

            evidence["memory_provenance"].append({
                "memory_id": mem_id,
                "owner_id": mem_owner,
                "tags": mem_tags,
                "source": "V16_store",
                "verified": mem_owner == self.owner_id,
            })

            # If memory has confidence, treat as supported inference
            confidence = mem.get("confidence", 0.5)
            if confidence >= 0.7:
                inference_text = mem.get("title", "") + ": " + mem.get("summary", "")
                evidence["supported_inferences"].append({
                    "text": inference_text,
                    "memory_id": mem_id,
                    "confidence": confidence,
                })

        return evidence

    # -- Step 5: Situation Analysis --

    def _analyze_situation(self, context: ReasoningContext, evidence: Dict[str, Any],
                           mode: str) -> Dict[str, Any]:
        """Analyze the current situation based on context and evidence."""
        # Count active items
        n_goals = len(context.active_goals)
        n_projects = len(context.active_projects)
        n_tasks = len(context.active_tasks)
        n_upcoming = len(context.upcoming_dates)

        # Identify blocking items using all recorded tasks (completed deps included)
        all_task_by_id: Dict[str, Any] = {}
        try:
            for raw_task in (self.v15_store.list_tasks(self.owner_id) or []):
                if isinstance(raw_task, dict) and raw_task.get("task_id"):
                    all_task_by_id[str(raw_task["task_id"])] = raw_task
        except Exception:
            all_task_by_id = {}

        blocked_tasks = []
        for task in context.active_tasks:
            deps = getattr(task, 'dependencies', None) or []
            for dep_id in deps:
                dep_key = str(dep_id)
                dep = all_task_by_id.get(dep_key)
                dep_status = str(_enum_value(dep.get("status", "ACTIVE"))).upper() if dep else "MISSING"
                if dep_status in ("COMPLETED", "DONE", "SUCCESS"):
                    continue
                blocked_tasks.append({
                    "task_id": getattr(task, "task_id", ""),
                    "title": getattr(task, "description", ""),
                    "blocked_by": dep_key,
                    "reason": (
                        f"Dependency {dep_key} not found"
                        if dep is None else f"Dependency {dep_key} is {dep_status}"
                    ),
                })

        # Identify conflicts - contradictory priorities
        high_priority_count = 0
        for task in context.active_tasks:
            if str(_enum_value(getattr(task, 'priority', None))).upper() in ("HIGH", "CRITICAL"):
                high_priority_count += 1
        for goal in context.active_goals:
            if str(_enum_value(getattr(goal, 'priority', None))).upper() in ("HIGH", "CRITICAL"):
                high_priority_count += 1
        for project in context.active_projects:
            if str(_enum_value(getattr(project, 'priority', None))).upper() in ("HIGH", "CRITICAL"):
                high_priority_count += 1

        # Check for upcoming deadlines
        urgent_deadlines = []
        for d in context.upcoming_dates[:10]:  # Limit
            if getattr(d, "confirmed", False):
                days = self._days_until_deadline(getattr(d, "date", None))
                if days is not None and days <= 7:
                    urgent_deadlines.append({
                        "title": getattr(d, "title", ""),
                        "deadline": d.date,
                        "days_until": days,
                    })

        situation = {
            "active_goals_count": n_goals,
            "active_projects_count": n_projects,
            "active_tasks_count": n_tasks,
            "upcoming_deadlines_count": n_upcoming,
            "blocked_tasks": blocked_tasks[:5],
            "high_priority_items": high_priority_count,
            "urgent_deadlines": len(urgent_deadlines),
            "confirmed_facts_count": len(evidence["confirmed_facts"]),
            "supported_inferences_count": len(evidence["supported_inferences"]),
            "context_gaps": self._identify_context_gaps(context),
        }

        return situation

    def _days_until_deadline(self, deadline: Optional[str]) -> Optional[int]:
        """Parse deadline and return days until."""
        if not deadline:
            return None
        try:
            from core.v15.intelligence import _parse_iso_date
            ts = _parse_iso_date(deadline)
            if ts is None:
                return None
            now_ts = time.time()
            return int((ts - now_ts) // 86400)
        except Exception:
            return None

    def _identify_context_gaps(self, context: ReasoningContext) -> List[str]:
        """Identify gaps in the available context."""
        gaps = []
        if not context.profile:
            gaps.append("No personal profile recorded")
        if not context.active_goals:
            gaps.append("No active goals recorded")
        if not context.active_projects:
            gaps.append("No active projects recorded")
        if not context.active_tasks:
            gaps.append("No active tasks recorded")
        if not context.upcoming_dates:
            gaps.append("No upcoming deadlines recorded")
        if not context.recent_decisions:
            gaps.append("No recent decisions recorded")
        if not context.learned_preferences:
            gaps.append("No learned preferences recorded")
        if not context.behavioral_patterns:
            gaps.append("No behavioral patterns detected")
        return gaps

    # -- Step 6: Goal and Priority Evaluation --

    def _evaluate_goals_and_priorities(self, situation: Dict[str, Any],
                                       context: ReasoningContext, mode: str) -> Dict[str, Any]:
        """Evaluate goals and priorities based on the current situation.

        V18.2.0: incorporates goal progress, dependency analysis and numeric
        priority intelligence. V18.2.1: applies related active insights.
        V18.2.2: preserves adaptive priority scores and explainability.
        """
        try:
            from core.v15.intelligence import PersonalIntelligenceEngine
            priorities = PersonalIntelligenceEngine(
                store=self.v15_store
            ).get_priorities(self.owner_id)
        except Exception:
            priorities = []

        goal_progress = getattr(context, "goal_progress", {}) or {}
        priority_intel = getattr(context, "priority_intelligence", {}) or {}
        proactive_insights = getattr(context, "proactive_insights", []) or []

        enriched_priorities: List[Dict[str, Any]] = []
        for raw_priority in priorities or []:
            if not isinstance(raw_priority, dict):
                continue
            status = str(_enum_value(raw_priority.get("status")) or "ACTIVE").upper()
            if status != "ACTIVE":
                continue

            item = dict(raw_priority)
            kind = str(item.get("kind") or "").lower()
            if not kind:
                if item.get("task_id"):
                    kind = "task"
                elif item.get("goal_id"):
                    kind = "goal"
                elif item.get("project_id"):
                    kind = "project"
            item["kind"] = kind

            pid = str(
                item.get("id")
                or item.get("goal_id")
                or item.get("task_id")
                or item.get("project_id")
                or ""
            )
            if not pid:
                continue
            item["id"] = pid
            item["title"] = item.get("title") or item.get("description") or pid

            goal_id = str(item.get("goal_id")) if item.get("goal_id") else None
            progress_key = pid if kind == "goal" else goal_id
            if progress_key and isinstance(goal_progress.get(progress_key), dict):
                gp = dict(goal_progress[progress_key])
                item["goal_progress"] = gp
                if kind == "goal":
                    item["progress_pct"] = gp.get(
                        "progress_pct", item.get("progress_pct", 0)
                    )
                    item["goal_progress_status"] = gp.get("status")
                    item["blocked_tasks"] = gp.get("blocked_tasks", 0)
                    item["dependency_issues"] = len(
                        gp.get("dependency_issues", []) or []
                    )

            pi_data = priority_intel.get(pid)
            if isinstance(pi_data, dict) and pi_data:
                item["priority_analysis"] = dict(pi_data)
                for key in (
                    "priority_score",
                    "base_priority_score",
                    "adaptive_adjustment",
                    "adaptive_reasons",
                    "adaptive_preference_ids",
                    "urgency",
                    "rationale",
                    "goal_type",
                    "deadline_aware",
                    "days_until",
                    "deadline",
                ):
                    if key in pi_data:
                        item[key] = pi_data[key]

            try:
                base_score = float(item.get("base_priority_score"))
            except (TypeError, ValueError):
                base_score = _priority_base_score(
                    item.get("priority")
                ) + _deadline_bonus(item.get("days_until"))
            item["base_priority_score"] = round(base_score, 4)

            try:
                priority_score = float(item.get("priority_score"))
            except (TypeError, ValueError):
                priority_score = base_score + float(
                    item.get("adaptive_adjustment", 0.0) or 0.0
                )
            item["priority_score"] = round(priority_score, 4)
            if not item.get("urgency"):
                item["urgency"] = _urgency_label(
                    item.get("days_until"), item.get("priority")
                )

            enriched_priorities.append(item)

        type_multipliers = {
            "TASK_BLOCKED": 1.20,
            "GOAL_NO_NEXT_ACTION": 1.15,
            "PRIORITY_REVIEW": 1.05,
            "DEADLINE_APPROACHING": 1.10,
            "COMMITMENT_CONFLICT": 1.00,
        }
        severity_factors = {
            "CRITICAL": 1.15,
            "HIGH": 1.10,
            "MEDIUM": 1.05,
            "LOW": 1.00,
        }

        shifts_by_target: Dict[str, Dict[str, Any]] = {}
        for insight in proactive_insights:
            if not isinstance(insight, dict):
                continue
            insight_type = str(
                _enum_value(insight.get("insight_type")) or ""
            ).upper()
            if insight_type not in type_multipliers:
                continue
            severity = str(_enum_value(insight.get("severity")) or "LOW").upper()
            factor = type_multipliers[insight_type] * severity_factors.get(
                severity, 1.0
            )
            target_ids = set()
            for field_name in (
                "related_entity_id", "goal_id", "task_id", "project_id"
            ):
                value = insight.get(field_name)
                if value:
                    target_ids.add(str(value))
            if not target_ids:
                continue
            insight_id = str(insight.get("insight_id") or "")
            for target_id in target_ids:
                entry = shifts_by_target.setdefault(target_id, {
                    "factor": 1.0,
                    "types": set(),
                    "ids": set(),
                })
                entry["factor"] = max(float(entry["factor"]), factor)
                entry["types"].add(insight_type)
                if insight_id:
                    entry["ids"].add(insight_id)

        for item in enriched_priorities:
            target_ids = {str(item.get("id", ""))}
            for key in ("goal_id", "project_id"):
                if item.get(key):
                    target_ids.add(str(item[key]))
            gp = item.get("goal_progress")
            if isinstance(gp, dict) and gp.get("goal_id"):
                target_ids.add(str(gp["goal_id"]))
            matched = [
                shifts_by_target[tid]
                for tid in target_ids
                if tid and tid in shifts_by_target
            ]
            if not matched:
                continue
            factor = max(float(m["factor"]) for m in matched)
            applied_types = sorted(set().union(*(m["types"] for m in matched)))
            insight_ids = sorted(set().union(*(m["ids"] for m in matched)))
            base_for_insight = float(item.get("priority_score", 0.0) or 0.0)
            adjusted_score = round(base_for_insight * factor, 4)
            item["insight_adjustment"] = round(
                adjusted_score - base_for_insight, 4
            )
            item["insight_multiplier"] = round(factor, 4)
            item["insights_applied"] = applied_types
            item["related_insight_ids"] = insight_ids
            item["priority_score"] = adjusted_score
            rationale = str(item.get("rationale") or "").strip()
            insight_suffix = f"insight: {', '.join(applied_types)}"
            item["rationale"] = (
                f"{rationale} | {insight_suffix}" if rationale else insight_suffix
            )

        def _sort_tuple(value: Any) -> Tuple[float, ...]:
            if isinstance(value, (list, tuple)):
                return tuple(
                    float(part) if isinstance(part, (int, float)) else 9999.0
                    for part in value
                )
            return (9999.0, 9999.0, 1.0)

        enriched_priorities.sort(key=lambda p: (
            -float(p.get("priority_score", 0.0) or 0.0),
            _sort_tuple(p.get("sort_key")),
            str(p.get("kind", "")),
            str(p.get("id", "")),
        ))

        top_priority = enriched_priorities[0] if enriched_priorities else None
        mode_name = str(_enum_value(mode) or "STANDARD").upper()
        result: Dict[str, Any] = {
            "all_priorities": enriched_priorities,
            "top_priority": top_priority,
            "situation": situation,
            "goal_progress": goal_progress,
            "priority_intelligence": priority_intel,
            "active_insight_count": len(proactive_insights),
        }
        if mode_name != "FAST":
            result["context_gaps"] = list(getattr(context, "unknowns", []) or [])
        return result

    # -- Step 7: Alternative Generation --

    def _generate_alternatives(self, goal_eval: Dict[str, Any],
                               context: ReasoningContext, mode: str) -> List[Dict[str, Any]]:
        """Generate alternative courses of action."""
        alternatives: List[Dict[str, Any]] = []

        # Get the top priority if available
        top_priority = goal_eval.get("top_priority")
        all_priorities = goal_eval.get("all_priorities", [])

        if not top_priority and not all_priorities:
            return self._generate_generic_alternatives(context, mode)

        # If we have a top priority, generate alternatives around it
        if top_priority:
            title = top_priority.get("title", "Priority task")
            kind = top_priority.get("kind", "task")

            # Alternative 1: Continue with current approach
            alternatives.append({
                "alternative_id": f"alt_{uuid.uuid4().hex[:12]}",
                "title": f"Continue with: {title}",
                "description": "Proceed with the current approach to this priority.",
                "kind": kind,
                "category": "continue",
            })

            # Alternative 2: Defer to later
            alternatives.append({
                "alternative_id": f"alt_{uuid.uuid4().hex[:12]}",
                "title": f"Defer {title} to later",
                "description": "Postpone this priority to a later time when other commitments are reduced.",
                "kind": "defer",
                "category": "defer",
            })

            # Alternative 3: Break into smaller steps
            alternatives.append({
                "alternative_id": f"alt_{uuid.uuid4().hex[:12]}",
                "title": f"Break {title} into smaller steps",
                "description": "Decompose this priority into manageable sub-tasks.",
                "kind": "break_down",
                "category": "break_down",
            })

            # If we have multiple priorities, add more alternatives
            if all_priorities and len(all_priorities) > 1:
                second = all_priorities[1]
                alternatives.append({
                    "alternative_id": f"alt_{uuid.uuid4().hex[:12]}",
                    "title": f"Focus on: {second.get('title', 'next priority')}",
                    "description": "Shift focus to the next recorded priority.",
                    "kind": "shift_focus",
                    "category": "shift_focus",
                })

        # Mode-specific additional alternatives
        if mode == "DEEP":
            if top_priority:
                alternatives.append({
                    "alternative_id": f"alt_{uuid.uuid4().hex[:12]}",
                    "title": f"Research before deciding on: {top_priority.get('title', '')}",
                    "description": "Gather more information and evidence before making a decision.",
                    "kind": "research",
                    "category": "research",
                })
                alternatives.append({
                    "alternative_id": f"alt_{uuid.uuid4().hex[:12]}",
                    "title": f"Consult available records about: {top_priority.get('title', '')}",
                    "description": "Search V16 memory for similar past situations and outcomes.",
                    "kind": "consult_history",
                    "category": "consult_history",
                })

        return alternatives

    def _generate_generic_alternatives(self, context: ReasoningContext, mode: str) -> List[Dict[str, Any]]:
        """Generate generic alternatives when no specific context is available."""
        alternatives: List[Dict[str, Any]] = []

        if mode == "FAST":
            alternatives.append({
                "alternative_id": f"alt_{uuid.uuid4().hex[:12]}",
                "title": "Review your recorded priorities",
                "description": "Check what goals, projects, and tasks you have recorded.",
                "kind": "review_priorities",
                "category": "review",
            })
        elif mode == "STANDARD":
            alternatives.extend([
                {
                    "alternative_id": f"alt_{uuid.uuid4().hex[:12]}",
                    "title": "Review active goals and projects",
                    "description": "Check what you're currently working toward.",
                    "kind": "review_goals",
                    "category": "review",
                },
                {
                    "alternative_id": f"alt_{uuid.uuid4().hex[:12]}",
                    "title": "Check for blocked or dependent tasks",
                    "description": "Identify items waiting on dependencies.",
                    "kind": "check_blocked",
                    "category": "review",
                },
            ])
        elif mode == "DEEP":
            alternatives.extend([
                {
                    "alternative_id": f"alt_{uuid.uuid4().hex[:12]}",
                    "title": "Review recent decisions and outcomes",
                    "description": "Look at what decisions were made and their results.",
                    "kind": "review_decisions",
                    "category": "review",
                },
                {
                    "alternative_id": f"alt_{uuid.uuid4().hex[:12]}",
                    "title": "Search V16 memories for similar situations",
                    "description": "Find past similar situations and their outcomes.",
                    "kind": "search_memories",
                    "category": "research",
                },
                {
                    "alternative_id": f"alt_{uuid.uuid4().hex[:12]}",
                    "title": "Check for learning lessons from past executions",
                    "description": "Review execution lessons from verified outcomes.",
                    "kind": "review_lessons",
                    "category": "review",
                },
            ])

        return alternatives

    # -- Step 8: Risk and Consequence Analysis --

    def _analyze_risks(self, alternatives: List[Dict[str, Any]],
                       context: ReasoningContext, mode: str) -> List[Dict[str, Any]]:
        """Analyze risks and consequences for each alternative."""
        all_risks: List[Dict[str, Any]] = []

        for alt in alternatives:
            risks: List[Dict[str, Any]] = []
            kind = alt.get("kind", "")

            if kind == "continue":
                risks.append({
                    "risk_id": f"risk_{uuid.uuid4().hex[:8]}",
                    "title": "Dependency blocking",
                    "description": "Current approach may be blocked by incomplete dependencies.",
                    "category": "Technical",
                    "likelihood": "MEDIUM",
                    "impact": "HIGH",
                    "severity": "HIGH",
                    "evidence": "Context shows " + str(len(context.active_tasks)) + " active tasks",
                })
                risks.append({
                    "risk_id": f"risk_{uuid.uuid4().hex[:8]}",
                    "title": "Competing priorities",
                    "description": "Other high-priority items may divert attention.",
                    "category": "Schedule",
                    "likelihood": "LOW",
                    "impact": "MEDIUM",
                    "severity": "MEDIUM",
                    "evidence": f"{len(context.active_projects)} active projects, " +
                               f"{len(context.active_goals)} active goals",
                })

            elif kind == "defer":
                risks.append({
                    "risk_id": f"risk_{uuid.uuid4().hex[:8]}",
                    "title": "Deadline missed",
                    "description": "Deferring may cause the deadline to be missed.",
                    "category": "Schedule",
                    "likelihood": "MEDIUM",
                    "impact": "HIGH",
                    "severity": "HIGH",
                    "evidence": "Check upcoming deadlines in context",
                })

            elif kind == "break_down":
                risks.append({
                    "risk_id": f"risk_{uuid.uuid4().hex[:8]}",
                    "title": "Sub-task scope creep",
                    "description": "Broken-down sub-tasks may expand beyond original intent.",
                    "category": "Scope",
                    "likelihood": "LOW",
                    "impact": "MEDIUM",
                    "severity": "LOW",
                    "evidence": "Historical pattern from behavioral patterns",
                })

            elif kind == "research":
                risks.append({
                    "risk_id": f"risk_{uuid.uuid4().hex[:8]}",
                    "title": "Information overload",
                    "description": "Research may uncover too much information, causing analysis paralysis.",
                    "category": "Cognitive",
                    "likelihood": "LOW",
                    "impact": "LOW",
                    "severity": "LOW",
                    "evidence": "Set a time limit for research phase",
                })

            if risks:
                all_risks.append({
                    "alternative_id": alt.get("alternative_id", ""),
                    "risks": risks,
                })

        if not all_risks:
            all_risks.append({
                "alternative_id": alternatives[0].get("alternative_id", "") if alternatives else "",
                "risks": [
                    {
                        "risk_id": f"risk_{uuid.uuid4().hex[:8]}",
                        "title": "Uncertainty in evaluation",
                        "description": "Insufficient evidence to fully assess risks.",
                        "category": "Uncertainty",
                        "likelihood": "UNKNOWN",
                        "impact": "UNKNOWN",
                        "severity": "UNKNOWN",
                        "evidence": "Insufficient context for risk assessment"
                    }
                ]
            })
        return all_risks




    # -- Step 9: Decision Evaluation --

    # -- Step 9: Decision Evaluation --

    def _evaluate_decisions(self, alternatives: List[Dict[str, Any]],
                            risks: List[Dict[str, Any]], context: ReasoningContext,
                            mode: str) -> Dict[str, Any]:
        """Evaluate alternatives and produce scores."""
        criteria = ["goal_alignment", "priority_alignment", "expected_benefit",
                    "cost", "time", "effort", "dependencies", "technical_feasibility",
                    "risk", "reversibility", "long_term_impact", "owner_preferences"]

        scores: Dict[str, float] = {}
        evidence_maps: Dict[str, List[str]] = {}

        for i, alt in enumerate(alternatives):
            alt_id = alt.get("alternative_id", f"alt_{i}")
            score = 0.5  # base score
            evidence = []

            # Goal alignment
            if context.active_goals:
                kind = alt.get("kind", "")
                if kind in ("continue", "break_down"):
                    score += 0.1
                evidence.append("goal_alignment")

            # Priority alignment
            if context.active_goals:
                score += 0.05

            # Expected benefit
            if alt.get("category") == "continue":
                score += 0.1
                evidence.append("expected_benefit")

            # Time consideration
            urgent = False
            for d in context.upcoming_dates[:5]:
                if not getattr(d, "confirmed", False):
                    continue
                days = self._days_until_deadline(getattr(d, "date", None))
                if days is not None and days <= 3:
                    urgent = True
                    break
            if urgent and alt.get("category") == "defer":
                score -= 0.2
                evidence.append("deadline_risk")
            elif urgent and alt.get("category") == "continue":
                score += 0.1
                evidence.append("deadline_alignment")

            # Effort consideration
            if context.active_tasks:
                if alt.get("kind") == "break_down":
                    score += 0.05  # breaking down shows effort awareness
                elif alt.get("kind") == "defer":
                    score += 0.05  # deferring shows time awareness

            # Risk consideration
            alt_risk_groups = [
                r for r in risks if r.get("alternative_id") == alt_id
            ]
            if alt_risk_groups:
                for group in alt_risk_groups:
                    for risk in group.get("risks", []) or []:
                        severity = str(risk.get("severity", "MEDIUM")).upper()
                        if severity in ("HIGH", "CRITICAL"):
                            score -= 0.1
                        elif severity == "MEDIUM":
                            score -= 0.05
                evidence.append("risk_assessed")
            else:
                evidence.append("no_risks_identified")

            # Reversibility
            if alt.get("category") in ("defer", "break_down"):
                score += 0.05  # More reversible options scored higher
                evidence.append("reversibility")

            scores[alt_id] = max(0.0, min(1.0, score))
            evidence_maps[alt_id] = evidence

        return {
            "scores": scores,
            "evidence_maps": evidence_maps,
            "criteria_used": criteria,
            "risk_analysis": risks,
            "alternatives": alternatives,
        }

    # -- Step 10: Recommendation --

    def _generate_recommendation(self, evaluation: Dict[str, Any],
                                 context: ReasoningContext, mode: str) -> Dict[str, Any]:
        """Generate a recommendation with explanation.

        V18.2.0 extensions: incorporate proactive insights from goal progress
        analysis and priority intelligence. V18.2.1: use V15 InsightType/Category/Severity
        for consistent insight representation in recommendations.
        """
        scores = evaluation.get("scores", {})
        evidence_maps = evaluation.get("evidence_maps", {})

        # V18.2.0: Incorporate proactive insights from context
        proactive_insights = context.proactive_insights if hasattr(context, "proactive_insights") else []

        if not scores:
            return {
                "alternative_id": "",
                "title": "",
                "description": "Insufficient evidence to generate a recommendation.",
                "explanation": "No alternatives were generated and no scores could be computed. " +
                               "This may be due to missing context or unclear request.",
                "evidence_ids": [],
                "confidence": 0.0,
                "is_recommended": False,
            }

        # Find the highest-scoring alternative
        best_alt_id = max(scores, key=scores.get)
        best_score = scores[best_alt_id]

        # Build explanation with proactive insights
        explanation_parts = []
        evidence_ids = evidence_maps.get(best_alt_id, [])

        if "goal_alignment" in evidence_ids:
            explanation_parts.append(" aligned with your active goals")

        if "priority_alignment" in evidence_ids:
            explanation_parts.append(" is your top priority")

        if "deadline_alignment" in evidence_ids:
            explanation_parts.append(" addresses an urgent deadline")

        if "risk_assessed" in evidence_ids:
            explanation_parts.append(" with risk assessment completed")

        if "no_risks_identified" in evidence_ids:
            explanation_parts.append(" with no newly identified risks")

        # V18.2.1: Add proactive insights using V15 InsightType/Category/Severity
        if proactive_insights:
            # Add the top insight as part of the explanation
            top_insight = proactive_insights[0]
            it = top_insight.get("insight_type")
            insight_message = top_insight.get("message", "")
            if it == InsightType.TASK_BLOCKED:
                explanation_parts.append(f" note: {insight_message}")
            elif it == InsightType.GOAL_NO_NEXT_ACTION:
                explanation_parts.append(f" suggestion: {insight_message}")
            elif it == InsightType.PRIORITY_REVIEW:
                explanation_parts.append(f" review: {insight_message}")
            elif it == InsightType.COMMITMENT_CONFLICT:
                explanation_parts.append(f" lesson: {insight_message}")
            elif insight_message:
                explanation_parts.append(f" insight: {insight_message}")

        if mode == "FAST":
            explanation_parts.insert(0, "FAST mode: ")
        elif mode == "DEEP":
            explanation_parts.insert(0, "DEEP analysis: ")

        explanation = "Recommendation: " + str(best_score) + ". " + ". ".join(explanation_parts)

        # Determine confidence label
        if best_score >= 0.8:
            confidence_label = "HIGH"
        elif best_score >= 0.6:
            confidence_label = "MEDIUM"
        elif best_score >= 0.4:
            confidence_label = "LOW"
        else:
            confidence_label = "INSUFFICIENT_EVIDENCE"

        return {
            "alternative_id": best_alt_id,
            "title": "a priority task",
            "description": "",
            "explanation": explanation,
            "evidence_ids": evidence_ids,
            "confidence": best_score,
            "confidence_label": confidence_label,
            "is_recommended": True,
            # V18.2.0/V18.2.1: attach proactive insights for the caller
            "proactive_insights": proactive_insights,
        }

    # -- Step 11: Optional Action Plan --

    def _prepare_action_plan(self, recommendation: Dict[str, Any],
                             context: ReasoningContext, mode: str) -> Optional[Dict[str, Any]]:
        """Prepare a controlled action plan if recommended alternative requires action."""
        if not recommendation.get("is_recommended"):
            return None

        # Only prepare action plans in STANDARD or DEEP mode, not FAST
        if mode == "FAST":
            return None

        alt_id = recommendation.get("alternative_id", "")
        title = recommendation.get("title", "Action")

        # Determine if approval is needed based on V14 boundaries
        approval_needed = False
        try:
            from core.v14.approvals import approvals_enabled as _ae
            approval_needed = not _ae()
        except Exception:
            approval_needed = True  # Conservative default

        steps: List[Dict[str, Any]] = []

        if alt_id and "continue" in alt_id:
            steps = [
                {"step": "Review current priority context", "action": "consult_context"},
                {"step": "Begin work on top-priority item", "action": "start_task"},
            ]
        elif alt_id and "defer" in alt_id:
            steps = [
                {"step": "Assess deadline and competing priorities", "action": "check_deadlines"},
                {"step": "Set revised target date", "action": "set_deadline"},
            ]
        elif alt_id and "break_down" in alt_id:
            steps = [
                {"step": "Decompose task into sub-tasks", "action": "decompose_task"},
                {"step": "Set sub-task priorities", "action": "prioritize_subtasks"},
            ]
        elif alt_id and "research" in alt_id:
            steps = [
                {"step": "Define research question", "action": "define_query"},
                {"step": "Search V16 memories", "action": "search_memories"},
            ]
        else:
            steps = [
                {"step": "Review recommendation and explanation", "action": "review_rec"},
                {"step": "Decide on action", "action": "make_decision"},
            ]

        plan = {
            "plan_id": f"plan_{uuid.uuid4().hex[:12]}",
            "owner_id": self.owner_id,
            "title": title,
            "steps": steps,
            "approval_required": approval_needed,
            "confidence": recommendation.get("confidence", 0.5),
            "evidence_ids": recommendation.get("evidence_ids", []),
            "created_at": time.time(),
            "status": "PREPARED",
        }

        return plan

    # -- Helper: Gather reasoning evidence --

    def _gather_evidence(self, context: ReasoningContext, memories: List[Dict[str, Any]],
                         evaluation: Dict[str, Any]) -> Dict[str, Any]:
        """Gather all evidence references for the reasoning output."""
        return {
            "context_sources": {
                "profile": context.profile is not None,
                "active_goals": len(context.active_goals) > 0,
                "active_projects": len(context.active_projects) > 0,
                "active_tasks": len(context.active_tasks) > 0,
                "upcoming_dates": len(context.upcoming_dates) > 0,
                "recent_decisions": len(context.recent_decisions) > 0,
                "v16_memories": len(context.v16_memories) > 0,
                "learned_preferences": len(context.learned_preferences) > 0,
                "behavioral_patterns": len(context.behavioral_patterns) > 0,
            },
            "memory_references": [m.get("memory_id", "") for m in memories[:10]],
            "evaluation_criteria": evaluation.get("criteria_used", []),
            "risk_references": [r.get("risk_id", "") for r in evaluation.get("risk_analysis", [])[:5]],
            "confidence_metrics": {
                "fact_count": len(context.facts),
                "inference_count": len(context.inferences),
                "unknown_count": len(context.unknowns),
            },
        }

    # -- Summarize context for output --

    def _summarize_context(self, context: ReasoningContext) -> Dict[str, str]:
        """Produce a compact summary of the reasoning context."""
        return {
            "owner_id": context.owner_id,
            "has_profile": "yes" if context.profile is not None else "no",
            "goal_count": str(len(context.active_goals)),
            "project_count": str(len(context.active_projects)),
            "task_count": str(len(context.active_tasks)),
            "deadline_count": str(len(context.upcoming_dates)),
            "decision_count": str(len(context.recent_decisions)),
            "mode": context.mode,
        }

    # -- Mode conversion --

    def _string_to_mode(self, mode: str) -> str:
        """Convert mode string to a consistent format."""
        mapping = {
            "FAST": "FAST",
            "STANDARD": "STANDARD",
            "DEEP": "DEEP",
            "fast": "FAST",
            "standard": "STANDARD",
            "deep": "DEEP",
        }
        return mapping.get(mode, "STANDARD")
