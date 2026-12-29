"""
DOOM V17.0 — Advanced Reasoning & Decision Intelligence: context builder.

Builds ReasoningContext from V15/V16/V16.1 sources with owner isolation.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from core.v15.models import (
    PersonalProfile, PersonalGoal, PersonalProject, PersonalTask,
    PersonalDecision, PersonalDate, ProactiveInsight,
    EvidenceSource, ItemStatus, ItemPriority, GoalType, TaskSource,
    DateType, DecisionStatus, InsightType, _now,
)
from core.v15.store import personal_store as v15_store
from core.v16.models import MemoryRecord, MemoryType, _now as _v16_now
from core.v16.store import get_v16_store
from core.v16.adaptive_learning import PatternDetectionEngine, BehavioralPattern as V16BehavioralPattern


class ContextBuilder:
    """
    Builds a ReasoningContext by gathering data from V15 Personal Intelligence,
    V16 Advanced Memory Intelligence, and V16.1 Adaptive Learning engines.

    All data is owner-isolated. No cross-owner data is ever included.
    """

    def __init__(self, owner_id: str) -> None:
        self.owner_id = owner_id
        self.v15_store = v15_store
        self.v16_store = get_v16_store()

    # -- Public entry point --

    def build_context(self, mode: str = "STANDARD") -> ReasoningContext:
        """Build and return the full reasoning context as a ReasoningContext instance."""
        mode_enum = self._mode_to_enum(mode)
        ctx_dict = self._collect_all_context(mode_enum)
        # Build ReasoningContext from the collected context data
        from core.v17.models import ReasoningContext as RC
        return RC(
            owner_id=self.owner_id,
            profile=ctx_dict.get("v15", {}).get("profile"),
            active_goals=ctx_dict.get("v15", {}).get("active_goals", []),
            active_projects=ctx_dict.get("v15", {}).get("active_projects", []),
            active_tasks=ctx_dict.get("v15", {}).get("active_tasks", []),
            upcoming_dates=ctx_dict.get("v15", {}).get("upcoming_dates", []),
            recent_decisions=ctx_dict.get("v15", {}).get("recent_decisions", []),
            v16_memories=ctx_dict.get("v16", {}).get("v16_memories", []),
            learned_preferences=ctx_dict.get("v161", {}).get("learned_preferences", []),
            behavioral_patterns=ctx_dict.get("v161", {}).get("behavioral_patterns", []),
            execution_lessons=ctx_dict.get("v161", {}).get("execution_lessons", []),
            entity_resolutions=ctx_dict.get("v16", {}).get("entity_resolutions", []),
            cross_session_syntheses=ctx_dict.get("v16", {}).get("cross_session_syntheses", []),
            facts=ctx_dict.get("v15", {}).get("facts", []),
            inferences=ctx_dict.get("v15", {}).get("inferences", []),
            unknowns=ctx_dict.get("v15", {}).get("unknowns", []),
            conversation_history=None,
            mode=mode_enum,
        )

    def _mode_to_enum(self, mode: str) -> str:
        """Convert mode string to enum-compatible value."""
        mapping = {
            "FAST": "FAST",
            "STANDARD": "STANDARD",
            "DEEP": "DEEP",
        }
        return mapping.get(mode, "STANDARD")

    def _collect_all_context(self, mode: str) -> Dict[str, Any]:
        """Collect consolidated context from V15/V16/V16.1 sources for the given mode."""
        # V15 Personal Intelligence context
        v15_ctx = self._collect_v15_context()

        # V16 Advanced Memory Intelligence context
        v16_ctx = self._collect_v16_context()

        # V16.1 Adaptive Learning context
        v161_ctx = self._collect_v161_context()

        # Consolidate and return all context
        return {
            "v15": v15_ctx,
            "v16": v16_ctx,
            "v161": v161_ctx,
        }

    # -- V15 Personal Intelligence context --

    def _collect_v15_context(self) -> Dict[str, Any]:
        """Collect context from V15 Personal Intelligence store."""
        try:
            v15_ctx = self.v15_store.get_context(self.owner_id)
        except Exception:
            v15_ctx = self._empty_v15_context()

        if isinstance(v15_ctx, dict):
            return v15_ctx

        return {
            "profile": v15_ctx.profile if v15_ctx else None,
            "active_goals": v15_ctx.active_goals if v15_ctx else [],
            "active_projects": v15_ctx.active_projects if v15_ctx else [],
            "active_tasks": v15_ctx.active_tasks if v15_ctx else [],
            "upcoming_dates": v15_ctx.upcoming_dates if v15_ctx else [],
            "recent_decisions": v15_ctx.recent_decisions if v15_ctx else [],
            "facts": v15_ctx.facts or [] if v15_ctx else [],
            "inferences": v15_ctx.inferences or [] if v15_ctx else [],
            "unknowns": v15_ctx.unknowns or [] if v15_ctx else [],
        }

    def _empty_v15_context(self) -> Dict[str, Any]:
        """Return an empty V15 context structure."""
        return {
            "profile": None,
            "active_goals": [],
            "active_projects": [],
            "active_tasks": [],
            "upcoming_dates": [],
            "recent_decisions": [],
            "facts": [],
            "inferences": [],
            "unknowns": [],
        }

    # -- V16 Advanced Memory Intelligence context --

    def _collect_v16_context(self) -> Dict[str, Any]:
        """Collect context from V16 Advanced Memory Intelligence store."""
        try:
            v16_memories = self.v16_store.list_consolidated_memories(self.owner_id, limit=50)
        except Exception:
            v16_memories = []

        try:
            learned_prefs = self.v15_store.list_learned_preferences(self.owner_id, limit=50)
        except Exception:
            learned_prefs = []

        try:
            behavioral_patterns = self.v15_store.list_behavioral_patterns(self.owner_id, limit=50)
        except Exception:
            behavioral_patterns = []

        try:
            execution_lessons = self.v15_store.list_execution_lessons(self.owner_id, limit=50)
        except Exception:
            execution_lessons = []

        try:
            entity_resolutions = self.v16_store.list_entity_resolutions(self.owner_id, limit=50)
        except Exception:
            entity_resolutions = []

        try:
            cross_session_syntheses = self.v16_store.list_cross_session_syntheses(self.owner_id, limit=30)
        except Exception:
            cross_session_syntheses = []

        return {
            "v16_memories": v16_memories,
            "learned_preferences": learned_prefs,
            "behavioral_patterns": behavioral_patterns,
            "execution_lessons": execution_lessons,
            "entity_resolutions": entity_resolutions,
            "cross_session_syntheses": cross_session_syntheses,
        }

    # -- V16.1 Adaptive Learning context --

    def _collect_v161_context(self) -> Dict[str, Any]:
        """Collect context from V16.1 Adaptive Learning engines."""
        # V16.1 engines are accessed through the V15 store interface
        # as the adaptive learning data is stored in V15's learned_preferences, patterns, etc.
        try:
            behavioral_engines = self.v15_store.get_behavioral_engines(self.owner_id)
        except Exception:
            behavioral_engines = {}

        try:
            pattern_engines = self.v15_store.get_pattern_engines(self.owner_id)
        except Exception:
            pattern_engines = {}

        try:
            experience_engines = self.v15_store.get_experience_engines(self.owner_id)
        except Exception:
            experience_engines = {}

        try:
            monitoring_engines = self.v15_store.get_monitoring_engines(self.owner_id)
        except Exception:
            monitoring_engines = {}

        return {
            "behavioral_engines": behavioral_engines,
            "pattern_engines": pattern_engines,
            "experience_engines": experience_engines,
            "monitoring_engines": monitoring_engines,
        }

    # -- Context consolidation and normalization --

    def _consolidate_memories(self, v16_memories: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Consolidate and normalize V16 memories for reasoning use."""
        consolidated: List[Dict[str, Any]] = []

        for mem in v16_memories:
            # Normalize memory structure
            normalized = {
                "memory_id": mem.get("memory_id", ""),
                "owner_id": mem.get("owner_id", ""),
                "memory_type": mem.get("memory_type", "unknown"),
                "title": mem.get("title", ""),
                "summary": mem.get("summary", ""),
                "content": mem.get("content", ""),
                "tags": mem.get("tags", []),
                "project_id": mem.get("project_id", ""),
                "goal_id": mem.get("goal_id", ""),
                "confidence": mem.get("confidence", 0.5),
                "created_at": mem.get("created_at", 0),
                "access_count": mem.get("access_count", 0),
                "last_accessed": mem.get("last_accessed", 0),
                "verification_status": mem.get("verification_status", "unverified"),
            }

            # Only include owner-scoped memories
            if normalized["owner_id"] == self.owner_id or not normalized["owner_id"]:
                # Also include if tags reference owner's entities
                consolidated.append(normalized)

        # Deduplicate by memory_id, keeping highest confidence
        seen: Dict[str, Dict[str, Any]] = {}
        for mem in consolidated:
            mid = mem["memory_id"]
            if mid and mid in seen:
                if mem["confidence"] > seen[mid]["confidence"]:
                    seen[mid] = mem
            elif mid:
                seen[mid] = mem
            else:
                # No ID - include all (use content hash as key)
                content_key = hash(normalized.get("content", "")) % (10**8)
                key = f"_noid_{content_key}"
                if key not in seen:
                    seen[key] = mem

        return list(seen.values())

    def _filter_by_relevance(
        self, memories: List[Dict[str, Any]], relevant_ids: List[str]
    ) -> List[Dict[str, Any]]:
        """Filter memories by relevance to given entity IDs."""
        if not relevant_ids:
            return memories[:5]  # Return a subset even if no specific IDs

        relevant: List[Dict[str, Any]] = []
        for mem in memories:
            mem_tags = mem.get("tags", [])
            mem_project = mem.get("project_id", "")
            mem_goal = mem.get("goal_id", "")

            if any(t in relevant_ids for t in mem_tags):
                relevant.append(mem)
            elif mem_project in relevant_ids:
                relevant.append(mem)
            elif mem_goal in relevant_ids:
                relevant.append(mem)

        return relevant

    # -- Context-to-dict conversion --

    def _ctx_to_dict(self, ctx: ReasoningContext, mode: str) -> Dict[str, Any]:
        """Convert a ReasoningContext dataclass to a plain dict."""
        return {
            "owner_id": ctx.owner_id,
            "mode": mode,
            "profile": as_dict(ctx.profile) if ctx.profile else None,
            "active_goals": [as_dict(g) for g in ctx.active_goals],
            "active_projects": [as_dict(p) for p in ctx.active_projects],
            "active_tasks": [as_dict(t) for t in ctx.active_tasks],
            "upcoming_dates": [as_dict(d) for d in ctx.upcoming_dates],
            "recent_decisions": [as_dict(d) for d in ctx.recent_decisions],
            "v16_memories": ctx.v16_memories,
            "learned_preferences": ctx.learned_preferences,
            "behavioral_patterns": [as_dict(p) for p in ctx.behavioral_patterns],
            "execution_lessons": ctx.execution_lessons,
            "entity_resolutions": ctx.entity_resolutions,
            "cross_session_syntheses": ctx.cross_session_syntheses,
            "facts": ctx.facts,
            "inferences": ctx.inferences,
            "unknowns": ctx.unknowns,
            "conversation_history": ctx.conversation_history,
        }

    # -- Helper: dataclass to dict --

    def _dict_from_obj(self, obj: Any) -> Dict[str, Any]:
        """Convert a dataclass instance to a dict recursively."""
        if obj is None:
            return None
        if isinstance(obj, dict):
            return {k: self._dict_from_obj(v) for k, v in obj.items()}
        if hasattr(obj, "__dataclass_fields__"):
            # It's a dataclass
            fields: Dict[str, Any] = {}
            for field_name in obj.__dataclass_fields__:
                value = getattr(obj, field_name)
                fields[field_name] = self._dict_from_obj(value)
            return fields
        if isinstance(obj, (list, tuple)):
            return [self._dict_from_obj(item) for item in obj]
        if isinstance(obj, bool):
            return obj
        if isinstance(obj, (int, float)):
            return obj
        if isinstance(obj, str):
            return obj
        if isinstance(obj, list):
            return [self._dict_from_obj(i) for i in obj]
        # Fallback: try __dict__
        if hasattr(obj, "__dict__"):
            return {k: self._dict_from_obj(v) for k, v in obj.__dict__.items()}
        return str(obj)


