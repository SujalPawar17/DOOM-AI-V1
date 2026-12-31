"""
DOOM V15.0 — Personal Intelligence Core: data models.

Coherent, owner-scoped data model for personal context. All entities carry
provenance (source, confidence, confirmation status) so DOOM never treats an
uncertain inference as an owner-confirmed fact.

Persistence is file-based JSON (works offline when PostgreSQL is unavailable).
The same schemas map cleanly to existing PostgreSQL tables
(v8_personal_memories, v8_active_goals, projects, experiences) when PG is up.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Dict, List, Optional


class EvidenceSource(str, Enum):
    """Provenance: where this information came from."""
    USER_EXPLICIT = "USER_EXPLICIT"      # Owner directly stated it
    USER_CONVERSATION = "USER_CONVERSATION"  # Inferred from natural conversation (weaker)
    VERIFIED_TASK = "VERIFIED_TASK"      # Result of a verified completed task
    SYSTEM_OBSERVATION = "SYSTEM_OBSERVATION"  # Observed from system/environment
    TOOL_RESULT = "TOOL_RESULT"          # Direct output of a tool execution
    DERIVED_CONTEXT = "DERIVED_CONTEXT"  # Derived/inferred (lowest provenance weight)


class ItemStatus(str, Enum):
    """Lifecycle status of a tracked item."""
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    PAUSED = "PAUSED"
    ARCHIVED = "ARCHIVED"
    STALE = "STALE"


class ItemPriority(str, Enum):
    """Priority level."""
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class GoalType(str, Enum):
    """Goal classification."""
    SHORT_TERM = "SHORT_TERM"
    LONG_TERM = "LONG_TERM"
    PROFESSIONAL = "PROFESSIONAL"
    PERSONAL = "PERSONAL"
    FINANCIAL = "FINANCIAL"
    LEARNING = "LEARNING"


class TaskSource(str, Enum):
    """Task provenance: who created it."""
    OWNER_ASSIGNED = "OWNER_ASSIGNED"  # Explicitly assigned by the owner
    INFERRED = "INFERRED"              # Inferred by DOOM (not owner-confirmed)


class DateType(str, Enum):
    """Type of important date/event."""
    DEADLINE = "DEADLINE"
    MEETING = "MEETING"
    MILESTONE = "MILESTONE"
    RENEWAL = "RENEWAL"
    COMMITMENT = "COMMITMENT"


class DecisionStatus(str, Enum):
    """Decision lifecycle."""
    ACTIVE = "ACTIVE"
    SUPERSEDED = "SUPERSEDED"
    RETRACTED = "RETRACTED"


class InsightType(str, Enum):
    """Proactive insight classification."""
    DEADLINE_APPROACHING = "DEADLINE_APPROACHING"
    PROJECT_STALE = "PROJECT_STALE"
    TASK_BLOCKED = "TASK_BLOCKED"
    GOAL_NO_NEXT_ACTION = "GOAL_NO_NEXT_ACTION"
    COMMITMENT_CONFLICT = "COMMITMENT_CONFLICT"
    PRIORITY_REVIEW = "PRIORITY_REVIEW"


class InsightCategory(str, Enum):
    """High-level insight category for grouping and prioritization."""
    DEADLINE_AWARENESS = "DEADLINE_AWARENESS"
    PROJECT_HEALTH = "PROJECT_HEALTH"
    GOAL_HEALTH = "GOAL_HEALTH"
    PRIORITY_INTELLIGENCE = "PRIORITY_INTELLIGENCE"
    COMMITMENT_INTELLIGENCE = "COMMITMENT_INTELLIGENCE"
    EXECUTION_INTELLIGENCE = "EXECUTION_INTELLIGENCE"


class InsightSeverity(str, Enum):
    """Severity level for proactive insights."""
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class InsightStatus(str, Enum):
    """Proactive insight lifecycle status."""
    DETECTED = "DETECTED"          # Newly detected, awaiting validation
    VALIDATED = "VALIDATED"        # Evidence confirmed
    STORED = "STORED"              # Persisted, ready for presentation
    PRESENTED = "PRESENTED"        # Shown to owner
    ACKNOWLEDGED = "ACKNOWLEDGED"  # Owner has seen and acknowledged
    DISMISSED = "DISMISSED"        # Owner dismissed, will not reappear unchanged
    EXPIRED = "EXPIRED"            # Time-based expiry
    RESOLVED = "RESOLVED"          # Underlying condition resolved


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _now() -> float:
    return time.time()


@dataclass
class PersonalProfile:
    """Explicit owner-provided background context used over time."""
    owner_id: str
    background: str = ""
    skills: List[str] = field(default_factory=list)
    expertise: List[str] = field(default_factory=list)
    work_preferences: List[str] = field(default_factory=list)
    interests: List[str] = field(default_factory=list)
    responsibilities: List[str] = field(default_factory=list)
    source: EvidenceSource = EvidenceSource.USER_EXPLICIT
    confidence: float = 1.0
    confirmed: bool = True
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["source"] = self.source.value
        return d

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "PersonalProfile":
        return PersonalProfile(
            owner_id=d.get("owner_id", ""),
            background=d.get("background", ""),
            skills=list(d.get("skills", [])),
            expertise=list(d.get("expertise", [])),
            work_preferences=list(d.get("work_preferences", [])),
            interests=list(d.get("interests", [])),
            responsibilities=list(d.get("responsibilities", [])),
            source=EvidenceSource(d.get("source", EvidenceSource.USER_EXPLICIT.value)),
            confidence=float(d.get("confidence", 1.0)),
            confirmed=bool(d.get("confirmed", True)),
            created_at=float(d.get("created_at", _now())),
            updated_at=float(d.get("updated_at", _now())),
        )


@dataclass
class PersonalGoal:
    """A goal the owner wants to achieve.

    V18.3.0 extends with goal decomposition, dependencies, next actions,
    evidence-based progress, blockers, and historical tracking.
    """
    goal_id: str
    owner_id: str
    title: str
    description: str = ""
    goal_type: GoalType = GoalType.SHORT_TERM
    status: ItemStatus = ItemStatus.ACTIVE
    priority: ItemPriority = ItemPriority.MEDIUM
    target_date: Optional[str] = None  # ISO date string, only when known
    progress: float = 0.0  # 0.0 to 1.0
    progress_evidence: str = ""
    progress_source: str = "estimated"  # "measured" or "estimated"
    related_project_ids: List[str] = field(default_factory=list)
    related_task_ids: List[str] = field(default_factory=list)
    # V18.3.0: Goal decomposition and dependencies
    sub_goal_ids: List[str] = field(default_factory=list)  # milestone/sub-goal IDs
    parent_goal_id: Optional[str] = None  # for hierarchical goals
    depends_on_goal_ids: List[str] = field(default_factory=list)  # goal dependencies
    blocks_goal_ids: List[str] = field(default_factory=list)  # goals this goal blocks
    # V18.3.0: Next actionable step tracking
    next_action: Optional[str] = None  # explicit next action description
    next_action_task_id: Optional[str] = None  # linked task_id for next action
    next_action_due: Optional[str] = None  # ISO date for next action due date
    # V18.3.0: Evidence-based progress and blockers
    progress_evidence_items: List[str] = field(default_factory=list)  # specific evidence
    blockers: List[str] = field(default_factory=list)  # blocking issue descriptions
    blocker_task_ids: List[str] = field(default_factory=list)  # task_ids causing blocks
    # V18.3.0: Historical progress tracking
    progress_history: List[Dict[str, Any]] = field(default_factory=list)  # [{timestamp, progress, evidence}]
    last_progress_update: Optional[float] = None  # timestamp
    # V18.3.0: Completion verification
    completion_verified: bool = False  # true when completion independently verified
    completion_evidence: str = ""  # evidence of completion
    completion_verified_at: Optional[float] = None
    completion_verified_by: Optional[str] = None
    # V18.3.0: Goal health metrics
    health_score: float = 1.0  # 0.0 to 1.0, decreases with blockers/staleness
    staleness_days: int = 0  # days since last progress update
    source: EvidenceSource = EvidenceSource.USER_EXPLICIT
    confidence: float = 1.0
    confirmed: bool = True
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["goal_type"] = self.goal_type.value
        d["status"] = self.status.value
        d["priority"] = self.priority.value
        d["source"] = self.source.value
        return d

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "PersonalGoal":
        return PersonalGoal(
            goal_id=d.get("goal_id", ""),
            owner_id=d.get("owner_id", ""),
            title=d.get("title", ""),
            description=d.get("description", ""),
            goal_type=GoalType(d.get("goal_type", GoalType.SHORT_TERM.value)),
            status=ItemStatus(d.get("status", ItemStatus.ACTIVE.value)),
            priority=ItemPriority(d.get("priority", ItemPriority.MEDIUM.value)),
            target_date=d.get("target_date"),
            progress=float(d.get("progress", 0.0)),
            progress_evidence=d.get("progress_evidence", ""),
            progress_source=d.get("progress_source", "estimated"),
            related_project_ids=list(d.get("related_project_ids", [])),
            related_task_ids=list(d.get("related_task_ids", [])),
            # V18.3.0 fields
            sub_goal_ids=list(d.get("sub_goal_ids", [])),
            parent_goal_id=d.get("parent_goal_id"),
            depends_on_goal_ids=list(d.get("depends_on_goal_ids", [])),
            blocks_goal_ids=list(d.get("blocks_goal_ids", [])),
            next_action=d.get("next_action"),
            next_action_task_id=d.get("next_action_task_id"),
            next_action_due=d.get("next_action_due"),
            progress_evidence_items=list(d.get("progress_evidence_items", [])),
            blockers=list(d.get("blockers", [])),
            blocker_task_ids=list(d.get("blocker_task_ids", [])),
            progress_history=list(d.get("progress_history", [])),
            last_progress_update=d.get("last_progress_update"),
            completion_verified=bool(d.get("completion_verified", False)),
            completion_evidence=d.get("completion_evidence", ""),
            completion_verified_at=d.get("completion_verified_at"),
            completion_verified_by=d.get("completion_verified_by"),
            health_score=float(d.get("health_score", 1.0)),
            staleness_days=int(d.get("staleness_days", 0)),
            source=EvidenceSource(d.get("source", EvidenceSource.USER_EXPLICIT.value)),
            confidence=float(d.get("confidence", 1.0)),
            confirmed=bool(d.get("confirmed", True)),
            created_at=float(d.get("created_at", _now())),
            updated_at=float(d.get("updated_at", _now())),
        )


@dataclass
class PersonalProject:
    """A project the owner is working on."""
    project_id: str
    owner_id: str
    name: str
    description: str = ""
    status: ItemStatus = ItemStatus.ACTIVE
    objective: str = ""
    priority: ItemPriority = ItemPriority.MEDIUM
    domain: str = ""
    related_goal_ids: List[str] = field(default_factory=list)
    task_ids: List[str] = field(default_factory=list)
    decision_ids: List[str] = field(default_factory=list)
    last_activity: Optional[str] = None  # ISO timestamp when confirmed active
    source: EvidenceSource = EvidenceSource.USER_EXPLICIT
    confidence: float = 1.0
    confirmed: bool = True
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value
        d["priority"] = self.priority.value
        d["source"] = self.source.value
        return d

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "PersonalProject":
        return PersonalProject(
            project_id=d.get("project_id", ""),
            owner_id=d.get("owner_id", ""),
            name=d.get("name", ""),
            description=d.get("description", ""),
            status=ItemStatus(d.get("status", ItemStatus.ACTIVE.value)),
            objective=d.get("objective", ""),
            priority=ItemPriority(d.get("priority", ItemPriority.MEDIUM.value)),
            domain=d.get("domain", ""),
            related_goal_ids=list(d.get("related_goal_ids", [])),
            task_ids=list(d.get("task_ids", [])),
            decision_ids=list(d.get("decision_ids", [])),
            last_activity=d.get("last_activity"),
            source=EvidenceSource(d.get("source", EvidenceSource.USER_EXPLICIT.value)),
            confidence=float(d.get("confidence", 1.0)),
            confirmed=bool(d.get("confirmed", True)),
            created_at=float(d.get("created_at", _now())),
            updated_at=float(d.get("updated_at", _now())),
        )


@dataclass
class PersonalTask:
    """A task or commitment."""
    task_id: str
    owner_id: str
    description: str
    source: TaskSource = TaskSource.INFERRED
    priority: ItemPriority = ItemPriority.MEDIUM
    status: ItemStatus = ItemStatus.ACTIVE
    deadline: Optional[str] = None  # ISO date string
    dependencies: List[str] = field(default_factory=list)  # task_ids
    project_id: Optional[str] = None
    goal_id: Optional[str] = None
    completion_evidence: str = ""
    owner_confirmed: bool = False
    estimated_duration_minutes: Optional[int] = None  # estimated time to complete
    actual_duration_minutes: Optional[int] = None  # actual time spent
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["source"] = self.source.value
        d["priority"] = self.priority.value
        d["status"] = self.status.value
        return d

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "PersonalTask":
        return PersonalTask(
            task_id=d.get("task_id", ""),
            owner_id=d.get("owner_id", ""),
            description=d.get("description", ""),
            source=TaskSource(d.get("source", TaskSource.INFERRED.value)),
            priority=ItemPriority(d.get("priority", ItemPriority.MEDIUM.value)),
            status=ItemStatus(d.get("status", ItemStatus.ACTIVE.value)),
            deadline=d.get("deadline"),
            dependencies=list(d.get("dependencies", [])),
            project_id=d.get("project_id"),
            goal_id=d.get("goal_id"),
            completion_evidence=d.get("completion_evidence", ""),
            owner_confirmed=bool(d.get("owner_confirmed", False)),
            estimated_duration_minutes=d.get("estimated_duration_minutes"),
            actual_duration_minutes=d.get("actual_duration_minutes"),
            created_at=float(d.get("created_at", _now())),
            updated_at=float(d.get("updated_at", _now())),
        )


@dataclass
class PersonalDecision:
    """A decision the owner has made."""
    decision_id: str
    owner_id: str
    statement: str
    context: str = ""
    date: Optional[str] = None  # ISO date string
    project_id: Optional[str] = None
    alternatives: List[str] = field(default_factory=list)
    status: DecisionStatus = DecisionStatus.ACTIVE
    superseded_by: Optional[str] = None  # decision_id
    confirmed: bool = True
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value
        return d

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "PersonalDecision":
        return PersonalDecision(
            decision_id=d.get("decision_id", ""),
            owner_id=d.get("owner_id", ""),
            statement=d.get("statement", ""),
            context=d.get("context", ""),
            date=d.get("date"),
            project_id=d.get("project_id"),
            alternatives=list(d.get("alternatives", [])),
            status=DecisionStatus(d.get("status", DecisionStatus.ACTIVE.value)),
            superseded_by=d.get("superseded_by"),
            confirmed=bool(d.get("confirmed", True)),
            created_at=float(d.get("created_at", _now())),
            updated_at=float(d.get("updated_at", _now())),
        )


@dataclass
class PersonalDate:
    """An important date or event."""
    date_id: str
    owner_id: str
    title: str
    date: str  # ISO date string
    date_type: DateType = DateType.DEADLINE
    confirmed: bool = False  # only True when owner-verified
    source: EvidenceSource = EvidenceSource.DERIVED_CONTEXT
    project_id: Optional[str] = None
    goal_id: Optional[str] = None
    created_at: float = field(default_factory=_now)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["date_type"] = self.date_type.value
        d["source"] = self.source.value
        return d

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "PersonalDate":
        return PersonalDate(
            date_id=d.get("date_id", ""),
            owner_id=d.get("owner_id", ""),
            title=d.get("title", ""),
            date=d.get("date", ""),
            date_type=DateType(d.get("date_type", DateType.DEADLINE.value)),
            confirmed=bool(d.get("confirmed", False)),
            source=EvidenceSource(d.get("source", EvidenceSource.DERIVED_CONTEXT.value)),
            project_id=d.get("project_id"),
            goal_id=d.get("goal_id"),
            created_at=float(d.get("created_at", _now())),
        )


@dataclass
class ProactiveInsight:
    """An evidence-based proactive insight (informational only, never executes).

    V15.3 extends V15.0 with full lifecycle management:
    DETECTED -> VALIDATED -> STORED -> PRESENTED -> ACKNOWLEDGED / DISMISSED / EXPIRED / RESOLVED
    """
    insight_id: str
    owner_id: str
    insight_type: InsightType
    title: str
    description: str
    evidence: str  # what evidence led to this insight
    confidence: float = 0.5  # 0.0 to 1.0
    dismissed: bool = False
    created_at: float = field(default_factory=_now)
    # V15.3 fields
    category: Optional[str] = None  # InsightCategory value
    severity: Optional[str] = None  # InsightSeverity value
    status: str = InsightStatus.DETECTED.value
    dedup_key: Optional[str] = None  # For deduplication across cycles
    cooldown_until: Optional[float] = None  # Timestamp before which insight won't reappear
    expires_at: Optional[float] = None  # Expiration timestamp
    acknowledged: bool = False
    resolved: bool = False
    recommended_action: Optional[str] = None  # What owner should do next
    facts: List[str] = field(default_factory=list)  # Known confirmed facts
    inferences: List[str] = field(default_factory=list)  # Flagged inferences
    recommendations: List[str] = field(default_factory=list)  # Recommended actions

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["insight_type"] = self.insight_type.value
        return d

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "ProactiveInsight":
        return ProactiveInsight(
            insight_id=d.get("insight_id", ""),
            owner_id=d.get("owner_id", ""),
            insight_type=InsightType(d.get("insight_type", InsightType.PRIORITY_REVIEW.value)),
            title=d.get("title", ""),
            description=d.get("description", ""),
            evidence=d.get("evidence", ""),
            confidence=float(d.get("confidence", 0.5)),
            dismissed=bool(d.get("dismissed", False)),
            created_at=float(d.get("created_at", _now())),
            category=d.get("category"),
            severity=d.get("severity"),
            status=d.get("status", InsightStatus.DETECTED.value),
            dedup_key=d.get("dedup_key"),
            cooldown_until=d.get("cooldown_until"),
            expires_at=d.get("expires_at"),
            acknowledged=bool(d.get("acknowledged", False)),
            resolved=bool(d.get("resolved", False)),
            recommended_action=d.get("recommended_action"),
            facts=list(d.get("facts", [])),
            inferences=list(d.get("inferences", [])),
            recommendations=list(d.get("recommendations", [])),
        )


# ============================================================================
# V18.3.0: Goal Decomposition Models
# ============================================================================

class MilestoneStatus(str, Enum):
    """Lifecycle status of a goal milestone."""
    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    BLOCKED = "BLOCKED"
    SKIPPED = "SKIPPED"


@dataclass
class GoalMilestone:
    """A milestone within a goal decomposition."""
    milestone_id: str
    goal_id: str  # parent goal
    title: str
    description: str = ""
    status: MilestoneStatus = MilestoneStatus.PENDING
    order: int = 0  # sequence order
    target_date: Optional[str] = None  # ISO date string
    completed_at: Optional[float] = None
    completion_evidence: str = ""
    task_ids: List[str] = field(default_factory=list)  # linked tasks
    depends_on_milestone_ids: List[str] = field(default_factory=list)
    evidence_items: List[str] = field(default_factory=list)
    confidence: float = 1.0
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value
        return d

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "GoalMilestone":
        return GoalMilestone(
            milestone_id=d.get("milestone_id", ""),
            goal_id=d.get("goal_id", ""),
            title=d.get("title", ""),
            description=d.get("description", ""),
            status=MilestoneStatus(d.get("status", MilestoneStatus.PENDING.value)),
            order=int(d.get("order", 0)),
            target_date=d.get("target_date"),
            completed_at=d.get("completed_at"),
            completion_evidence=d.get("completion_evidence", ""),
            task_ids=list(d.get("task_ids", [])),
            depends_on_milestone_ids=list(d.get("depends_on_milestone_ids", [])),
            evidence_items=list(d.get("evidence_items", [])),
            confidence=float(d.get("confidence", 1.0)),
            created_at=float(d.get("created_at", _now())),
            updated_at=float(d.get("updated_at", _now())),
        )


@dataclass
class GoalDecomposition:
    """Structured decomposition of a goal into milestones and actions."""
    decomposition_id: str
    goal_id: str
    owner_id: str
    title: str
    summary: str = ""
    milestones: List[GoalMilestone] = field(default_factory=list)
    suggested_tasks: List[Dict[str, Any]] = field(default_factory=list)  # template tasks
    dependencies: List[Dict[str, str]] = field(default_factory=list)  # milestone dependencies
    status: str = "DRAFT"  # DRAFT, APPROVED, IN_PROGRESS, COMPLETED
    confidence: float = 0.5  # confidence in decomposition accuracy
    created_by: str = "decomposition_engine"  # or "owner"
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)
    approved_at: Optional[float] = None
    approved_by: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        # Manual dict conversion to handle enums and nested objects
        d = {
            "decomposition_id": self.decomposition_id,
            "goal_id": self.goal_id,
            "owner_id": self.owner_id,
            "title": self.title,
            "summary": self.summary,
            "milestones": [m.to_dict() if hasattr(m, 'to_dict') else m for m in self.milestones],
            "suggested_tasks": self.suggested_tasks,
            "dependencies": self.dependencies,
            "status": self.status,
            "confidence": self.confidence,
            "created_by": self.created_by,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "approved_at": self.approved_at,
            "approved_by": self.approved_by,
        }
        return d

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "GoalDecomposition":
        milestones = []
        for m in d.get("milestones", []):
            if isinstance(m, dict):
                milestones.append(GoalMilestone.from_dict(m))
            else:
                # Already a GoalMilestone object
                milestones.append(m)
        return GoalDecomposition(
            decomposition_id=d.get("decomposition_id", ""),
            goal_id=d.get("goal_id", ""),
            owner_id=d.get("owner_id", ""),
            title=d.get("title", ""),
            summary=d.get("summary", ""),
            milestones=milestones,
            suggested_tasks=list(d.get("suggested_tasks", [])),
            dependencies=list(d.get("dependencies", [])),
            status=d.get("status", "DRAFT"),
            confidence=float(d.get("confidence", 0.5)),
            created_by=d.get("created_by", "decomposition_engine"),
            created_at=float(d.get("created_at", _now())),
            updated_at=float(d.get("updated_at", _now())),
            approved_at=d.get("approved_at"),
            approved_by=d.get("approved_by"),
        )


@dataclass
class PersonalContext:
    """Unified personal context assembled for a response."""
    owner_id: str
    profile: Optional[PersonalProfile] = None
    active_goals: List[PersonalGoal] = field(default_factory=list)
    active_projects: List[PersonalProject] = field(default_factory=list)
    active_tasks: List[PersonalTask] = field(default_factory=list)
    upcoming_dates: List[PersonalDate] = field(default_factory=list)
    recent_decisions: List[PersonalDecision] = field(default_factory=list)
    active_insights: List[ProactiveInsight] = field(default_factory=list)
    facts: List[str] = field(default_factory=list)  # known, confirmed facts
    inferences: List[str] = field(default_factory=list)  # model-derived, flagged
    unknowns: List[str] = field(default_factory=list)  # what we don't know

    def to_dict(self) -> Dict[str, Any]:
        return {
            "owner_id": self.owner_id,
            "profile": self.profile.to_dict() if self.profile else None,
            "active_goals": [g.to_dict() for g in self.active_goals],
            "active_projects": [p.to_dict() for p in self.active_projects],
            "active_tasks": [t.to_dict() for t in self.active_tasks],
            "upcoming_dates": [d.to_dict() for d in self.upcoming_dates],
            "recent_decisions": [d.to_dict() for d in self.recent_decisions],
            "active_insights": [i.to_dict() for i in self.active_insights],
            "facts": list(self.facts),
            "inferences": list(self.inferences),
            "unknowns": list(self.unknowns),
        }
