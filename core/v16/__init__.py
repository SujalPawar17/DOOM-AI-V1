"""
DOOM V16.1 — Adaptive Memory & Learning Intelligence.

Extends V16.0 Advanced Memory Intelligence with:
- Adaptive preference learning from repeated interactions
- Behavioral and work pattern detection
- Memory feedback and adaptive relevance
- Execution lesson learning from verified outcomes
- Memory decay and validation
- Conversation integration for learned patterns
"""

from core.v16.models import (
    MemoryRecord,
    MemoryType,
    ConsolidationStatus,
    EntityResolutionStatus,
    SynthesisScope,
    LearningCategory,
    LearningStatus,
    ProvenanceType,
    MemoryRecord,
    ConsolidatedMemory,
    EntityResolution,
    CrossSessionSynthesis,
    LearnedItem,
    LearnedPreference,
    BehavioralPattern,
    UserCorrection,
    ExecutionLesson,
    MemoryFeedback,
    MemorySearchQuery,
    MemorySearchResult,
    SemanticMatch,
    LexicalMatch,
    ConsolidationResult,
    EntityResolutionResult,
    SynthesisResult,
    MemorySearchQuery,
    MemorySearchResult,
    SemanticMatch,
    LexicalMatch,
    ConsolidationResult,
    EntityResolutionResult,
    SynthesisResult,
    V16_EMBEDDING_MODEL,
    V16_EMBEDDING_DIMENSION,
    V16_EMBEDDING_BATCH_SIZE,
    V16_EMBEDDING_CACHE_SIZE,
    V16_EMBEDDING_CACHE_TTL_HOURS,
    V16_MAX_LEXICAL_CANDIDATES,
    V16_MAX_SEMANTIC_CANDIDATES,
    V16_MAX_MERGED_CANDIDATES,
    V16_MAX_RESULTS,
    V16_SEMANTIC_SIMILARITY_THRESHOLD,
    V16_RELEVANCE_THRESHOLD,
    V16_MAX_RETRIEVAL_RECORDS,
    V16_HYBRID_WEIGHTS,
    V16_EMBEDDING_BATCH_SIZE,
    V16_EMBEDDING_CACHE_SIZE,
    V16_EMBEDDING_CACHE_TTL_HOURS,
    V16_SEMANTIC_SIMILARITY_THRESHOLD,
    V16_RELEVANCE_THRESHOLD,
    V16_MAX_RETRIEVAL_RECORDS,
    V16_HYBRID_WEIGHTS,
)

from core.v16.store import (
    V16PersonalStore,
    get_v16_store,
    reset_v16_store,
)

from core.v16.consolidation import (
    ConsolidationEngine,
    get_consolidation_engine,
    reset_consolidation_engine,
)

from core.v16.entity_resolution import (
    EntityResolutionEngine,
    get_entity_resolution_engine,
    reset_entity_resolution_engine,
)

from core.v16.synthesis import (
    SynthesisEngine,
    get_synthesis_engine,
    reset_synthesis_engine,
)

from core.v16.search import (
    MemorySearchEngine,
    get_search_engine,
    reset_search_engine,
)

from core.v16.adaptive_learning import (
    PreferenceLearningEngine,
    get_preference_learning_engine,
    reset_preference_learning_engine,
    PatternDetectionEngine,
    get_pattern_detection_engine,
    reset_pattern_detection_engine,
    FeedbackEngine,
    get_feedback_engine,
    reset_feedback_engine,
    ExecutionLessonEngine,
    get_execution_lesson_engine,
    reset_execution_lesson_engine,
    DecayValidationEngine,
    get_decay_validation_engine,
    reset_decay_validation_engine,
)

__all__ = [
    # Models
    "MemoryRecord",
    "MemoryType",
    "ConsolidationStatus",
    "EntityResolutionStatus",
    "SynthesisScope",
    "LearningCategory",
    "LearningStatus",
    "ProvenanceType",
    "ConsolidatedMemory",
    "EntityResolution",
    "CrossSessionSynthesis",
    "LearnedItem",
    "LearnedPreference",
    "BehavioralPattern",
    "UserCorrection",
    "ExecutionLesson",
    "MemoryFeedback",
    "MemorySearchQuery",
    "MemorySearchResult",
    "SemanticMatch",
    "LexicalMatch",
    "ConsolidationResult",
    "EntityResolutionResult",
    "SynthesisResult",
    # Configuration
    "V16_EMBEDDING_MODEL",
    "V16_EMBEDDING_DIMENSION",
    "V16_EMBEDDING_BATCH_SIZE",
    "V16_EMBEDDING_CACHE_SIZE",
    "V16_EMBEDDING_CACHE_TTL_HOURS",
    "V16_MAX_LEXICAL_CANDIDATES",
    "V16_MAX_SEMANTIC_CANDIDATES",
    "V16_MAX_MERGED_CANDIDATES",
    "V16_MAX_RESULTS",
    "V16_SEMANTIC_SIMILARITY_THRESHOLD",
    "V16_RELEVANCE_THRESHOLD",
    "V16_MAX_RETRIEVAL_RECORDS",
    "V16_HYBRID_WEIGHTS",
    # Stores and engines
    "V16PersonalStore",
    "get_v16_store",
    "reset_v16_store",
    "ConsolidationEngine",
    "get_consolidation_engine",
    "reset_consolidation_engine",
    "EntityResolutionEngine",
    "get_entity_resolution_engine",
    "reset_entity_resolution_engine",
    "SynthesisEngine",
    "get_synthesis_engine",
    "reset_synthesis_engine",
    "MemorySearchEngine",
    "get_search_engine",
    "reset_search_engine",
    # V16.1 Adaptive Learning Engines
    "PreferenceLearningEngine",
    "get_preference_learning_engine",
    "reset_preference_learning_engine",
    "PatternDetectionEngine",
    "get_pattern_detection_engine",
    "reset_pattern_detection_engine",
    "FeedbackEngine",
    "get_feedback_engine",
    "reset_feedback_engine",
    "ExecutionLessonEngine",
    "get_execution_lesson_engine",
    "reset_execution_lesson_engine",
    "DecayValidationEngine",
    "get_decay_validation_engine",
    "reset_decay_validation_engine",
    # Global instance
    "v16_store",
]