def as_dict(obj: Any) -> Dict[str, Any]:
    """Convenience function: convert dataclass to dict."""
    from core.v17.context_builder import V17ContextBuilder
    return V17ContextBuilder._dict_from_obj(None, obj)  # simplified


# ---------------------------------------------------------------------------
# ReasoningContext dataclass
# ---------------------------------------------------------------------------

@dataclass
class ReasoningContext:
    """Context gathered from V15/V16/V16.1 sources for reasoning."""
    owner_id: str
    # Personal profile
    profile: Optional[PersonalProfile] = None
    # Active goals
    active_goals: List[PersonalGoal] = field(default_factory=list)
    # Active projects
    active_projects: List[PersonalProject] = field(default_factory=list)
    # Active tasks
    active_tasks: List[PersonalTask] = field(default_factory=list)
    # Upcoming dates/deadlines
    upcoming_dates: List[PersonalDate] = field(default_factory=list)
    # Recent decisions
    recent_decisions: List[PersonalDecision] = field(default_factory=list)
    # V16 memories (consolidated, etc.)
    v16_memories: List[Dict[str, Any]] = field(default_factory=list)
    # V16.1 learned preferences
    learned_preferences: List[Dict[str, Any]] = field(default_factory=list)
    # V16.1 behavioral patterns
    behavioral_patterns: List[Dict[str, Any]] = field(default_factory=list)
    # V16.1 execution lessons
    execution_lessons: List[Dict[str, Any]] = field(default_factory=list)
    # V16 entity resolutions
    entity_resolutions: List[Dict[str, Any]] = field(default_factory=list)
    # Cross-session syntheses
    cross_session_syntheses: List[Dict[str, Any]] = field(default_factory=list)
    # Facts, inferences, unknowns
    facts: List[str] = field(default_factory=list)
    inferences: List[str] = field(default_factory=list)
    unknowns: List[str] = field(default_factory=list)
    # Conversation history reference
    conversation_history: Optional[List[Dict[str, Any]]] = None
    # Mode used
    mode: str = "STANDARD"
