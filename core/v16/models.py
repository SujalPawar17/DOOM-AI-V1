"""
DOOM V16.0 — Advanced Memory Intelligence: data models.

Extends V15 personal intelligence with advanced memory types, consolidation,
entity resolution, and cross-session context synthesis.

Design principles:
- Reuse V15 models wherever possible; extend don't replace
- Every memory carries provenance so DOOM never treats inference as fact
- Owner-scoped: every entity keyed by owner_id
- Local-first: works offline when PostgreSQL unavailable
- HARD $0: local embeddings only (FastEmbed), local LLM only (Ollama)
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Dict, List, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    # V15 re-exports for type checking only
    from core.v15.models import (
        EvidenceSource, ItemStatus, ItemPriority, GoalType, TaskSource,
        DateType, DecisionStatus, InsightType, InsightCategory, InsightSeverity, InsightStatus,
        PersonalProfile, PersonalGoal, PersonalProject, PersonalTask, PersonalDecision, PersonalDate, ProactiveInsight,
        # PersonalContext, _now, _new_id  # Runtime imports below
    )
    # V5.1 memory types for type checking only (for annotations)
    from memory.types import MemoryType as V5MemoryType

# Runtime V15 imports (safe: core.v15.models does not trigger memory/__init__.py hang)
from core.v15.models import _now, _new_id  # noqa: F401,F811

# ========================================================================
# V16 Memory Type Extensions
# ========================================================================

# Local redefinition of V5.1 memory types to avoid importing from memory.package
# (which triggers memory/__init__.py top-level imports that hang Python 3.11)
# These are safe lightweight enums compatible with the V16 MemoryRecord dataclass.

class MemoryType(str, Enum):
    """V5.1 canonical memory type classifications (local redefinition)."""
    SHORT_TERM   = "SHORT_TERM"
    SEMANTIC     = "SEMANTIC"
    EPISODIC     = "EPISODIC"
    PREFERENCE   = "PREFERENCE"
    PROJECT      = "PROJECT"
    EXPERIENCE   = "EXPERIENCE"


class MemoryStatus(str, Enum):
    """V5.1 memory lifecycle status."""
    ACTIVE               = "ACTIVE"
    SUPERSEDED           = "SUPERSEDED"
    ARCHIVED             = "ARCHIVED"
    DELETED              = "DELETED"
    PENDING_VERIFICATION = "PENDING_VERIFICATION"


class MemorySource(str, Enum):
    """V5.1 memory provenance."""
    USER_EXPLICIT      = "USER_EXPLICIT"
    USER_CONVERSATION  = "USER_CONVERSATION"
    VERIFIED_TASK      = "VERIFIED_TASK"
    SYSTEM_OBSERVATION = "SYSTEM_OBSERVATION"
    TOOL_RESULT        = "TOOL_RESULT"
    IMPORTED_DATA      = "IMPORTED_DATA"
    DERIVED_CONTEXT    = "DERIVED_CONTEXT"


class ConfidenceLevel(str, Enum):
    """V5.1 confidence levels."""
    HIGH    = "HIGH"
    MEDIUM  = "MEDIUM"
    LOW     = "LOW"
    UNKNOWN = "UNKNOWN"


class VerificationStatus(str, Enum):
    """V5.1 verification status."""
    VERIFIED     = "VERIFIED"
    UNVERIFIED   = "UNVERIFIED"
    CONTRADICTED = "CONTRADICTED"
    SUPERSEDED   = "SUPERSEDED"


class PrivacyClass(str, Enum):
    """V5.1 privacy classifications."""
    NORMAL    = "NORMAL"
    PRIVATE   = "PRIVATE"
    SENSITIVE = "SENSITIVE"


# V5.1 memory types for type checking only (annotations)
V5MemoryType = MemoryType

# ========================================================================
# V16 Hybrid Ranking Weights (defined locally to avoid memory package imports)
# ========================================================================

class HybridRankingWeights:
    """"
    Canonical, validated, configurable weights for the V5.2.4 six-factor hybrid ranking formula.
    Weights must be non-negative, finite numbers and sum to exactly 1.00 within 1e-6 tolerance.
    """
    __slots__ = (
        "weight_lexical",
        "weight_semantic",
        "weight_importance",
        "weight_recency",
        "weight_confidence",
        "weight_project",
    )

    def __init__(
        self,
        weight_lexical: float = 0.25,
        weight_semantic: float = 0.35,
        weight_importance: float = 0.15,
        weight_recency: float = 0.10,
        weight_confidence: float = 0.05,
        weight_project: float = 0.10,
    ):
        self.weight_lexical = float(weight_lexical)
        self.weight_semantic = float(weight_semantic)
        self.weight_importance = float(weight_importance)
        self.weight_recency = float(weight_recency)
        self.weight_confidence = float(weight_confidence)
        self.weight_project = float(weight_project)
        self.validate()

    def validate(self) -> None:
        import math
        weights = (
            self.weight_lexical,
            self.weight_semantic,
            self.weight_importance,
            self.weight_recency,
            self.weight_confidence,
            self.weight_project,
        )
        for w in weights:
            if math.isnan(w) or math.isinf(w) or w < 0.0:
                raise ValueError(
                    f"HybridRankingWeights: all weights must be non-negative finite numbers, got {w}"
                )
        total = sum(weights)
        if abs(total - 1.0) > 1e-6:
            raise ValueError(
                f"HybridRankingWeights must sum to 1.00 within 1e-6 tolerance, got {total:.6f}"
            )

    def to_dict(self) -> dict:
        return {
            "weight_lexical": self.weight_lexical,
            "weight_semantic": self.weight_semantic,
            "weight_importance": self.weight_importance,
            "weight_recency": self.weight_recency,
            "weight_confidence": self.weight_confidence,
            "weight_project": self.weight_project,
        }


DEFAULT_HYBRID_WEIGHTS = HybridRankingWeights()

V16_HYBRID_WEIGHTS = HybridRankingWeights(
    weight_lexical=0.25,
    weight_semantic=0.35,
    weight_importance=0.15,
    weight_recency=0.10,
    weight_confidence=0.05,
    weight_project=0.10,
)


# ========================================================================
# V16 Core Data Models
# ========================================================================

@dataclass
class MemoryRecord:
    """Extended memory type classifications for V16.
    
    Maps to V15 entities and V5.1 memory types for cross-system compatibility.
    """
    # V15 core entities (mapped to V5.1 types)
    PROFILE = "PROFILE"              # -> V5 SEMANTIC
    GOAL = "GOAL"                    # -> V5 SEMANTIC
    PROJECT = "PROJECT"              # -> V5 PROJECT
    TASK = "TASK"                    # -> V5 SEMANTIC
    DECISION = "DECISION"            # -> V5 SEMANTIC
    DATE = "DATE"                    # -> V5 SEMANTIC
    INSIGHT = "INSIGHT"              # -> V5 SEMANTIC
    EXECUTION_PLAN = "EXECUTION_PLAN"  # -> V5 EXPERIENCE
    EXECUTION_RECORD = "EXECUTION_RECORD"  # -> V5 EXPERIENCE
    EXECUTION_EVENT = "EXECUTION_EVENT"  # -> V5 EXPERIENCE
    DAILY_BRIEFING = "DAILY_BRIEFING"    # -> V5 EPISODIC
    WEEKLY_BRIEFING = "WEEKLY_BRIEFING"  # -> V5 EPISODIC
    
    # V16 advanced memory types
    CONSOLIDATED_MEMORY = "consolidated_memories"  # Synthesized from multiple sources
    ENTITY_RESOLUTION = "entity_resolutions"      # Resolved entity with relationships
    CROSS_SESSION_SYNTHESIS = "cross_session_syntheses"  # Multi-session synthesis
    LESSON_LEARNED = "lessons_learned"            # Distilled lesson from experience
    PREFERENCE = "preferences"                    # User preference (maps to V5 PREFERENCE)
    TECHNICAL_KNOWLEDGE = "technical_knowledge"  # Domain knowledge
    SKILL = "skills"                              # Learned skill
    
    # V16.1 adaptive learning memory types
    LEARNED_PREFERENCE = "learned_preferences"       # Learned preference with adaptive tracking
    BEHAVIORAL_PATTERN = "behavioral_patterns"       # Detected recurring behavioral pattern
    USER_CORRECTION = "user_corrections"             # Explicit user correction
    EXECUTION_LESSON = "execution_lessons"           # Lesson from verified execution
    MEMORY_FEEDBACK = "memory_feedback"              # Feedback on memory usefulness
    LEARNED_ITEM = "learned_items"                   # Generic learned item


class ConsolidationSource(str, Enum):
    """Source of consolidation."""
    PROACTIVE_INSIGHT = "PROACTIVE_INSIGHT"      # From proactive insights
    EXECUTION_OUTCOME = "EXECUTION_OUTCOME"      # From execution results
    CONVERSATION_SYNTHESIS = "CONVERSATION_SYNTHESIS"  # From conversation
    CROSS_SESSION = "CROSS_SESSION"              # Across sessions
    EXPLICIT_USER = "EXPLICIT_USER"              # User explicitly stated
    SYSTEM_OBSERVATION = "SYSTEM_OBSERVATION"    # System observed


class EntityRelationshipType(str, Enum):
    """Types of relationships between entities."""
    PART_OF = "PART_OF"              # Task part of project, project part of goal
    DEPENDS_ON = "DEPENDS_ON"        # Task depends on another task
    RELATED_TO = "RELATED_TO"        # General relationship
    SUPERSEDES = "SUPERSEDES"        # Newer entity supersedes older
    DERIVED_FROM = "DERIVED_FROM"    # Derived from another entity
    CONTRADICTS = "CONTRADICTS"      # Contradicts another entity
    SUPPORTS = "SUPPORTS"            # Supports another entity
    DUPLICATE_OF = "DUPLICATE_OF"    # Duplicate entity


class ConsolidationStatus(str, Enum):
    """Lifecycle status of a consolidated memory."""
    PENDING = "PENDING"           # Awaiting validation
    VALIDATED = "VALIDATED"       # Evidence confirmed
    STORED = "STORED"             # Persisted, ready for retrieval
    SUPERSEDED = "SUPERSEDED"     # Replaced by newer consolidation
    ARCHIVED = "ARCHIVED"         # Archived, not actively retrieved
    REJECTED = "REJECTED"         # Rejected during validation


class EntityResolutionStatus(str, Enum):
    """Status of entity resolution."""
    CANDIDATE = "CANDIDATE"           # Potential match identified
    CONFIRMED = "CONFIRMED"           # Confirmed as same entity
    REJECTED = "REJECTED"             # Rejected as different
    MERGED = "MERGED"                 # Successfully merged


class SynthesisScope(str, Enum):
    """Scope of cross-session synthesis."""
    DAILY = "DAILY"
    WEEKLY = "WEEKLY"
    PROJECT = "PROJECT"
    GOAL = "GOAL"
    CUSTOM = "CUSTOM"


class LearningCategory(str, Enum):
    """Category of learned item."""
    PREFERENCE = "PREFERENCE"              # Learned preference
    BEHAVIORAL_PATTERN = "BEHAVIORAL_PATTERN"  # Recurring behavioral pattern
    INTERACTION_PATTERN = "INTERACTION_PATTERN"  # How user interacts with DOOM
    WORK_PATTERN = "WORK_PATTERN"          # Work/project workflow pattern
    USER_CORRECTION = "USER_CORRECTION"    # Explicit user correction
    EXECUTION_LESSON = "EXECUTION_LESSON"  # Lesson from execution outcome
    MEMORY_FEEDBACK = "MEMORY_FEEDBACK"    # Feedback on memory usefulness


class LearningStatus(str, Enum):
    """Lifecycle status of a learned item."""
    OBSERVED = "OBSERVED"                  # First observed
    REPEATED = "REPEATED"                  # Repeated observation
    CONFIRMED = "CONFIRMED"                # Confirmed by evidence
    EXPLICIT = "EXPLICIT"                  # Explicitly stated by user
    SUPERSEDED = "SUPERSEDED"              # Superseded by newer learning
    ARCHIVED = "ARCHIVED"                  # Archived, not actively used
    STALE = "STALE"                        # Stale, needs revalidation
    REJECTED = "REJECTED"                  # Rejected as incorrect


class ProvenanceType(str, Enum):
    """Provenance type for learned items."""
    EXPLICIT_USER = "EXPLICIT_USER"        # User explicitly stated
    CONVERSATION_INFERENCE = "CONVERSATION_INFERENCE"  # Inferred from conversation
    BEHAVIORAL_OBSERVATION = "BEHAVIORAL_OBSERVATION"  # Observed from behavior
    EXECUTION_OUTCOME = "EXECUTION_OUTCOME"  # From execution results
    PROACTIVE_INSIGHT = "PROACTIVE_INSIGHT"  # From proactive insights
    MEMORY_ACCESS = "MEMORY_ACCESS"         # From memory access patterns
    CORRECTION = "CORRECTION"               # User correction
    FEEDBACK = "FEEDBACK"                   # Explicit feedback


# ========================================================================
# V16 Core Data Models
# ========================================================================

def _new_v16_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


@dataclass
class MemoryRecord:
    """Unified memory record for V16.
    
    Unifies V15 entities with V5.1 memory record structure.
    Every record is owner-scoped and carries full provenance.
    """
    # Core identity
    memory_id: str
    owner_id: str
    memory_type: MemoryType
    
    # Content
    title: str
    content: str                    # Main content (markdown/text)
    summary: str = ""               # Brief summary for quick retrieval
    
    # Provenance (V15 style)
    source: str = "DERIVED_CONTEXT"  # EvidenceSource value
    confidence: float = 0.5         # 0.0 to 1.0
    confirmed: bool = False         # Owner-confirmed
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)
    
    # V5.1 compatibility fields
    v5_memory_type: str = "SEMANTIC"
    v5_status: str = "ACTIVE"
    v5_source: str = "DERIVED_CONTEXT"
    v5_confidence: str = "MEDIUM"
    v5_importance: float = 0.5
    v5_verification_status: str = "UNVERIFIED"
    v5_privacy_class: str = "NORMAL"
    
    # V16 extensions
    consolidation_source: Optional[str] = None  # ConsolidationSource value
    consolidation_status: str = "PENDING"       # ConsolidationStatus value
    consolidation_parent_ids: List[str] = field(default_factory=list)  # Source memory IDs
    
    # Entity resolution
    canonical_entity_id: Optional[str] = None  # Resolved canonical ID
    entity_resolution_status: str = "CANDIDATE"  # EntityResolutionStatus value
    related_entity_ids: List[str] = field(default_factory=list)  # Related entity IDs
    relationship_types: Dict[str, str] = field(default_factory=dict)  # entity_id -> relationship_type
    
    # Cross-session synthesis
    synthesis_scope: Optional[str] = None       # SynthesisScope value
    synthesis_parent_ids: List[str] = field(default_factory=list)
    synthesis_window_start: Optional[float] = None
    synthesis_window_end: Optional[float] = None
    
    # Consolidation
    consolidation_source: Optional[str] = None  # ConsolidationSource value
    consolidation_confidence: float = 0.5
    consolidation_evidence: str = ""
    consolidation_parent_ids: List[str] = field(default_factory=list)
    
    # Lifecycle
    status: str = "ACTIVE"  # ACTIVE, SUPERSEDED, ARCHIVED, EXPIRED, REJECTED
    superseded_by: Optional[str] = None
    supersedes: List[str] = field(default_factory=list)
    expires_at: Optional[float] = None
    last_accessed_at: Optional[float] = None
    access_count: int = 0
    
    # Embeddings
    embedding_vector: Optional[List[float]] = None
    embedding_model: Optional[str] = None
    embedding_model_version: Optional[str] = None
    embedding_updated_at: Optional[float] = None
    
    # Tags and metadata
    tags: List[str] = field(default_factory=list)
    tags_normalized: List[str] = field(default_factory=list)  # Lowercase for matching
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    # Search optimization
    search_text: str = ""  # Combined searchable text (title + content + tags)
    
    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        return d
    
    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "MemoryRecord":
        memory_type_val = d.get("memory_type", MemoryType.SEMANTIC.value)
        if isinstance(memory_type_val, str):
            memory_type_val = MemoryType(memory_type_val)
        return MemoryRecord(
            memory_id=d.get("memory_id", ""),
            owner_id=d.get("owner_id", ""),
            memory_type=memory_type_val,
            title=d.get("title", ""),
            content=d.get("content", ""),
            summary=d.get("summary", ""),
            source=d.get("source", "DERIVED_CONTEXT"),
            confidence=float(d.get("confidence", 0.5)),
            confirmed=bool(d.get("confirmed", False)),
            created_at=float(d.get("created_at", _now())),
            updated_at=float(d.get("updated_at", _now())),
            v5_memory_type=d.get("v5_memory_type", "SEMANTIC"),
            v5_status=d.get("v5_status", "ACTIVE"),
            v5_source=d.get("v5_source", "DERIVED_CONTEXT"),
            v5_confidence=d.get("v5_confidence", "MEDIUM"),
            v5_importance=float(d.get("v5_importance", 0.5)),
            v5_verification_status=d.get("v5_verification_status", "UNVERIFIED"),
            v5_privacy_class=d.get("v5_privacy_class", "NORMAL"),
            consolidation_source=d.get("consolidation_source"),
            consolidation_status=d.get("consolidation_status", "PENDING"),
            consolidation_parent_ids=list(d.get("consolidation_parent_ids", [])),
            canonical_entity_id=d.get("canonical_entity_id"),
            entity_resolution_status=d.get("entity_resolution_status", "CANDIDATE"),
            related_entity_ids=list(d.get("related_entity_ids", [])),
            relationship_types=d.get("relationship_types", {}),
            synthesis_scope=d.get("synthesis_scope"),
            synthesis_parent_ids=list(d.get("synthesis_parent_ids", [])),
            synthesis_window_start=d.get("synthesis_window_start"),
            synthesis_window_end=d.get("synthesis_window_end"),
            consolidation_confidence=float(d.get("consolidation_confidence", 0.5)),
            consolidation_evidence=d.get("consolidation_evidence", ""),
            status=d.get("status", "ACTIVE"),
            superseded_by=d.get("superseded_by"),
            supersedes=list(d.get("supersedes", [])),
            expires_at=d.get("expires_at"),
            last_accessed_at=d.get("last_accessed_at"),
            access_count=int(d.get("access_count", 0)),
            embedding_vector=d.get("embedding_vector"),
            embedding_model=d.get("embedding_model"),
            embedding_model_version=d.get("embedding_model_version"),
            embedding_updated_at=d.get("embedding_updated_at"),
            tags=list(d.get("tags", [])),
            tags_normalized=list(d.get("tags_normalized", [])),
            metadata=d.get("metadata", {}),
            search_text=d.get("search_text", ""),
        )
    
    def to_v5_record(self) -> dict:
        """Convert to V5.1 MemoryRecord-compatible dict (local redefinition)."""
        return {
            "memory_id": self.memory_id,
            "owner_id": self.owner_id,
            "memory_type": self.v5_memory_type,
            "content": self.content,
            "source": self.v5_source,
            "confidence": self.v5_confidence,
            "verification_status": self.v5_verification_status,
            "importance": self.v5_importance,
            "project_id": self.metadata.get("project_id"),
            "task_id": self.metadata.get("task_id"),
            "tags": self.tags,
            "privacy_class": self.v5_privacy_class,
        }


@dataclass
class ConsolidatedMemory:
    """A consolidated memory synthesized from multiple sources."""
    consolidation_id: str
    owner_id: str
    
    # Source memories
    source_memory_ids: List[str] = field(default_factory=list)
    consolidation_source: str = "CROSS_SESSION"  # ConsolidationSource value
    
    # Synthesized content
    title: str = ""
    content: str = ""
    summary: str = ""
    
    # Provenance
    consolidation_confidence: float = 0.5
    consolidation_evidence: str = ""
    source_memory_types: List[str] = field(default_factory=list)  # MemoryType values
    
    # Provenance
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)
    created_by: str = "CONSOLIDATION_ENGINE"
    
    # Quality
    confidence: float = 0.5
    evidence: str = ""
    facts: List[str] = field(default_factory=list)
    inferences: List[str] = field(default_factory=list)
    recommendations: List[str] = field(default_factory=list)
    
    # Status
    status: str = "PENDING"  # ConsolidationStatus
    superseded_by: Optional[str] = None
    
    # Metadata
    tags: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_memory_record(self) -> MemoryRecord:
        """Convert to a MemoryRecord for storage."""
        return MemoryRecord(
            memory_id=f"cons_{self.consolidation_id}",
            owner_id=self.owner_id,
            memory_type=MemoryType.CONSOLIDATED_MEMORY,
            title=self.title,
            content=self.content,
            summary=self.summary,
            source="CONSOLIDATION_ENGINE",
            confidence=self.confidence,
            confirmed=False,
            consolidation_source=self.consolidation_source,
            consolidation_status=self.status,
            consolidation_parent_ids=self.source_memory_ids,
            consolidation_confidence=self.consolidation_confidence,
            consolidation_evidence=self.evidence,
            tags=self.tags,
            metadata={
                "source_memory_types": self.source_memory_types,
                "facts": self.facts,
                "inferences": self.inferences,
                "recommendations": self.recommendations,
            },
            search_text=f"{self.title} {self.content} {' '.join(self.tags)}",
        )


@dataclass
class EntityResolution:
    """Resolved entity with relationships to other entities."""
    resolution_id: str
    owner_id: str
    
    # Canonical entity
    canonical_entity_id: str
    entity_type: MemoryType
    canonical_title: str
    canonical_content: str
    
    # Resolved aliases/duplicates
    alias_ids: List[str] = field(default_factory=list)  # Merged memory_ids
    alias_titles: List[str] = field(default_factory=list)
    
    # Relationships to other entities
    relationships: List[Dict[str, Any]] = field(default_factory=list)
    # Each: {"entity_id": "...", "relationship_type": "...", "confidence": 0.9}
    
    # Resolution metadata
    resolution_status: str = "CANDIDATE"  # EntityResolutionStatus
    resolution_confidence: float = 0.5
    resolution_evidence: str = ""
    resolved_at: float = field(default_factory=_now)
    resolved_by: str = "ENTITY_RESOLUTION_ENGINE"
    
    # Source memory IDs that contributed
    source_memory_ids: List[str] = field(default_factory=list)
    
    def to_memory_record(self) -> MemoryRecord:
        """Convert to a MemoryRecord for storage."""
        return MemoryRecord(
            memory_id=f"entres_{self.resolution_id}",
            owner_id=self.owner_id,
            memory_type=MemoryType.ENTITY_RESOLUTION,
            title=f"Entity Resolution: {self.canonical_title}",
            content=self.canonical_content,
            summary=f"Resolved entity with {len(self.alias_ids)} aliases",
            source="ENTITY_RESOLUTION_ENGINE",
            confidence=self.resolution_confidence,
            confirmed=False,
            canonical_entity_id=self.canonical_entity_id,
            entity_resolution_status=self.resolution_status,
            related_entity_ids=[r["entity_id"] for r in self.relationships],
            relationship_types={r["entity_id"]: r["relationship_type"] for r in self.relationships},
            tags=["entity_resolution"],
            metadata={
                "alias_ids": self.alias_ids,
                "alias_titles": self.alias_titles,
                "relationships": self.relationships,
            },
            search_text=f"{self.canonical_title} {' '.join(self.alias_titles)}",
        )


@dataclass
class CrossSessionSynthesis:
    """Synthesis of memories across multiple sessions."""
    synthesis_id: str
    owner_id: str
    
    # Scope
    scope: str = "DAILY"  # SynthesisScope value
    window_start: float = field(default_factory=_now)
    window_end: float = field(default_factory=_now)
    
    # Source sessions/memories
    source_session_ids: List[str] = field(default_factory=list)
    source_memory_ids: List[str] = field(default_factory=list)
    
    # Synthesized content
    title: str = ""
    content: str = ""
    summary: str = ""
    
    # Structured insights
    key_insights: List[str] = field(default_factory=list)
    action_items: List[str] = field(default_factory=list)
    decisions: List[str] = field(default_factory=list)
    open_questions: List[str] = field(default_factory=list)
    patterns_detected: List[str] = field(default_factory=list)
    
    # Quality
    confidence: float = 0.5
    evidence: str = ""
    facts: List[str] = field(default_factory=list)
    inferences: List[str] = field(default_factory=list)
    recommendations: List[str] = field(default_factory=list)
    
    # Metadata
    created_at: float = field(default_factory=_now)
    created_by: str = "SYNTHESIS_ENGINE"
    tags: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_memory_record(self) -> MemoryRecord:
        """Convert to a MemoryRecord for storage."""
        return MemoryRecord(
            memory_id=f"syn_{self.synthesis_id}",
            owner_id=self.owner_id,
            memory_type=MemoryType.CROSS_SESSION_SYNTHESIS,
            title=self.title,
            content=self.content,
            summary=self.summary,
            source="SYNTHESIS_ENGINE",
            confidence=self.confidence,
            confirmed=False,
            synthesis_scope=self.scope,
            synthesis_parent_ids=self.source_memory_ids,
            synthesis_window_start=self.window_start,
            synthesis_window_end=self.window_end,
            tags=self.tags,
            metadata={
                "source_session_ids": self.source_session_ids,
                "key_insights": self.key_insights,
                "action_items": self.action_items,
                "decisions": self.decisions,
                "open_questions": self.open_questions,
                "patterns_detected": self.patterns_detected,
            },
            search_text=f"{self.title} {self.content} {' '.join(self.key_insights)}",
        )


@dataclass
class V16PersonalContext:
    """Extended personal context with V16 memory intelligence."""
    owner_id: str
    
    # V15 context (reused)
    profile: Optional["PersonalProfile"] = None
    active_goals: List["PersonalGoal"] = field(default_factory=list)
    active_projects: List["PersonalProject"] = field(default_factory=list)
    active_tasks: List["PersonalTask"] = field(default_factory=list)
    upcoming_dates: List["PersonalDate"] = field(default_factory=list)
    recent_decisions: List["PersonalDecision"] = field(default_factory=list)
    active_insights: List["ProactiveInsight"] = field(default_factory=list)
    
    # V16 extensions
    consolidated_memories: List["MemoryRecord"] = field(default_factory=list)
    entity_resolutions: List["EntityResolution"] = field(default_factory=list)
    cross_session_syntheses: List["CrossSessionSynthesis"] = field(default_factory=list)
    lessons_learned: List["MemoryRecord"] = field(default_factory=list)
    technical_knowledge: List["MemoryRecord"] = field(default_factory=list)
    skills: List["MemoryRecord"] = field(default_factory=list)
    preferences: List["MemoryRecord"] = field(default_factory=list)
    
    # Search results
    retrieved_memories: List["MemoryRecord"] = field(default_factory=list)
    
    # Separation
    facts: List[str] = field(default_factory=list)
    inferences: List[str] = field(default_factory=list)
    unknowns: List[str] = field(default_factory=list)
    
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
            "consolidated_memories": [m.to_dict() for m in self.consolidated_memories],
            "entity_resolutions": [e.to_memory_record().to_dict() for e in self.entity_resolutions],
            "cross_session_syntheses": [s.to_memory_record().to_dict() for s in self.cross_session_syntheses],
            "lessons_learned": [m.to_dict() for m in self.lessons_learned],
            "technical_knowledge": [m.to_dict() for m in self.technical_knowledge],
            "skills": [m.to_dict() for m in self.skills],
            "preferences": [m.to_dict() for m in self.preferences],
            "retrieved_memories": [m.to_dict() for m in self.retrieved_memories],
            "facts": list(self.facts),
            "inferences": list(self.inferences),
            "unknowns": list(self.unknowns),
        }


# ========================================================================
# V16.1 Adaptive Learning Models
# ========================================================================

@dataclass
class LearnedItem:
    """Base class for all learned items with adaptive learning metadata."""
    # Core identity
    learning_id: str
    owner_id: str
    category: str  # LearningCategory value
    
    # Content
    title: str
    description: str
    summary: str = ""
    
    # Provenance and evidence
    provenance: str = "BEHAVIORAL_OBSERVATION"  # ProvenanceType value
    evidence: str = ""
    source_memory_ids: List[str] = field(default_factory=list)
    source_session_ids: List[str] = field(default_factory=list)
    
    # Confidence and validation
    confidence: float = 0.5          # 0.0 to 1.0
    status: str = "OBSERVED"         # LearningStatus value
    observation_count: int = 1       # Number of independent observations
    explicit_confirmation: bool = False  # Explicitly confirmed by user
    
    # Temporal tracking
    first_observed_at: float = field(default_factory=_now)
    last_observed_at: float = field(default_factory=_now)
    last_validated_at: Optional[float] = None
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)
    
    # Lifecycle
    superseded_by: Optional[str] = None
    supersedes: List[str] = field(default_factory=list)
    expires_at: Optional[float] = None
    
    # Context scoping
    project_id: Optional[str] = None
    goal_id: Optional[str] = None
    context_tags: List[str] = field(default_factory=list)
    
    # Related items
    related_learning_ids: List[str] = field(default_factory=list)
    contradicts_learning_ids: List[str] = field(default_factory=list)
    
    # Metadata
    tags: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        return d
    
    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "LearnedItem":
        return LearnedItem(
            learning_id=d.get("learning_id", ""),
            owner_id=d.get("owner_id", ""),
            category=d.get("category", ""),
            title=d.get("title", ""),
            description=d.get("description", ""),
            summary=d.get("summary", ""),
            provenance=d.get("provenance", "BEHAVIORAL_OBSERVATION"),
            evidence=d.get("evidence", ""),
            source_memory_ids=list(d.get("source_memory_ids", [])),
            source_session_ids=list(d.get("source_session_ids", [])),
            confidence=float(d.get("confidence", 0.5)),
            status=d.get("status", "OBSERVED"),
            observation_count=int(d.get("observation_count", 1)),
            explicit_confirmation=bool(d.get("explicit_confirmation", False)),
            first_observed_at=float(d.get("first_observed_at", _now())),
            last_observed_at=float(d.get("last_observed_at", _now())),
            last_validated_at=d.get("last_validated_at"),
            created_at=float(d.get("created_at", _now())),
            updated_at=float(d.get("updated_at", _now())),
            superseded_by=d.get("superseded_by"),
            supersedes=list(d.get("supersedes", [])),
            expires_at=d.get("expires_at"),
            project_id=d.get("project_id"),
            goal_id=d.get("goal_id"),
            context_tags=list(d.get("context_tags", [])),
            related_learning_ids=list(d.get("related_learning_ids", [])),
            contradicts_learning_ids=list(d.get("contradicts_learning_ids", [])),
            tags=list(d.get("tags", [])),
            metadata=d.get("metadata", {}),
        )
    
    def to_memory_record(self) -> MemoryRecord:
        """Convert to a MemoryRecord for storage."""
        return MemoryRecord(
            memory_id=f"learn_{self.learning_id}",
            owner_id=self.owner_id,
            memory_type=MemoryType.PREFERENCE,  # Reuse PREFERENCE type for learned items
            title=self.title,
            content=self.description,
            summary=self.summary,
            source="ADAPTIVE_LEARNING",
            confidence=self.confidence,
            confirmed=self.explicit_confirmation,
            tags=self.tags + [self.category.lower()],
            metadata={
                "learning_category": self.category,
                "learning_status": self.status,
                "provenance": self.provenance,
                "observation_count": self.observation_count,
                "explicit_confirmation": self.explicit_confirmation,
                "evidence": self.evidence,
                "source_memory_ids": self.source_memory_ids,
                "source_session_ids": self.source_session_ids,
                "last_validated_at": self.last_validated_at,
                "superseded_by": self.superseded_by,
                "supersedes": self.supersedes,
                "expires_at": self.expires_at,
                "project_id": self.project_id,
                "goal_id": self.goal_id,
                "context_tags": self.context_tags,
                "related_learning_ids": self.related_learning_ids,
                "contradicts_learning_ids": self.contradicts_learning_ids,
                **self.metadata,
            },
            search_text=f"{self.title} {self.description} {' '.join(self.tags)}",
        )


@dataclass
class LearnedPreference:
    """A learned preference with adaptive confidence tracking."""
    # Core identity
    learning_id: str
    owner_id: str
    
    # Preference content
    title: str
    description: str
    summary: str = ""
    
    # Preference specifics
    preference_type: str = "BEHAVIORAL"  # BEHAVIORAL, EXPLICIT, CONTEXTUAL
    strength: float = 0.5          # How strong the preference is (0-1)
    context_scope: str = "GLOBAL"  # GLOBAL, PROJECT, GOAL, SESSION
    
    # Provenance
    provenance: str = "BEHAVIORAL_OBSERVATION"
    evidence: str = ""
    source_memory_ids: List[str] = field(default_factory=list)
    
    # Confidence tracking
    confidence: float = 0.5
    status: str = "OBSERVED"
    observation_count: int = 1
    explicit_confirmation: bool = False
    correction_count: int = 0
    
    # Temporal
    first_observed_at: float = field(default_factory=_now)
    last_observed_at: float = field(default_factory=_now)
    last_validated_at: Optional[float] = None
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)
    
    # Context scoping
    project_id: Optional[str] = None
    goal_id: Optional[str] = None
    
    # Related/corrections
    superseded_by: Optional[str] = None
    correction_of: Optional[str] = None  # learning_id this corrects
    
    # Metadata
    tags: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        return d
    
    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "LearnedPreference":
        return LearnedPreference(
            learning_id=d.get("learning_id", ""),
            owner_id=d.get("owner_id", ""),
            title=d.get("title", ""),
            description=d.get("description", ""),
            summary=d.get("summary", ""),
            preference_type=d.get("preference_type", "BEHAVIORAL"),
            strength=float(d.get("strength", 0.5)),
            context_scope=d.get("context_scope", "GLOBAL"),
            provenance=d.get("provenance", "BEHAVIORAL_OBSERVATION"),
            evidence=d.get("evidence", ""),
            source_memory_ids=list(d.get("source_memory_ids", [])),
            confidence=float(d.get("confidence", 0.5)),
            status=d.get("status", "OBSERVED"),
            observation_count=int(d.get("observation_count", 1)),
            explicit_confirmation=bool(d.get("explicit_confirmation", False)),
            correction_count=int(d.get("correction_count", 0)),
            first_observed_at=float(d.get("first_observed_at", _now())),
            last_observed_at=float(d.get("last_observed_at", _now())),
            last_validated_at=d.get("last_validated_at"),
            created_at=float(d.get("created_at", _now())),
            updated_at=float(d.get("updated_at", _now())),
            project_id=d.get("project_id"),
            goal_id=d.get("goal_id"),
            superseded_by=d.get("superseded_by"),
            correction_of=d.get("correction_of"),
            tags=list(d.get("tags", [])),
            metadata=d.get("metadata", {}),
        )


@dataclass
class BehavioralPattern:
    """A detected recurring behavioral or work pattern."""
    # Core identity
    pattern_id: str
    owner_id: str
    
    # Pattern content
    title: str
    description: str
    summary: str = ""
    pattern_type: str = "BEHAVIORAL"  # BEHAVIORAL, WORK, INTERACTION, RECURRING_BLOCKER
    
    # Detection details
    detection_method: str = "FREQUENCY_ANALYSIS"
    evidence: str = ""
    source_memory_ids: List[str] = field(default_factory=list)
    source_session_ids: List[str] = field(default_factory=list)
    
    # Frequency tracking
    occurrence_count: int = 1
    first_occurrence_at: float = field(default_factory=_now)
    last_occurrence_at: float = field(default_factory=_now)
    occurrences: List[Dict[str, Any]] = field(default_factory=list)  # timestamp, context
    
    # Confidence and validation
    confidence: float = 0.5
    status: str = "OBSERVED"
    min_occurrences_for_confirmed: int = 3
    
    # Context scoping
    project_id: Optional[str] = None
    goal_id: Optional[str] = None
    context_tags: List[str] = field(default_factory=list)
    
    # Temporal
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)
    last_validated_at: Optional[float] = None
    expires_at: Optional[float] = None
    
    # Related patterns
    related_pattern_ids: List[str] = field(default_factory=list)
    superseded_by: Optional[str] = None
    
    # Metadata
    tags: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        return d
    
    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "BehavioralPattern":
        return BehavioralPattern(
            pattern_id=d.get("pattern_id", ""),
            owner_id=d.get("owner_id", ""),
            title=d.get("title", ""),
            description=d.get("description", ""),
            summary=d.get("summary", ""),
            pattern_type=d.get("pattern_type", "BEHAVIORAL"),
            detection_method=d.get("detection_method", "FREQUENCY_ANALYSIS"),
            evidence=d.get("evidence", ""),
            source_memory_ids=list(d.get("source_memory_ids", [])),
            source_session_ids=list(d.get("source_session_ids", [])),
            occurrence_count=int(d.get("occurrence_count", 1)),
            first_occurrence_at=float(d.get("first_occurrence_at", _now())),
            last_occurrence_at=float(d.get("last_occurrence_at", _now())),
            occurrences=d.get("occurrences", []),
            confidence=float(d.get("confidence", 0.5)),
            status=d.get("status", "OBSERVED"),
            min_occurrences_for_confirmed=int(d.get("min_occurrences_for_confirmed", 3)),
            project_id=d.get("project_id"),
            goal_id=d.get("goal_id"),
            context_tags=list(d.get("context_tags", [])),
            created_at=float(d.get("created_at", _now())),
            updated_at=float(d.get("updated_at", _now())),
            last_validated_at=d.get("last_validated_at"),
            expires_at=d.get("expires_at"),
            related_pattern_ids=list(d.get("related_pattern_ids", [])),
            superseded_by=d.get("superseded_by"),
            tags=list(d.get("tags", [])),
            metadata=d.get("metadata", {}),
        )


@dataclass
class UserCorrection:
    """An explicit user correction to a learned item or assumption."""
    correction_id: str
    owner_id: str
    
    # What was corrected
    target_learning_id: str  # The learning item being corrected
    target_type: str  # "PREFERENCE", "PATTERN", "ASSUMPTION", "LESSON"
    
    # Correction content
    original_content: str
    corrected_content: str
    correction_reason: str = ""
    
    # Context
    project_id: Optional[str] = None
    goal_id: Optional[str] = None
    context_tags: List[str] = field(default_factory=list)
    
    # Validation
    explicit: bool = True
    confidence: float = 1.0
    verified: bool = True
    
    # Temporal
    created_at: float = field(default_factory=_now)
    applied_at: Optional[float] = None
    
    # Metadata
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        return d
    
    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "UserCorrection":
        return UserCorrection(
            correction_id=d.get("correction_id", ""),
            owner_id=d.get("owner_id", ""),
            target_learning_id=d.get("target_learning_id", ""),
            target_type=d.get("target_type", ""),
            original_content=d.get("original_content", ""),
            corrected_content=d.get("corrected_content", ""),
            correction_reason=d.get("correction_reason", ""),
            project_id=d.get("project_id"),
            goal_id=d.get("goal_id"),
            context_tags=list(d.get("context_tags", [])),
            explicit=bool(d.get("explicit", True)),
            confidence=float(d.get("confidence", 1.0)),
            verified=bool(d.get("verified", True)),
            created_at=float(d.get("created_at", _now())),
            applied_at=d.get("applied_at"),
            metadata=d.get("metadata", {}),
        )


@dataclass
class ExecutionLesson:
    """A lesson learned from verified execution outcomes."""
    lesson_id: str
    owner_id: str
    
    # Lesson content
    title: str
    description: str
    summary: str = ""
    lesson_type: str = "SUCCESS_PATTERN"  # SUCCESS_PATTERN, FAILURE_PATTERN, RECOVERY_STRATEGY, TECHNICAL_SOLUTION
    
    # Source execution
    execution_ids: List[str] = field(default_factory=list)
    execution_count: int = 0
    successful_count: int = 0
    failed_count: int = 0
    
    # Lesson content
    pattern: str = ""
    conditions: List[str] = field(default_factory=list)  # When this applies
    actions: List[str] = field(default_factory=list)     # What to do
    avoidances: List[str] = field(default_factory=list)  # What to avoid
    
    # Confidence and verification
    confidence: float = 0.5
    status: str = "OBSERVED"
    verified: bool = False
    verification_source: str = ""
    
    # Context scoping
    project_id: Optional[str] = None
    domain: Optional[str] = None
    context_tags: List[str] = field(default_factory=list)
    
    # Temporal
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)
    last_validated_at: Optional[float] = None
    
    # Metadata
    tags: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        return d
    
    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "ExecutionLesson":
        return ExecutionLesson(
            lesson_id=d.get("lesson_id", ""),
            owner_id=d.get("owner_id", ""),
            title=d.get("title", ""),
            description=d.get("description", ""),
            summary=d.get("summary", ""),
            lesson_type=d.get("lesson_type", "SUCCESS_PATTERN"),
            execution_ids=list(d.get("execution_ids", [])),
            execution_count=int(d.get("execution_count", 0)),
            successful_count=int(d.get("successful_count", 0)),
            failed_count=int(d.get("failed_count", 0)),
            pattern=d.get("pattern", ""),
            conditions=list(d.get("conditions", [])),
            actions=list(d.get("actions", [])),
            avoidances=list(d.get("avoidances", [])),
            confidence=float(d.get("confidence", 0.5)),
            status=d.get("status", "OBSERVED"),
            verified=bool(d.get("verified", False)),
            verification_source=d.get("verification_source", ""),
            project_id=d.get("project_id"),
            domain=d.get("domain"),
            context_tags=list(d.get("context_tags", [])),
            created_at=float(d.get("created_at", _now())),
            updated_at=float(d.get("updated_at", _now())),
            last_validated_at=d.get("last_validated_at"),
            tags=list(d.get("tags", [])),
            metadata=d.get("metadata", {}),
        )


@dataclass
class MemoryFeedback:
    """Feedback on memory usefulness and relevance."""
    feedback_id: str
    owner_id: str
    memory_id: str
    memory_type: str
    
    # Feedback type
    feedback_type: str = "USEFUL"  # USEFUL, NOT_USEFUL, IRRELEVANT, OUTDATED, CONFIRMED, CORRECTED, DISMISSED
    
    # Context
    query: Optional[str] = None
    session_id: Optional[str] = None
    project_id: Optional[str] = None
    
    # Feedback details
    explicit: bool = False
    reason: str = ""
    confidence: float = 0.5
    
    # Impact
    relevance_delta: float = 0.0  # How much this changes relevance score
    
    # Temporal
    created_at: float = field(default_factory=_now)
    
    # Metadata
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        return d
    
    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "MemoryFeedback":
        return MemoryFeedback(
            feedback_id=d.get("feedback_id", ""),
            owner_id=d.get("owner_id", ""),
            memory_id=d.get("memory_id", ""),
            memory_type=d.get("memory_type", ""),
            feedback_type=d.get("feedback_type", "USEFUL"),
            query=d.get("query"),
            session_id=d.get("session_id"),
            project_id=d.get("project_id"),
            explicit=bool(d.get("explicit", False)),
            reason=d.get("reason", ""),
            confidence=float(d.get("confidence", 0.5)),
            relevance_delta=float(d.get("relevance_delta", 0.0)),
            created_at=float(d.get("created_at", _now())),
            metadata=d.get("metadata", {}),
        )
# ========================================================================

@dataclass
class MemorySearchQuery:
    """Query for memory search."""
    owner_id: str
    query: str = ""
    memory_types: Optional[List[MemoryType]] = None
    project_id: Optional[str] = None
    task_id: Optional[str] = None
    include_consolidated: bool = True
    include_resolutions: bool = True
    include_syntheses: bool = True
    include_lessons: bool = True
    include_knowledge: bool = True
    include_skills: bool = True
    include_preferences: bool = True
    min_confidence: float = 0.0
    max_results: int = 20
    enable_semantic: bool = True
    enable_lexical: bool = True
    recency_days: Optional[int] = None
    tags: List[str] = field(default_factory=list)
    tags_mode: str = "ANY"  # ANY, ALL, NONE
    weights: Optional[HybridRankingWeights] = None


@dataclass
class MemorySearchResult:
    """Result of a memory search."""
    query: MemorySearchQuery
    memories: List["MemoryRecord"] = field(default_factory=list)
    total_count: int = 0
    retrieval_mode: str = "HYBRID"  # HYBRID, SEMANTIC, LEXICAL, DEGRADED
    retrieval_latency_ms: float = 0.0
    semantic_candidates: int = 0
    lexical_candidates: int = 0
    merged_candidates: int = 0
    conflicts: List[Dict[str, Any]] = field(default_factory=list)
    entity_resolutions: List[str] = field(default_factory=list)  # resolution_ids


# ========================================================================
# V16 Configuration
# ========================================================================

# Embedding configuration
V16_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
V16_EMBEDDING_DIMENSION = 384
V16_EMBEDDING_BATCH_SIZE = 32
V16_EMBEDDING_CACHE_SIZE = 10000

# Retrieval limits
V16_MAX_LEXICAL_CANDIDATES = 25
V16_MAX_SEMANTIC_CANDIDATES = 25
V16_MAX_MERGED_CANDIDATES = 50
V16_MAX_RESULTS = 20

# Consolidation thresholds
V16_CONSOLIDATION_MIN_CONFIDENCE = 0.6
V16_CONSOLIDATION_MIN_SOURCES = 2
V16_CONSOLIDATION_SIMILARITY_THRESHOLD = 0.75

# Entity resolution thresholds
V16_ENTITY_RESOLUTION_SIMILARITY_THRESHOLD = 0.85
V16_ENTITY_RESOLUTION_MIN_CONFIDENCE = 0.7

# Synthesis thresholds
V16_SYNTHESIS_MIN_CONFIDENCE = 0.6
V16_SYNTHESIS_MIN_SOURCES = 3

# Embedding cache
V16_EMBEDDING_CACHE_SIZE = 10000
V16_EMBEDDING_BATCH_SIZE = 32
V16_EMBEDDING_CACHE_TTL_HOURS = 24

# Retrieval thresholds
V16_SEMANTIC_SIMILARITY_THRESHOLD = 0.40
V16_RELEVANCE_THRESHOLD = 0.25
V16_MAX_RETRIEVAL_RECORDS = 20

# Lifecycle
V16_MEMORY_TTL_DAYS = 365
V16_SUPERSEDED_TTL_DAYS = 30
V16_ARCHIVED_TTL_DAYS = 90

# Hybrid ranking weights (6-factor) - defined locally to avoid
# triggering memory/__init__.py top-level imports which hang Python 3.11
class HybridRankingWeights:
    """"
    Canonical, validated, configurable weights for the V5.2.4 six-factor hybrid ranking formula.
    Weights must be non-negative, finite numbers and sum to exactly 1.00 within 1e-6 tolerance.
    """
    __slots__ = (
        "weight_lexical",
        "weight_semantic",
        "weight_importance",
        "weight_recency",
        "weight_confidence",
        "weight_project",
    )

    def __init__(
        self,
        weight_lexical: float = 0.25,
        weight_semantic: float = 0.35,
        weight_importance: float = 0.15,
        weight_recency: float = 0.10,
        weight_confidence: float = 0.05,
        weight_project: float = 0.10,
    ):
        self.weight_lexical = float(weight_lexical)
        self.weight_semantic = float(weight_semantic)
        self.weight_importance = float(weight_importance)
        self.weight_recency = float(weight_recency)
        self.weight_confidence = float(weight_confidence)
        self.weight_project = float(weight_project)
        self.validate()

    def validate(self) -> None:
        import math
        weights = (
            self.weight_lexical,
            self.weight_semantic,
            self.weight_importance,
            self.weight_recency,
            self.weight_confidence,
            self.weight_project,
        )
        for w in weights:
            if math.isnan(w) or math.isinf(w) or w < 0.0:
                raise ValueError(
                    f"HybridRankingWeights: all weights must be non-negative finite numbers, got {w}"
                )
        total = sum(weights)
        if abs(total - 1.0) > 1e-6:
            raise ValueError(
                f"HybridRankingWeights must sum to 1.00 within 1e-6 tolerance, got {total:.6f}"
            )

    def to_dict(self) -> dict:
        return {
            "weight_lexical": self.weight_lexical,
            "weight_semantic": self.weight_semantic,
            "weight_importance": self.weight_importance,
            "weight_recency": self.weight_recency,
            "weight_confidence": self.weight_confidence,
            "weight_project": self.weight_project,
        }



DEFAULT_HYBRID_WEIGHTS = HybridRankingWeights()

V16_HYBRID_WEIGHTS = HybridRankingWeights(
    weight_lexical=0.25,
    weight_semantic=0.35,
    weight_importance=0.15,
    weight_recency=0.10,
    weight_confidence=0.05,
    weight_project=0.10,
)

DEFAULT_HYBRID_WEIGHTS = HybridRankingWeights()


# ========================================================================
# V16 Search Result Models
# ========================================================================

@dataclass
class SemanticMatch:
    """Semantic search match result."""
    memory_id: str
    similarity: float
    distance: float
    record: Optional["MemoryRecord"] = None
    model: str = ""
    model_version: str = ""


@dataclass
class LexicalMatch:
    """Lexical (keyword) match result."""
    memory_id: str
    score: float
    matched_terms: List[str] = field(default_factory=list)
    record: Optional["MemoryRecord"] = None


# ========================================================================
# V16 Consolidation Result
# ========================================================================

@dataclass
class ConsolidationResult:
    """Result of a consolidation operation."""
    success: bool
    consolidated_memory_id: Optional[str] = None
    source_memory_ids: List[str] = field(default_factory=list)
    consolidation_confidence: float = 0.0
    error: Optional[str] = None
    warnings: List[str] = field(default_factory=list)
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "consolidated_memory_id": self.consolidated_memory_id,
            "source_memory_ids": self.source_memory_ids,
            "consolidation_confidence": self.consolidation_confidence,
            "error": self.error,
            "warnings": self.warnings,
        }


# ========================================================================
# V16 Entity Resolution Result
# ========================================================================

@dataclass
class EntityResolutionResult:
    """Result of entity resolution."""
    success: bool
    resolution_id: Optional[str] = None
    canonical_entity_id: Optional[str] = None
    merged_memory_ids: List[str] = field(default_factory=list)
    resolution_confidence: float = 0.0
    relationships: List[Dict[str, Any]] = field(default_factory=list)
    error: Optional[str] = None
    warnings: List[str] = field(default_factory=list)
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "resolution_id": self.resolution_id,
            "canonical_entity_id": self.canonical_entity_id,
            "merged_memory_ids": self.merged_memory_ids,
            "resolution_confidence": self.resolution_confidence,
            "relationships": self.relationships,
            "error": self.error,
            "warnings": self.warnings,
        }


# ========================================================================
# V16 Synthesis Result
# ========================================================================

@dataclass
class SynthesisResult:
    """Result of a cross-session synthesis operation."""
    success: bool
    synthesis_id: Optional[str] = None
    title: str = ""
    content: str = ""
    summary: str = ""
    confidence: float = 0.0
    key_insights: List[str] = field(default_factory=list)
    action_items: List[str] = field(default_factory=list)
    decisions: List[str] = field(default_factory=list)
    open_questions: List[str] = field(default_factory=list)
    patterns_detected: List[str] = field(default_factory=list)
    error: Optional[str] = None
    warnings: List[str] = field(default_factory=list)
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "synthesis_id": self.synthesis_id,
            "title": self.title,
            "content": self.content,
            "summary": self.summary,
            "confidence": self.confidence,
            "key_insights": self.key_insights,
            "action_items": self.action_items,
            "decisions": self.decisions,
            "open_questions": self.open_questions,
            "patterns_detected": self.patterns_detected,
            "error": self.error,
            "warnings": self.warnings,
        }


# ========================================================================
# V16 Memory Lifecycle Events
# ========================================================================

class MemoryLifecycleEventType(str, Enum):
    """Types of memory lifecycle events."""
    CREATED = "CREATED"
    UPDATED = "UPDATED"
    ACCESSED = "ACCESSED"
    SUPERSEDED = "SUPERSEDED"
    ARCHIVED = "ARCHIVED"
    DELETED = "DELETED"
    EXPIRED = "EXPIRED"
    CONSOLIDATED = "CONSOLIDATED"
    RESOLVED = "RESOLVED"
    SYNTHESIZED = "SYNTHESIZED"
    EMBEDDED = "EMBEDDED"
    SUPERSEDES = "SUPERSEDES"  # This memory supersedes another


@dataclass
class MemoryLifecycleEvent:
    """Event in a memory's lifecycle."""
    event_id: str
    memory_id: str
    owner_id: str
    event_type: MemoryLifecycleEventType
    timestamp: float = field(default_factory=_now)
    actor: str = "SYSTEM"  # SYSTEM, USER, CONSOLIDATION_ENGINE, RESOLUTION_ENGINE, SYNTHESIS_ENGINE
    previous_state: Optional[str] = None
    new_state: Optional[str] = None
    details: Dict[str, Any] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_id": self.event_id,
            "memory_id": self.memory_id,
            "owner_id": self.owner_id,
            "event_type": self.event_type.value,
            "timestamp": self.timestamp,
            "actor": self.actor,
            "previous_state": self.previous_state,
            "new_state": self.new_state,
            "details": self.details,
            "metadata": self.metadata,
        }


# ========================================================================
# V16 Memory Access Log
# ========================================================================

@dataclass
class MemoryAccessLog:
    """Log of memory access for analytics and relevance tuning."""
    log_id: str
    memory_id: str
    owner_id: str
    timestamp: float = field(default_factory=_now)
    access_type: str = "READ"  # READ, WRITE, SEARCH_MATCH
    query: Optional[str] = None
    search_rank: Optional[int] = None
    relevance_score: Optional[float] = None
    session_id: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "log_id": self.log_id,
            "memory_id": self.memory_id,
            "owner_id": self.owner_id,
            "timestamp": self.timestamp,
            "access_type": self.access_type,
            "query": self.query,
            "search_rank": self.search_rank,
            "relevance_score": self.relevance_score,
            "session_id": self.session_id,
            "metadata": self.metadata,
        }
