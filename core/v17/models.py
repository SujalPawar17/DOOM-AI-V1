"""
DOOM V17.0 — Advanced Reasoning & Decision Intelligence: data models.

Extends V15 personal intelligence models with V17 reasoning types:
- DecisionRecord: Structured decision with alternatives, evaluation, risks
- ReasoningContext: Context gathered from V15/V16/V16.1 sources
- Recommendation: Ranked alternative with evidence and explanation
- RiskRecord: Identified risk with likelihood, impact, mitigation
- ActionPlan: Controlled action plan prepared for execution
- ReasoningMode: FAST / STANDARD / DEEP operation modes
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from core.v15.models import (
    PersonalProfile, PersonalGoal, PersonalProject, PersonalTask,
    PersonalDecision, PersonalDate, ProactiveInsight,
    EvidenceSource, ItemStatus, ItemPriority, GoalType, TaskSource,
    DateType, DecisionStatus, InsightType, _now,
)
from core.v15.store import personal_store as v15_store
from core.v16.models import (
    MemoryRecord, MemoryType, _now as _v16_now,
    BehavioralPattern, LearningStatus,
)
from core.v16.store import get_v16_store
from core.v16.adaptive_learning import (
    PatternDetectionEngine, BehavioralPattern as V16BehavioralPattern,
)
from core.v14.approvals import approvals_enabled


# ============================================================================
# V17 Reasoning Modes
# ============================================================================

class ReasoningMode(str, Enum):
    """Modes of operation for the reasoning engine."""
    FAST = "FAST"         # Minimal context, deterministic, low latency
    STANDARD = "STANDARD" # Context retrieval, evidence evaluation, recommendation
    DEEP = "DEEP"         # Broad context, multiple alternatives, risk analysis


# ============================================================================
# Decision Record
# ============================================================================

@dataclass
class DecisionRecord:
    """A structured decision with alternatives, evaluation, and risks."""
    decision_id: str
    owner_id: str
    title: str
    problem_statement: str
    objective: str
    # Relevant context references (owner-scoped IDs)
    context_references: List[str] = field(default_factory=list)
    # Constraints
    constraints: List[str] = field(default_factory=list)
    # Alternatives generated
    alternatives: List[Dict[str, Any]] = field(default_factory=list)
    # Evaluation of each alternative
    evaluation: List[Dict[str, Any]] = field(default_factory=list)
    # Risks identified
    risks: List[Dict[str, Any]] = field(default_factory=list)
    # Confidence in recommendation
    confidence: float = 0.5
    # Recommended alternative index or ID
    recommended_alternative: Optional[str] = None
    # Explanation of the recommendation
    explanation: str = ""
    # Status
    status: str = "PENDING"  # PENDING, APPROVED, EXECUTING, COMPLETED, REJECTED
    # Timestamps
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)
    # Owner preferences scope
    project_id: Optional[str] = None
    goal_id: Optional[str] = None
    # Metadata
    metadata: Dict[str, Any] = field(default_factory=dict)


# ============================================================================
# Reasoning Context
# ============================================================================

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
    # V16 entity relationships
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
    mode: ReasoningMode = ReasoningMode.STANDARD
    # V18.2.0: Goal progress & dependency intelligence
    goal_progress: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    # V18.2.0: Priority intelligence
    priority_intelligence: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    # V18.2.0: Proactive insights
    proactive_insights: List[Dict[str, Any]] = field(default_factory=list)


# ============================================================================
# Recommendation
# ============================================================================

@dataclass
class Recommendation:
    """A ranked alternative with evidence and explanation."""
    alternative_id: str
    title: str
    description: str
    # Evaluation scores by criterion
    scores: Dict[str, float] = field(default_factory=dict)
    # Evidence references (memory_ids, decision_ids, etc.)
    evidence_ids: List[str] = field(default_factory=list)
    # Explanation text
    explanation: str = ""
    # Risks specific to this alternative
    risks: List[Dict[str, Any]] = field(default_factory=list)
    # Confidence in this alternative
    confidence: float = 0.5
    # Whether this is the recommended alternative
    is_recommended: bool = False


# ============================================================================
# Risk Record
# ============================================================================

@dataclass
class RiskRecord:
    """An identified risk with likelihood, impact, and mitigation."""
    risk_id: str
    title: str
    description: str
    category: str  # Technical, Schedule, Resource, Security, etc.
    likelihood: str  # LOW, MEDIUM, HIGH
    impact: str      # LOW, MEDIUM, HIGH
    severity: str    # computed from likelihood * impact
    evidence: str = ""
    mitigation: str = ""
    related_decision_id: Optional[str] = None
    related_alternative_id: Optional[str] = None


# ============================================================================
# Action Plan
# ============================================================================

@dataclass
class ActionPlan:
    """A controlled action plan prepared for execution through the existing pipeline."""
    plan_id: str
    owner_id: str
    decision_id: str
    title: str
    steps: List[Dict[str, Any]] = field(default_factory=list)
    # Approval requirements
    approval_required: bool = False
    # Confidence in successful execution
    confidence: float = 0.5
    # Evidence references
    evidence_ids: List[str] = field(default_factory=list)
    # Created at
    created_at: float = field(default_factory=_now)
    # Status
    status: str = "PREPARED"  # PREPARED, APPROVED, EXECUTING, COMPLETED, CANCELLED


# ============================================================================
# V17 Reasoning Engine
# ============================================================================

