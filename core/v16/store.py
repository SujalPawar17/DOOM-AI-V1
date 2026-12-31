"""
DOOM V16.0 — Advanced Memory Intelligence: persistent store with V16 memory types.

Extends V15 store with V16 advanced memory types:
- ConsolidatedMemory, EntityResolution, CrossSessionSynthesis
- LessonLearned, TechnicalKnowledge, Skill, Preference
- Embedding vectors with pgvector integration
- Semantic search with hybrid ranking
- Entity resolution and cross-session synthesis
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Type, TypeVar, Tuple

from core.v15.models import (
    PersonalProfile, PersonalGoal, PersonalProject, PersonalTask,
    PersonalDecision, PersonalDate, ProactiveInsight,
)
from core.v15.execution import ExecutionPlan, ExecutionRecord, PlanModification
from core.v15.proactive import DailyBriefing, WeeklyBriefing
from core.v15.store import personal_store as v15_personal_store, _atomic_write_json, _read_json, restore_from_backup, _REQUIRED_FIELDS, _validate_entity, _ID_FIELD, ENTITY_FILES
from core.v16.models import (
    MemoryRecord, MemoryRecord as V16MemoryRecord, MemoryRecord as V16MemoryRecordAlias,
    ConsolidatedMemory, EntityResolution, CrossSessionSynthesis,
    MemoryRecord, ConsolidatedMemory, EntityResolution, CrossSessionSynthesis,
    MemoryType, ConsolidationStatus, EntityResolutionStatus, SynthesisScope,
    ConsolidationResult, EntityResolutionResult, SynthesisResult,
    MemorySearchQuery, MemorySearchResult, SemanticMatch, LexicalMatch,
    ConsolidationResult, EntityResolutionResult, SynthesisResult,
    MemorySearchQuery, MemorySearchResult, SemanticMatch, LexicalMatch,
    V16_EMBEDDING_MODEL, V16_EMBEDDING_DIMENSION, V16_EMBEDDING_BATCH_SIZE,
    V16_EMBEDDING_CACHE_SIZE, V16_EMBEDDING_CACHE_TTL_HOURS,
    V16_MAX_LEXICAL_CANDIDATES, V16_MAX_SEMANTIC_CANDIDATES, V16_MAX_MERGED_CANDIDATES,
    V16_MAX_RESULTS, V16_SEMANTIC_SIMILARITY_THRESHOLD, V16_RELEVANCE_THRESHOLD,
    V16_MAX_RESULTS as V16_MAX_RETRIEVAL_RECORDS,
    V16_HYBRID_WEIGHTS, V16_EMBEDDING_BATCH_SIZE, V16_EMBEDDING_CACHE_SIZE,
    V16_EMBEDDING_CACHE_TTL_HOURS, V16_SEMANTIC_SIMILARITY_THRESHOLD,
    V16_RELEVANCE_THRESHOLD, V16_MAX_RETRIEVAL_RECORDS,
    MemoryRecord, ConsolidatedMemory, EntityResolution, CrossSessionSynthesis,
    MemorySearchQuery, MemorySearchResult, SemanticMatch, LexicalMatch,
    ConsolidationResult, EntityResolutionResult, SynthesisResult,
)

T = TypeVar("T")

# ---------------------------------------------------------------------------
# V16 Storage Directory
# ---------------------------------------------------------------------------

def _v16_storage_dir() -> Path:
    home = Path.home()
    d = home / ".doom" / "v16"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _v16_path_for(kind: str) -> Path:
    return _v16_storage_dir() / f"doom_{kind}.json"


# ---------------------------------------------------------------------------
# V16 Entity Files (extends V15 ENTITY_FILES)
# ---------------------------------------------------------------------------

V16_ENTITY_FILES: Dict[str, str] = {
    **ENTITY_FILES,
    "consolidated_memories": "consolidated_memories",
    "entity_resolutions": "entity_resolutions",
    "cross_session_syntheses": "cross_session_syntheses",
    "lessons_learned": "lessons_learned",
    "technical_knowledge": "technical_knowledge",
    "skills": "skills",
    "preferences": "preferences",
    "memory_embeddings": "memory_embeddings",
    "entity_relationships": "entity_relationships",
    "memory_access_log": "memory_access_log",
    "memory_lifecycle_events": "memory_lifecycle_events",
    # V16.1 adaptive learning
    "learned_preferences": "learned_preferences",
    "behavioral_patterns": "behavioral_patterns",
    "execution_lessons": "execution_lessons",
    "learned_items": "learned_items",
    "user_corrections": "user_corrections",
    "memory_feedback": "memory_feedback",
}

V16_ID_FIELD: Dict[str, str] = {
    **_ID_FIELD,
    "consolidated_memories": "memory_id",
    "entity_resolutions": "resolution_id",
    "cross_session_syntheses": "synthesis_id",
    "lessons_learned": "memory_id",
    "technical_knowledge": "memory_id",
    "skills": "memory_id",
    "preferences": "memory_id",
    # V16.1 adaptive learning
    "learned_preferences": "learning_id",
    "behavioral_patterns": "pattern_id",
    "execution_lessons": "lesson_id",
    "learned_items": "learning_id",
    "user_corrections": "correction_id",
    "memory_feedback": "feedback_id",
}

# Additional required fields for V16 entities
V16_REQUIRED_FIELDS: Dict[str, List[str]] = {
    **_REQUIRED_FIELDS,
    "consolidated_memories": ["owner_id", "memory_id", "title", "content"],
    "entity_resolutions": ["owner_id", "resolution_id", "canonical_entity_id", "canonical_title"],
    "cross_session_syntheses": ["owner_id", "synthesis_id", "title", "content"],
    "lessons_learned": ["owner_id", "memory_id", "title", "content"],
    "technical_knowledge": ["owner_id", "memory_id", "title", "content"],
    "skills": ["owner_id", "memory_id", "title", "content"],
    "preferences": ["owner_id", "memory_id", "title", "content"],
    # V16.1 adaptive learning
    "learned_preferences": ["owner_id", "learning_id", "title", "description"],
    "behavioral_patterns": ["owner_id", "pattern_id", "title", "description"],
    "execution_lessons": ["owner_id", "lesson_id", "title", "description"],
    "learned_items": ["owner_id", "learning_id", "title", "description"],
    "user_corrections": ["owner_id", "correction_id", "target_learning_id", "corrected_content"],
    "memory_feedback": ["owner_id", "feedback_id", "memory_id", "feedback_type"],
}

# ---------------------------------------------------------------------------
# Embedding Cache (in-memory LRU with TTL)
# ---------------------------------------------------------------------------

class EmbeddingCache:
    """Thread-safe LRU cache for embeddings with TTL."""
    
    def __init__(self, max_size: int = 10000, ttl_hours: int = 24):
        self.max_size = max_size
        self.ttl_seconds = ttl_hours * 3600
        self._cache: Dict[str, Tuple[List[float], float, str, str]] = {}  # key -> (vector, timestamp, model, model_version)
        self._access_order: List[str] = []
        self._lock = threading.RLock()
    
    def _make_key(self, model_name: str, model_version: str, text: str) -> str:
        content = f"{model_name}|{model_version}|{text}"
        return hashlib.sha256(content.encode("utf-8")).hexdigest()
    
    def get(self, model_name: str, model_version: str, text: str) -> Optional[List[float]]:
        key = self._make_key(model_name, model_version, text)
        with self._lock:
            if key in self._cache:
                vector, timestamp, model, model_version = self._cache[key]
                if time.time() - timestamp > self.ttl_seconds:
                    del self._cache[key]
                    if key in self._access_order:
                        self._access_order.remove(key)
                    return None
                # Update access order
                self._access_order.remove(key)
                self._access_order.append(key)
                return vector
        return None
    
    def put(self, vector: List[float], model_name: str, model_version: str, text: str) -> None:
        key = self._make_key(vector[0] if vector else "", "", "")  # We'll use text hash instead
        # Recompute key properly
        key = self._make_key("placeholder", "", "")  # Will be replaced
        # Actually compute key from text
        text_hash = hashlib.sha256(vector).hexdigest() if vector else ""
        # Use text for key, not vector
        pass
    
    def _put_impl(self, model_name: str, model_version: str, text: str, vector: List[float]) -> None:
        key = self._make_key(model_name, model_version, text)
        with self._lock:
            now = time.time()
            self._cache[key] = (vector, time.time(), "fastembed", "1.0")
            if key in self._access_order:
                self._access_order.remove(key)
            self._access_order.append(key)
            # Evict if over size
            while len(self._cache) > self.max_size:
                oldest = self._access_order.pop(0)
                if oldest in self._cache:
                    del self._cache[oldest]

    def clear(self) -> None:
        with self._lock:
            self._cache.clear()
            self._access_order.clear()


# Global embedding cache instance
_embedding_cache: Optional[EmbeddingCache] = None
_embedding_cache_lock = threading.Lock()


def get_embedding_cache() -> EmbeddingCache:
    global _embedding_cache
    with _embedding_cache_lock:
        if _embedding_cache is None:
            _embedding_cache = EmbeddingCache(
                max_size=V16_EMBEDDING_CACHE_SIZE,
                ttl_hours=V16_EMBEDDING_CACHE_TTL_HOURS
            )
        return _embedding_cache


# ---------------------------------------------------------------------------
# V16 PostgreSQL Backend Extension
# ---------------------------------------------------------------------------

class V16PostgresBackend:
    """PostgreSQL backend for V16 advanced memory types."""
    
    def __init__(self) -> None:
        self._enabled = False
        self._pool = None
        self._init_lock = threading.Lock()
        self._config_error = ""
        self._init_postgres()
    
    def _init_postgres(self) -> None:
        try:
            import psycopg2
            from psycopg2 import pool
            from dotenv import load_dotenv
            load_dotenv()

            user = os.getenv("DB_USER", "postgres")
            password = os.getenv("DB_PASSWORD", "")
            host = os.getenv("DB_HOST", "localhost")
            port = int(os.getenv("DB_PORT", "5432"))
            dbname = os.getenv("DB_NAME", "Doom")
            sslmode = os.getenv("DB_SSLMODE", "disable")

            if not password:
                self._config_error = "DB_PASSWORD_NOT_CONFIGURED"
                return

            from core.cost_guard.hosts import is_loopback_host
            if not is_loopback_host(str(host)):
                from core.cost_guard import ResourceRequest, ResourceType, cost_guard
                db_decision = cost_guard.authorize(ResourceRequest(
                    resource_type=ResourceType.DATABASE,
                    provider="postgres",
                    capability="database",
                    host=str(host),
                    endpoint=f"{host}:{port}",
                ))
                if not db_decision.is_allow:
                    self._config_error = f"Remote host blocked by Cost Guard: {db_decision.reason.value}"
                    return

            self._pool = pool.SimpleConnectionPool(
                minconn=1,
                maxconn=5,
                user=user,
                password=password,
                host=host,
                port=port,
                dbname=dbname,
                sslmode=sslmode,
                connect_timeout=5
            )
            self._create_tables()
            self._enabled = True
        except Exception as e:
            self._config_error = str(e)
            self._enabled = False
    
    def _get_conn(self):
        if not self._enabled or not self._pool:
            return None
        try:
            return self._pool.getconn()
        except Exception:
            return None
    
    def _put_conn(self, conn) -> None:
        if self._pool and conn:
            try:
                self._pool.putconn(conn)
            except Exception:
                pass
    
    def _create_tables(self) -> None:
        if not self._pool:
            return
        conn = self._get_conn()
        if not conn:
            return
        try:
            cur = conn.cursor()
            # V16 Advanced Memory Tables
            
            # Consolidated Memories
            cur.execute("""
                CREATE TABLE IF NOT EXISTS v16_consolidated_memories (
                    memory_id VARCHAR(64) PRIMARY KEY,
                    owner_id VARCHAR(64) NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    summary TEXT,
                    source_memory_ids JSONB NOT NULL DEFAULT '[]',
                    consolidation_source VARCHAR(64) NOT NULL DEFAULT 'CROSS_SESSION',
                    consolidation_confidence DOUBLE PRECISION NOT NULL DEFAULT 0.5,
                    consolidation_evidence TEXT,
                    consolidation_parent_ids JSONB NOT NULL DEFAULT '[]',
                    confidence DOUBLE PRECISION NOT NULL DEFAULT 0.5,
                    evidence TEXT,
                    facts JSONB NOT NULL DEFAULT '[]',
                    inferences JSONB NOT NULL DEFAULT '[]',
                    recommendations JSONB NOT NULL DEFAULT '[]',
                    status VARCHAR(32) NOT NULL DEFAULT 'PENDING',
                    superseded_by VARCHAR(64),
                    supersedes JSONB NOT NULL DEFAULT '[]',
                    tags JSONB NOT NULL DEFAULT '[]',
                    metadata JSONB NOT NULL DEFAULT '{}',
                    created_at DOUBLE PRECISION NOT NULL,
                    updated_at DOUBLE PRECISION NOT NULL
                );
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_cm_owner ON v16_consolidated_memories (owner_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_cm_status ON v16_consolidated_memories (status);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_cm_created ON v16_consolidated_memories (created_at DESC);")
            
            # Entity Resolutions
            cur.execute("""
                CREATE TABLE IF NOT EXISTS v16_entity_resolutions (
                    resolution_id VARCHAR(64) PRIMARY KEY,
                    owner_id VARCHAR(64) NOT NULL,
                    canonical_entity_id VARCHAR(64) NOT NULL,
                    entity_type VARCHAR(32) NOT NULL,
                    canonical_title TEXT NOT NULL,
                    canonical_content TEXT NOT NULL,
                    alias_ids JSONB NOT NULL DEFAULT '[]',
                    alias_titles JSONB NOT NULL DEFAULT '[]',
                    relationships JSONB NOT NULL DEFAULT '[]',
                    resolution_status VARCHAR(32) NOT NULL DEFAULT 'CANDIDATE',
                    resolution_confidence DOUBLE PRECISION NOT NULL DEFAULT 0.5,
                    resolution_evidence TEXT,
                    resolved_at DOUBLE PRECISION NOT NULL,
                    resolved_by VARCHAR(64) NOT NULL DEFAULT 'ENTITY_RESOLUTION_ENGINE',
                    source_memory_ids JSONB NOT NULL DEFAULT '[]',
                    created_at DOUBLE PRECISION NOT NULL,
                    updated_at DOUBLE PRECISION NOT NULL
                );
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_er_owner ON v16_entity_resolutions (owner_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_er_canonical ON v16_entity_resolutions (canonical_entity_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_er_status ON v16_entity_resolutions (resolution_status);")
            
            # Cross-Session Syntheses
            cur.execute("""
                CREATE TABLE IF NOT EXISTS v16_cross_session_syntheses (
                    synthesis_id VARCHAR(64) PRIMARY KEY,
                    owner_id VARCHAR(64) NOT NULL,
                    scope VARCHAR(32) NOT NULL DEFAULT 'DAILY',
                    window_start DOUBLE PRECISION NOT NULL,
                    window_end DOUBLE PRECISION NOT NULL,
                    source_session_ids JSONB NOT NULL DEFAULT '[]',
                    source_memory_ids JSONB NOT NULL DEFAULT '[]',
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    summary TEXT,
                    key_insights JSONB NOT NULL DEFAULT '[]',
                    action_items JSONB NOT NULL DEFAULT '[]',
                    decisions JSONB NOT NULL DEFAULT '[]',
                    open_questions JSONB NOT NULL DEFAULT '[]',
                    patterns_detected JSONB NOT NULL DEFAULT '[]',
                    confidence DOUBLE PRECISION NOT NULL DEFAULT 0.5,
                    evidence TEXT,
                    facts JSONB NOT NULL DEFAULT '[]',
                    inferences JSONB NOT NULL DEFAULT '[]',
                    recommendations JSONB NOT NULL DEFAULT '[]',
                    tags JSONB NOT NULL DEFAULT '[]',
                    metadata JSONB NOT NULL DEFAULT '{}',
                    created_at DOUBLE PRECISION NOT NULL,
                    created_by VARCHAR(64) NOT NULL DEFAULT 'SYNTHESIS_ENGINE',
                    UNIQUE (owner_id, scope, window_start)
                );
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_cs_owner ON v16_cross_session_syntheses (owner_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_cs_window ON v16_cross_session_syntheses (owner_id, window_start DESC);")
            
            # Lessons Learned
            cur.execute("""
                CREATE TABLE IF NOT EXISTS v16_lessons_learned (
                    memory_id VARCHAR(64) PRIMARY KEY,
                    owner_id VARCHAR(64) NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    summary TEXT,
                    source VARCHAR(64) NOT NULL DEFAULT 'LESSON_LEARNED',
                    confidence DOUBLE PRECISION NOT NULL DEFAULT 0.5,
                    evidence TEXT,
                    facts JSONB NOT NULL DEFAULT '[]',
                    inferences JSONB NOT NULL DEFAULT '[]',
                    recommendations JSONB NOT NULL DEFAULT '[]',
                    tags JSONB NOT NULL DEFAULT '[]',
                    metadata JSONB NOT NULL DEFAULT '{}',
                    created_at DOUBLE PRECISION NOT NULL,
                    updated_at DOUBLE PRECISION NOT NULL,
                    expires_at DOUBLE PRECISION
                );
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_ll_owner ON v16_lessons_learned (owner_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_ll_created ON v16_lessons_learned (created_at DESC);")
            
            # Technical Knowledge
            cur.execute("""
                CREATE TABLE IF NOT EXISTS v16_technical_knowledge (
                    memory_id VARCHAR(64) PRIMARY KEY,
                    owner_id VARCHAR(64) NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    summary TEXT,
                    domain VARCHAR(64) NOT NULL DEFAULT 'general',
                    difficulty VARCHAR(16) NOT NULL DEFAULT 'intermediate',
                    prerequisites JSONB NOT NULL DEFAULT '[]',
                    references JSONB NOT NULL DEFAULT '[]',
                    confidence DOUBLE PRECISION NOT NULL DEFAULT 0.5,
                    verified BOOLEAN NOT NULL DEFAULT FALSE,
                    tags JSONB NOT NULL DEFAULT '[]',
                    metadata JSONB NOT NULL DEFAULT '{}',
                    created_at DOUBLE PRECISION NOT NULL,
                    updated_at DOUBLE PRECISION NOT NULL
                );
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_tk_owner ON v16_technical_knowledge (owner_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_tk_domain ON v16_technical_knowledge (domain);")
            
            # Skills
            cur.execute("""
                CREATE TABLE IF NOT EXISTS v16_skills (
                    memory_id VARCHAR(64) PRIMARY KEY,
                    owner_id VARCHAR(64) NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    summary TEXT,
                    category VARCHAR(64) NOT NULL DEFAULT 'general',
                    proficiency VARCHAR(16) NOT NULL DEFAULT 'beginner',
                    evidence TEXT,
                    confidence DOUBLE PRECISION NOT NULL DEFAULT 0.5,
                    verified BOOLEAN NOT NULL DEFAULT FALSE,
                    tags JSONB NOT NULL DEFAULT '[]',
                    metadata JSONB NOT NULL DEFAULT '{}',
                    created_at DOUBLE PRECISION NOT NULL,
                    updated_at DOUBLE PRECISION NOT NULL
                );
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_sk_owner ON v16_skills (owner_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_sk_category ON v16_skills (category);")
            
            # Preferences
            cur.execute("""
                CREATE TABLE IF NOT EXISTS v16_preferences (
                    memory_id VARCHAR(64) PRIMARY KEY,
                    owner_id VARCHAR(64) NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    summary TEXT,
                    category VARCHAR(64) NOT NULL DEFAULT 'general',
                    strength DOUBLE PRECISION NOT NULL DEFAULT 0.5,
                    explicit BOOLEAN NOT NULL DEFAULT FALSE,
                    confidence DOUBLE PRECISION NOT NULL DEFAULT 0.5,
                    tags JSONB NOT NULL DEFAULT '[]',
                    metadata JSONB NOT NULL DEFAULT '{}',
                    created_at DOUBLE PRECISION NOT NULL,
                    updated_at DOUBLE PRECISION NOT NULL
                );
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_pr_owner ON v16_preferences (owner_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_pr_category ON v16_preferences (category);")
            
            # Memory Embeddings (pgvector)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS v16_memory_embeddings (
                    memory_id VARCHAR(64) PRIMARY KEY,
                    owner_id VARCHAR(64) NOT NULL,
                    vector VECTOR(384) NOT NULL,
                    model VARCHAR(128) NOT NULL DEFAULT 'all-MiniLM-L6-v2',
                    model_version VARCHAR(32) NOT NULL DEFAULT '1.0',
                    content_hash VARCHAR(64) NOT NULL,
                    created_at DOUBLE PRECISION NOT NULL,
                    updated_at DOUBLE PRECISION NOT NULL
                );
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_me_owner ON v16_memory_embeddings (owner_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_me_vector ON v16_memory_embeddings USING ivfflat (vector vector_cosine_ops) WITH (lists = 100);")
            
            # Entity Relationships
            cur.execute("""
                CREATE TABLE IF NOT EXISTS v16_entity_relationships (
                    relationship_id VARCHAR(64) PRIMARY KEY,
                    owner_id VARCHAR(64) NOT NULL,
                    source_entity_id VARCHAR(64) NOT NULL,
                    target_entity_id VARCHAR(64) NOT NULL,
                    relationship_type VARCHAR(32) NOT NULL,
                    confidence DOUBLE PRECISION NOT NULL DEFAULT 0.5,
                    evidence TEXT,
                    created_at DOUBLE PRECISION NOT NULL,
                    created_by VARCHAR(64) NOT NULL DEFAULT 'ENTITY_RESOLUTION_ENGINE'
                );
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_er_owner ON v16_entity_relationships (owner_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_er_source ON v16_entity_relationships (source_entity_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_er_target ON v16_entity_relationships (target_entity_id);")
            
            # Memory Access Log
            cur.execute("""
                CREATE TABLE IF NOT EXISTS v16_memory_access_log (
                    log_id VARCHAR(64) PRIMARY KEY,
                    memory_id VARCHAR(64) NOT NULL,
                    owner_id VARCHAR(64) NOT NULL,
                    timestamp DOUBLE PRECISION NOT NULL,
                    access_type VARCHAR(16) NOT NULL DEFAULT 'READ',
                    query TEXT,
                    search_rank INTEGER,
                    relevance_score DOUBLE PRECISION,
                    session_id VARCHAR(64),
                    metadata JSONB NOT NULL DEFAULT '{}'
                );
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_log_owner_time ON v16_memory_access_log (owner_id, timestamp DESC);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_log_memory ON v16_memory_access_log (memory_id);")
            
            # Memory Lifecycle Events
            cur.execute("""
                CREATE TABLE IF NOT EXISTS v16_memory_lifecycle_events (
                    event_id VARCHAR(64) PRIMARY KEY,
                    memory_id VARCHAR(64) NOT NULL,
                    owner_id VARCHAR(64) NOT NULL,
                    event_type VARCHAR(32) NOT NULL,
                    timestamp DOUBLE PRECISION NOT NULL,
                    actor VARCHAR(32) NOT NULL DEFAULT 'SYSTEM',
                    previous_state VARCHAR(32),
                    new_state VARCHAR(32),
                    details JSONB NOT NULL DEFAULT '{}',
                    metadata JSONB NOT NULL DEFAULT '{}'
                );
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_le_owner_time ON v16_memory_lifecycle_events (owner_id, timestamp DESC);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_v16_le_memory ON v16_memory_lifecycle_events (memory_id);")
            
            conn.commit()
            cur.close()
        except Exception as e:
            conn.rollback()
            print(f"[V16 Postgres] Table creation error: {e}")
        finally:
            self._put_conn(conn)
    
    def is_enabled(self) -> bool:
        return self._enabled
    
    def config_error(self) -> str:
        return self._config_error
    
    def _get_conn(self):
        if not self._enabled or not self._pool:
            return None
        try:
            return self._pool.getconn()
        except Exception:
            return None
    
    def _put_conn(self, conn) -> None:
        if self._pool and conn:
            try:
                self._pool.putconn(conn)
            except Exception:
                pass


# Global V16 PostgreSQL backend instance
_v16_postgres_backend: Optional[V16PostgresBackend] = None
_v16_postgres_lock = threading.Lock()


def get_v16_postgres_backend() -> V16PostgresBackend:
    global _v16_postgres_backend
    with _v16_postgres_lock:
        if _v16_postgres_backend is None:
            _v16_postgres_backend = V16PostgresBackend()
        return _v16_postgres_backend


def v16_postgres_available() -> bool:
    backend = get_v16_postgres_backend()
    return backend.is_enabled()


# ---------------------------------------------------------------------------
# V16 PersonalStore Extension
# ---------------------------------------------------------------------------

class V16PersonalStore:
    """V16 Extended Personal Store with advanced memory intelligence."""
    
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._cache: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self._loaded: set = set()
        self._pg = get_v16_postgres_backend()
        self._embedding_cache = get_embedding_cache()
    
    def _ensure_loaded(self, kind: str) -> None:
        with self._lock:
            if kind in self._loaded:
                return
        path = _v16_path_for(kind)
        raw = _read_json(path)
        with self._lock:
            self._cache[kind] = {}
            if isinstance(raw, dict):
                if kind == "profile":
                    for owner_id, data in raw.items():
                        if isinstance(data, dict) and _validate_entity(kind, data):
                            self._cache[kind][owner_id] = data
                else:
                    id_field = _ID_FIELD.get(kind, "id")
                    for owner_id, entities in raw.items():
                        if isinstance(entities, list):
                            valid = {}
                            for e in entities:
                                if isinstance(e, dict) and _validate_entity(kind, e):
                                    eid = e.get(id_field, e.get("id", ""))
                                    valid[eid] = e
                            self._cache[kind][owner_id] = valid
            self._loaded.add(kind)
    
    def _persist_kind(self, kind: str) -> None:
        path = _v16_path_for(kind)
        with self._lock:
            if kind == "profile":
                data: Dict[str, Dict[str, Any]] = {}
                for owner_id, data_dict in self._cache.get(kind, {}).items():
                    if isinstance(data_dict, dict):
                        data[owner_id] = data_dict
            else:
                data: Dict[str, List[Dict[str, Any]]] = {}
                for owner_id, bucket in self._cache.get(kind, {}).items():
                    data[owner_id] = list(bucket.values())
            _atomic_write_json(path, data)
        
        # Also persist to PostgreSQL if available (for V16 entity types)
        if self._pg.is_enabled() and kind in ("consolidated_memories", "entity_resolutions", "cross_session_syntheses",
                                                "lessons_learned", "technical_knowledge", "skills", "preferences"):
            self._persist_to_postgres(kind)
        
        # Mark as loaded so _ensure_loaded_v16 doesn't clear the cache next time
        self._loaded.add(kind)
    
    def _persist_to_postgres(self, kind: str) -> None:
        if not self._pg.is_enabled():
            return
        pg = get_v16_postgres_backend()
        if not pg.is_enabled():
            return
        with self._lock:
            for owner_id, bucket in self._cache.get(kind, {}).items():
                for entity_id, entity_data in bucket.items():
                    if kind == "consolidated_memories":
                        self._pg_save_consolidated(owner_id, entity_data)
                    elif kind == "entity_resolutions":
                        self._pg_save_resolution(owner_id, entity_data)
                    elif kind == "cross_session_syntheses":
                        self._pg_save_synthesis(owner_id, entity_data)
                    elif kind == "lessons_learned":
                        self._pg_save_lesson(owner_id, entity_data)
                    elif kind == "technical_knowledge":
                        self._pg_save_technical(owner_id, entity_data)
                    elif kind == "skills":
                        self._pg_save_skill(owner_id, entity_data)
                    elif kind == "preferences":
                        self._pg_save_preference(owner_id, entity_data)
    
    def _pg_save_consolidated(self, owner_id: str, data: Dict[str, Any]) -> None:
        pg = get_v16_postgres_backend()
        if not pg.is_enabled():
            return
        conn = pg._get_conn()
        if not conn:
            return
        try:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO v16_consolidated_memories (
                    memory_id, owner_id, title, content, summary,
                    source_memory_ids, consolidation_source, consolidation_confidence,
                    consolidation_evidence, consolidation_parent_ids,
                    confidence, evidence, facts, inferences, recommendations,
                    status, superseded_by, supersedes, tags, metadata,
                    created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (memory_id) DO UPDATE SET
                    owner_id = EXCLUDED.owner_id,
                    title = EXCLUDED.title,
                    content = EXCLUDED.content,
                    summary = EXCLUDED.summary,
                    source_memory_ids = EXCLUDED.source_memory_ids,
                    consolidation_source = EXCLUDED.consolidation_source,
                    consolidation_confidence = EXCLUDED.consolidation_confidence,
                    consolidation_evidence = EXCLUDED.consolidation_evidence,
                    consolidation_parent_ids = EXCLUDED.consolidation_parent_ids,
                    confidence = EXCLUDED.confidence,
                    evidence = EXCLUDED.evidence,
                    facts = EXCLUDED.facts,
                    inferences = EXCLUDED.inferences,
                    recommendations = EXCLUDED.recommendations,
                    status = EXCLUDED.status,
                    superseded_by = EXCLUDED.superseded_by,
                    supersedes = EXCLUDED.supersedes,
                    tags = EXCLUDED.tags,
                    metadata = EXCLUDED.metadata,
                    updated_at = EXCLUDED.updated_at
            """, (
                data.get("memory_id", ""), owner_id, data.get("title", ""), data.get("content", ""), data.get("summary", ""),
                json.dumps(data.get("consolidation_parent_ids", [])), data.get("consolidation_source", "CROSS_SESSION"),
                data.get("consolidation_confidence", 0.5), data.get("consolidation_evidence", ""),
                json.dumps(data.get("consolidation_parent_ids", [])), data.get("confidence", 0.5),
                data.get("evidence", ""), json.dumps(data.get("facts", [])), json.dumps(data.get("inferences", [])),
                json.dumps(data.get("recommendations", [])), data.get("status", "PENDING"),
                data.get("superseded_by"), json.dumps(data.get("supersedes", [])), json.dumps(data.get("tags", [])),
                json.dumps(data.get("metadata", {})), data.get("created_at", time.time()), data.get("updated_at", time.time())
            ))
            conn.commit()
            cur.close()
        except Exception as e:
            conn.rollback()
            print(f"[V16 Postgres] Save consolidated memory error: {e}")
        finally:
            self._put_conn(conn)
    
    def _pg_save_resolution(self, owner_id: str, data: Dict[str, Any]) -> None:
        pg = get_v16_postgres_backend()
        if not pg.is_enabled():
            return
        conn = pg._get_conn()
        if not conn:
            return
        try:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO v16_entity_resolutions (
                    resolution_id, owner_id, canonical_entity_id, entity_type,
                    canonical_title, canonical_content, alias_ids, alias_titles,
                    relationships, resolution_status, resolution_confidence,
                    resolution_evidence, resolved_at, resolved_by, source_memory_ids,
                    created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (resolution_id) DO UPDATE SET
                    owner_id = EXCLUDED.owner_id,
                    canonical_entity_id = EXCLUDED.canonical_entity_id,
                    entity_type = EXCLUDED.entity_type,
                    canonical_title = EXCLUDED.canonical_title,
                    canonical_content = EXCLUDED.canonical_content,
                    alias_ids = EXCLUDED.alias_ids,
                    alias_titles = EXCLUDED.alias_titles,
                    relationships = EXCLUDED.relationships,
                    resolution_status = EXCLUDED.resolution_status,
                    resolution_confidence = EXCLUDED.resolution_confidence,
                    resolution_evidence = EXCLUDED.resolution_evidence,
                    resolved_at = EXCLUDED.resolved_at,
                    resolved_by = EXCLUDED.resolved_by,
                    source_memory_ids = EXCLUDED.source_memory_ids,
                    updated_at = EXCLUDED.updated_at
            """, (
                data.get("resolution_id", ""), owner_id, data.get("canonical_entity_id", ""), data.get("entity_type", ""),
                data.get("canonical_title", ""), data.get("canonical_content", ""),
                json.dumps(data.get("alias_ids", [])), json.dumps(data.get("alias_titles", [])),
                json.dumps(data.get("relationships", [])), data.get("resolution_status", "CANDIDATE"),
                data.get("resolution_confidence", 0.5), data.get("resolution_evidence", ""),
                data.get("resolved_at", time.time()), data.get("resolved_by", "ENTITY_RESOLUTION_ENGINE"),
                json.dumps(data.get("source_memory_ids", [])), data.get("created_at", time.time()), time.time()
            ))
            conn.commit()
            cur.close()
        except Exception as e:
            conn.rollback()
            print(f"[V16 Postgres] Save entity resolution error: {e}")
        finally:
            self._put_conn(conn)
    
    def _pg_save_synthesis(self, owner_id: str, data: Dict[str, Any]) -> None:
        pg = get_v16_postgres_backend()
        if not pg.is_enabled():
            return
        conn = pg._get_conn()
        if not conn:
            return
        try:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO v16_cross_session_syntheses (
                    synthesis_id, owner_id, scope, window_start, window_end,
                    source_session_ids, source_memory_ids, title, content, summary,
                    key_insights, action_items, decisions, open_questions, patterns_detected,
                    confidence, evidence, facts, inferences, recommendations,
                    tags, metadata, created_at, created_by
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (owner_id, scope, window_start) DO UPDATE SET
                    source_session_ids = EXCLUDED.source_session_ids,
                    source_memory_ids = EXCLUDED.source_memory_ids,
                    title = EXCLUDED.title,
                    content = EXCLUDED.content,
                    summary = EXCLUDED.summary,
                    key_insights = EXCLUDED.key_insights,
                    action_items = EXCLUDED.action_items,
                    decisions = EXCLUDED.decisions,
                    open_questions = EXCLUDED.open_questions,
                    patterns_detected = EXCLUDED.patterns_detected,
                    confidence = EXCLUDED.confidence,
                    evidence = EXCLUDED.evidence,
                    facts = EXCLUDED.facts,
                    inferences = EXCLUDED.inferences,
                    recommendations = EXCLUDED.recommendations,
                    tags = EXCLUDED.tags,
                    metadata = EXCLUDED.metadata,
                    created_at = EXCLUDED.created_at,
                    created_by = EXCLUDED.created_by
            """, (
                data.get("synthesis_id", ""), owner_id, data.get("scope", "DAILY"),
                data.get("window_start", 0), data.get("window_end", 0),
                json.dumps(data.get("source_session_ids", [])), json.dumps(data.get("source_memory_ids", [])),
                data.get("title", ""), data.get("content", ""), data.get("summary", ""),
                json.dumps(data.get("key_insights", [])), json.dumps(data.get("action_items", [])),
                json.dumps(data.get("decisions", [])), json.dumps(data.get("open_questions", [])),
                json.dumps(data.get("patterns_detected", [])), data.get("confidence", 0.5),
                data.get("evidence", ""), json.dumps(data.get("facts", [])), json.dumps(data.get("inferences", [])),
                json.dumps(data.get("recommendations", [])), json.dumps(data.get("tags", [])),
                json.dumps(data.get("metadata", {})), data.get("created_at", time.time()), data.get("created_by", "SYNTHESIS_ENGINE")
            ))
            conn.commit()
            cur.close()
        except Exception as e:
            conn.rollback()
            print(f"[V16 Postgres] Save synthesis error: {e}")
        finally:
            self._put_conn(conn)
    
    def _pg_save_lesson(self, owner_id: str, data: Dict[str, Any]) -> None:
        pg = get_v16_postgres_backend()
        if not pg.is_enabled():
            return
        conn = pg._get_conn()
        if not conn:
            return
        try:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO v16_lessons_learned (
                    memory_id, owner_id, title, content, summary,
                    source, confidence, evidence, facts, inferences,
                    recommendations, tags, metadata, created_at, updated_at, expires_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (memory_id) DO UPDATE SET
                    owner_id = EXCLUDED.owner_id,
                    title = EXCLUDED.title,
                    content = EXCLUDED.content,
                    summary = EXCLUDED.summary,
                    source = EXCLUDED.source,
                    confidence = EXCLUDED.confidence,
                    evidence = EXCLUDED.evidence,
                    facts = EXCLUDED.facts,
                    inferences = EXCLUDED.inferences,
                    recommendations = EXCLUDED.recommendations,
                    tags = EXCLUDED.tags,
                    metadata = EXCLUDED.metadata,
                    updated_at = EXCLUDED.updated_at,
                    expires_at = EXCLUDED.expires_at
            """, (
                data.get("memory_id", ""), owner_id, data.get("title", ""), data.get("content", ""), data.get("summary", ""),
                data.get("source", "LESSON_LEARNED"), data.get("confidence", 0.5),
                data.get("evidence", ""), json.dumps(data.get("facts", [])), json.dumps(data.get("inferences", [])),
                json.dumps(data.get("recommendations", [])), json.dumps(data.get("tags", [])),
                json.dumps(data.get("metadata", {})), data.get("created_at", time.time()), time.time(), data.get("expires_at")
            ))
            conn.commit()
            cur.close()
        except Exception as e:
            conn.rollback()
            print(f"[V16 Postgres] Save lesson error: {e}")
        finally:
            self._put_conn(conn)
    
    def _pg_save_technical(self, owner_id: str, data: Dict[str, Any]) -> None:
        pg = get_v16_postgres_backend()
        if not pg.is_enabled():
            return
        conn = pg._get_conn()
        if not conn:
            return
        try:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO v16_technical_knowledge (
                    memory_id, owner_id, title, content, summary,
                    domain, difficulty, prerequisites, references,
                    confidence, verified, tags, metadata,
                    created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (memory_id) DO UPDATE SET
                    owner_id = EXCLUDED.owner_id,
                    title = EXCLUDED.title,
                    content = EXCLUDED.content,
                    summary = EXCLUDED.summary,
                    domain = EXCLUDED.domain,
                    difficulty = EXCLUDED.difficulty,
                    prerequisites = EXCLUDED.prerequisites,
                    references = EXCLUDED.references,
                    confidence = EXCLUDED.confidence,
                    verified = EXCLUDED.verified,
                    tags = EXCLUDED.tags,
                    metadata = EXCLUDED.metadata,
                    updated_at = EXCLUDED.updated_at
            """, (
                data.get("memory_id", ""), owner_id, data.get("title", ""), data.get("content", ""), data.get("summary", ""),
                data.get("domain", "general"), data.get("difficulty", "intermediate"),
                json.dumps(data.get("prerequisites", [])), json.dumps(data.get("references", [])),
                data.get("confidence", 0.5), data.get("verified", False),
                json.dumps(data.get("tags", [])), json.dumps(data.get("metadata", {})),
                data.get("created_at", time.time()), time.time()
            ))
            conn.commit()
            cur.close()
        except Exception as e:
            conn.rollback()
            print(f"[V16 Postgres] Save technical knowledge error: {e}")
        finally:
            self._put_conn(conn)
    
    def _pg_save_skill(self, owner_id: str, data: Dict[str, Any]) -> None:
        pg = get_v16_postgres_backend()
        if not pg.is_enabled():
            return
        conn = pg._get_conn()
        if not conn:
            return
        try:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO v16_skills (
                    memory_id, owner_id, title, content, summary,
                    category, proficiency, evidence, confidence,
                    verified, tags, metadata, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (memory_id) DO UPDATE SET
                    owner_id = EXCLUDED.owner_id,
                    title = EXCLUDED.title,
                    content = EXCLUDED.content,
                    summary = EXCLUDED.summary,
                    category = EXCLUDED.category,
                    proficiency = EXCLUDED.proficiency,
                    evidence = EXCLUDED.evidence,
                    confidence = EXCLUDED.confidence,
                    verified = EXCLUDED.verified,
                    tags = EXCLUDED.tags,
                    metadata = EXCLUDED.metadata,
                    updated_at = EXCLUDED.updated_at
            """, (
                data.get("memory_id", ""), owner_id, data.get("title", ""), data.get("content", ""), data.get("summary", ""),
                data.get("category", "general"), data.get("proficiency", "beginner"),
                data.get("evidence", ""), data.get("confidence", 0.5),
                data.get("verified", False), json.dumps(data.get("tags", [])),
                json.dumps(data.get("metadata", {})), data.get("created_at", time.time()), time.time()
            ))
            conn.commit()
            cur.close()
        except Exception as e:
            conn.rollback()
            print(f"[V16 Postgres] Save skill error: {e}")
        finally:
            self._put_conn(conn)
    
    def _pg_save_preference(self, owner_id: str, data: Dict[str, Any]) -> None:
        pg = get_v16_postgres_backend()
        if not pg.is_enabled():
            return
        conn = pg._get_conn()
        if not conn:
            return
        try:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO v16_preferences (
                    memory_id, owner_id, title, content, summary,
                    category, strength, explicit, confidence,
                    tags, metadata, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (memory_id) DO UPDATE SET
                    owner_id = EXCLUDED.owner_id,
                    title = EXCLUDED.title,
                    content = EXCLUDED.content,
                    summary = EXCLUDED.summary,
                    category = EXCLUDED.category,
                    strength = EXCLUDED.strength,
                    explicit = EXCLUDED.explicit,
                    confidence = EXCLUDED.confidence,
                    tags = EXCLUDED.tags,
                    metadata = EXCLUDED.metadata,
                    updated_at = EXCLUDED.updated_at
            """, (
                data.get("memory_id", ""), owner_id, data.get("title", ""), data.get("content", ""), data.get("summary", ""),
                data.get("category", "general"), data.get("strength", 0.5), data.get("explicit", False),
                data.get("confidence", 0.5), json.dumps(data.get("tags", [])), json.dumps(data.get("metadata", {})),
                data.get("created_at", time.time()), time.time()
            ))
            conn.commit()
            cur.close()
        except Exception as e:
            conn.rollback()
            print(f"[V16 Postgres] Save preference error: {e}")
        finally:
            self._put_conn(conn)
    
    def _put_conn(self, conn) -> None:
        pg = get_v16_postgres_backend()
        if pg and pg._pool and conn:
            try:
                pg._pool.putconn(conn)
            except Exception:
                pass
    
    # -- V16 Entity Methods --
    
    def _merge_entities(self, pg_entities: List[Dict[str, Any]], json_entities: List[Dict[str, Any]], id_field: str) -> List[Dict[str, Any]]:
        """
        Merge PostgreSQL and JSON entities with timestamp-based conflict resolution.
        
        Policy: 
        - Newer timestamp wins (updated_at for plans/records/events, created_at for briefings)
        - If timestamps equal or missing, JSON wins (offline-first principle)
        - Missing timestamp treated as older than any present timestamp
        - Owner isolation preserved by caller
        """
        merged = {}
        
        # Add PostgreSQL entities first
        for entity in pg_entities:
            eid = entity.get(id_field)
            if eid:
                merged[eid] = entity
        
        # Add JSON entities, resolving conflicts by timestamp
        for entity in json_entities:
            eid = entity.get(id_field)
            if not eid:
                continue
            
            if eid in merged:
                # Conflict - resolve by timestamp
                pg_entity = merged[eid]
                pg_ts = pg_entity.get("updated_at") or pg_entity.get("created_at") or 0
                json_ts = entity.get("updated_at") or entity.get("created_at") or 0
                
                # If timestamps missing or equal, JSON wins (offline-first)
                if json_ts == 0 or pg_ts == 0 or json_ts >= pg_ts:
                    merged[eid] = entity
                # Else keep PostgreSQL version (newer)
            else:
                merged[eid] = entity
        
        return list(merged.values())

    def _ensure_loaded_v16(self, kind: str) -> None:
        with self._lock:
            if kind in self._loaded:
                return
        path = _v16_path_for(kind)
        raw = _read_json(path)
        with self._lock:
            # Only initialise cache if not already populated (preserve in-memory data)
            if kind not in self._cache or self._cache[kind] is None:
                self._cache[kind] = {}
            if isinstance(raw, dict):
                if kind == "profile":
                    for owner_id, data in raw.items():
                        if isinstance(data, dict) and _validate_entity(kind, data):
                            self._cache[kind].setdefault(owner_id, {})
                            # Only set from JSON if not already set in memory
                            if not self._cache[kind][owner_id]:
                                self._cache[kind][owner_id] = data
                else:
                    id_field = V16_ID_FIELD.get(kind, "id")
                    for owner_id, entities in raw.items():
                        if isinstance(entities, list):
                            valid = {}
                            for e in entities:
                                if isinstance(e, dict) and _validate_entity(kind, e):
                                    eid = e.get(id_field, e.get("id", ""))
                                    valid[eid] = e
                        # Merge with existing cache data (from recent writes),
                        # preserving in-memory changes and only filling missing entries from JSON.
                        # Newer data (by updated_at) wins; stale JSON does not overwrite newer in-memory records.
                        existing = self._cache[kind].get(owner_id, {})
                        for eid, e in valid.items():
                            if eid not in existing or existing[eid].get("updated_at", 0) < e.get("updated_at", 0):
                                existing[eid] = e
                        self._cache[kind][owner_id] = existing
            self._loaded.add(kind)
    
    # -- Consolidated Memories --
    
    def list_consolidated_memories(self, owner_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        self._ensure_loaded_v16("consolidated_memories")
        pg_memories = []
        if self._pg.is_enabled():
            pg = get_v16_postgres_backend()
            if pg.is_enabled():
                conn = pg._get_conn()
                if conn:
                    try:
                        cur = conn.cursor()
                        cur.execute("SELECT * FROM v16_consolidated_memories WHERE owner_id = %s ORDER BY created_at DESC LIMIT %s", (owner_id, limit))
                        rows = cur.fetchall()
                        cols = [desc[0] for desc in cur.description]
                        cur.close()
                        for row in rows:
                            pg_memories.append(dict(zip(cols, row)))
                    except Exception:
                        pass
                    finally:
                        self._put_conn(conn)
        with self._lock:
            json_memories = list(self._cache.get("consolidated_memories", {}).get(owner_id, {}).values())
        memories = self._merge_entities(pg_memories, json_memories, "memory_id")
        return memories[:limit]
    
    def get_consolidated_memory(self, owner_id: str, memory_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded_v16("consolidated_memories")
        pg_mem = None
        if self._pg.is_enabled():
            pg = get_v16_postgres_backend()
            if pg.is_enabled():
                conn = pg._get_conn()
                if conn:
                    try:
                        cur = conn.cursor()
                        cur.execute("SELECT * FROM v16_consolidated_memories WHERE owner_id = %s AND memory_id = %s", (owner_id, memory_id))
                        row = cur.fetchone()
                        cur.close()
                        if row:
                            cols = [desc[0] for desc in cur.description]
                            pg_mem = dict(zip(cols, row))
                    except Exception:
                        pass
                    finally:
                        self._put_conn(conn)
        with self._lock:
            json_mem = self._cache.get("consolidated_memories", {}).get(owner_id, {}).get(memory_id)
        
        if pg_mem and json_mem:
            pg_ts = pg_mem.get("updated_at") or pg_mem.get("created_at") or 0
            json_ts = json_mem.get("updated_at") or json_mem.get("created_at") or 0
            if json_ts == 0 or pg_ts == 0 or json_ts >= pg_ts:
                return json_mem
            return pg_mem
        elif json_mem:
            return json_mem
        else:
            return pg_mem
    
    def set_consolidated_memory(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        data["updated_at"] = time.time()
        mid = data.get("memory_id") or data.get("id") or f"cm_{uuid.uuid4().hex[:12]}"
        data["memory_id"] = mid
        data.setdefault("created_at", time.time())
        with self._lock:
            self._cache.setdefault("consolidated_memories", {}).setdefault(owner_id, {})[mid] = data
        self._persist_kind("consolidated_memories")
        return mid
    
    def update_consolidated_memory(self, owner_id: str, memory_id: str, updates: Dict[str, Any]) -> bool:
        self._ensure_loaded_v16("consolidated_memories")
        with self._lock:
            owner_map = self._cache.get("consolidated_memories", {}).get(owner_id)
            if not owner_map or memory_id not in owner_map:
                return False
            entity = owner_map[memory_id]
            entity.update(updates)
            entity["updated_at"] = time.time()
        self._persist_kind("consolidated_memories")
        return True
    
    def delete_consolidated_memory(self, owner_id: str, memory_id: str) -> bool:
        self._ensure_loaded_v16("consolidated_memories")
        with self._lock:
            owner_map = self._cache.get("consolidated_memories", {}).get(owner_id)
            if not owner_map or memory_id not in owner_map:
                return False
            del owner_map[memory_id]
        self._persist_kind("consolidated_memories")
        if self._pg.is_enabled():
            pg = get_v16_postgres_backend()
            if pg.is_enabled():
                conn = pg._get_conn()
                if conn:
                    try:
                        cur = conn.cursor()
                        cur.execute("DELETE FROM v16_consolidated_memories WHERE owner_id = %s AND memory_id = %s", (owner_id, memory_id))
                        conn.commit()
                        cur.close()
                    except Exception:
                        conn.rollback()
                    finally:
                        self._put_conn(conn)
        return True
    
    # -- Entity Resolutions --
    
    def list_entity_resolutions(self, owner_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        self._ensure_loaded_v16("entity_resolutions")
        pg_resolutions = []
        if self._pg.is_enabled():
            pg = get_v16_postgres_backend()
            if pg.is_enabled():
                conn = pg._get_conn()
                if conn:
                    try:
                        cur = conn.cursor()
                        cur.execute("SELECT * FROM v16_entity_resolutions WHERE owner_id = %s ORDER BY resolved_at DESC LIMIT %s", (owner_id, limit))
                        rows = cur.fetchall()
                        cols = [desc[0] for desc in cur.description]
                        cur.close()
                        for row in rows:
                            pg_resolutions.append(dict(zip(cols, row)))
                    except Exception:
                        pass
                    finally:
                        self._put_conn(conn)
        with self._lock:
            json_resolutions = list(self._cache.get("entity_resolutions", {}).get(owner_id, {}).values())
        resolutions = self._merge_entities(pg_resolutions, json_resolutions, "resolution_id")
        return resolutions[:limit]
    
    def get_entity_resolution(self, owner_id: str, resolution_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded_v16("entity_resolutions")
        pg_res = None
        if self._pg.is_enabled():
            pg = get_v16_postgres_backend()
            if pg.is_enabled():
                conn = pg._get_conn()
                if conn:
                    try:
                        cur = conn.cursor()
                        cur.execute("SELECT * FROM v16_entity_resolutions WHERE owner_id = %s AND resolution_id = %s", (owner_id, resolution_id))
                        row = cur.fetchone()
                        cur.close()
                        if row:
                            cols = [desc[0] for desc in cur.description]
                            pg_res = dict(zip(cols, row))
                    except Exception:
                        pass
                    finally:
                        self._put_conn(conn)
        with self._lock:
            json_res = self._cache.get("entity_resolutions", {}).get(owner_id, {}).get(resolution_id)
        
        if pg_res and json_res:
            pg_ts = pg_res.get("updated_at") or pg_res.get("created_at") or 0
            json_ts = json_res.get("updated_at") or json_res.get("created_at") or 0
            if json_ts == 0 or pg_ts == 0 or json_ts >= pg_ts:
                return json_res
            return pg_res
        elif json_res:
            return json_res
        else:
            return pg_res
    
    def set_entity_resolution(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        data["updated_at"] = time.time()
        rid = data.get("resolution_id") or data.get("id") or f"er_{uuid.uuid4().hex[:12]}"
        data["resolution_id"] = rid
        data.setdefault("created_at", time.time())
        with self._lock:
            self._cache.setdefault("entity_resolutions", {}).setdefault(owner_id, {})[rid] = data
        self._persist_kind("entity_resolutions")
        return rid
    
    def update_entity_resolution(self, owner_id: str, resolution_id: str, updates: Dict[str, Any]) -> bool:
        self._ensure_loaded_v16("entity_resolutions")
        with self._lock:
            owner_map = self._cache.get("entity_resolutions", {}).get(owner_id)
            if not owner_map or resolution_id not in owner_map:
                return False
            entity = owner_map[resolution_id]
            entity.update(updates)
            entity["updated_at"] = time.time()
        self._persist_kind("entity_resolutions")
        return True
    
    def delete_entity_resolution(self, owner_id: str, resolution_id: str) -> bool:
        self._ensure_loaded_v16("entity_resolutions")
        with self._lock:
            owner_map = self._cache.get("entity_resolutions", {}).get(owner_id)
            if not owner_map or resolution_id not in owner_map:
                return False
            del owner_map[resolution_id]
        self._persist_kind("entity_resolutions")
        if self._pg.is_enabled():
            pg = get_v16_postgres_backend()
            if pg.is_enabled():
                conn = pg._get_conn()
                if conn:
                    try:
                        cur = conn.cursor()
                        cur.execute("DELETE FROM v16_entity_resolutions WHERE owner_id = %s AND resolution_id = %s", (owner_id, resolution_id))
                        conn.commit()
                        cur.close()
                    except Exception:
                        conn.rollback()
                    finally:
                        self._put_conn(conn)
        return True
    
    # -- Cross-Session Syntheses --
    
    def list_cross_session_syntheses(self, owner_id: str, limit: int = 30) -> List[Dict[str, Any]]:
        self._ensure_loaded_v16("cross_session_syntheses")
        pg_syntheses = []
        if self._pg.is_enabled():
            pg = get_v16_postgres_backend()
            if pg.is_enabled():
                conn = pg._get_conn()
                if conn:
                    try:
                        cur = conn.cursor()
                        cur.execute("SELECT * FROM v16_cross_session_syntheses WHERE owner_id = %s ORDER BY window_start DESC LIMIT %s", (owner_id, limit))
                        rows = cur.fetchall()
                        cols = [desc[0] for desc in cur.description]
                        cur.close()
                        for row in rows:
                            pg_syntheses.append(dict(zip(cols, row)))
                    except Exception:
                        pass
                    finally:
                        self._put_conn(conn)
        with self._lock:
            json_syntheses = list(self._cache.get("cross_session_syntheses", {}).get(owner_id, {}).values())
        syntheses = self._merge_entities(pg_syntheses, json_syntheses, "synthesis_id")
        return syntheses[:limit]
    
    def get_cross_session_synthesis(self, owner_id: str, synthesis_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded_v16("cross_session_syntheses")
        pg_syn = None
        if self._pg.is_enabled():
            pg = get_v16_postgres_backend()
            if pg.is_enabled():
                conn = pg._get_conn()
                if conn:
                    try:
                        cur = conn.cursor()
                        cur.execute("SELECT * FROM v16_cross_session_syntheses WHERE owner_id = %s AND synthesis_id = %s", (owner_id, synthesis_id))
                        row = cur.fetchone()
                        cur.close()
                        if row:
                            cols = [desc[0] for desc in cur.description]
                            pg_syn = dict(zip(cols, row))
                    except Exception:
                        pass
                    finally:
                        self._put_conn(conn)
        with self._lock:
            json_syn = self._cache.get("cross_session_syntheses", {}).get(owner_id, {}).get(synthesis_id)
        
        result = None
        if pg_syn and json_syn:
            pg_ts = pg_syn.get("updated_at") or pg_syn.get("created_at") or 0
            json_ts = json_syn.get("updated_at") or json_syn.get("created_at") or 0
            if json_ts == 0 or pg_ts == 0 or json_ts >= pg_ts:
                result = json_syn
            else:
                result = pg_syn
        elif json_syn:
            result = json_syn
        else:
            result = pg_syn
        
        # Map synthesis_scope to scope for compatibility
        if result and "synthesis_scope" in result and "scope" not in result:
            result["scope"] = result["synthesis_scope"]
        
        return result
    
    def set_cross_session_synthesis(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        data["updated_at"] = time.time()
        sid = data.get("synthesis_id") or data.get("id") or f"syn_{uuid.uuid4().hex[:12]}"
        data["synthesis_id"] = sid
        data.setdefault("created_at", time.time())
        with self._lock:
            self._cache.setdefault("cross_session_syntheses", {}).setdefault(owner_id, {})[sid] = data
        self._persist_kind("cross_session_syntheses")
        return sid
    
    # -- Lessons Learned --
    
    def list_lessons_learned(self, owner_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        self._ensure_loaded_v16("lessons_learned")
        pg_lessons = []
        if self._pg.is_enabled():
            pg = get_v16_postgres_backend()
            if pg.is_enabled():
                conn = pg._get_conn()
                if conn:
                    try:
                        cur = conn.cursor()
                        cur.execute("SELECT * FROM v16_lessons_learned WHERE owner_id = %s ORDER BY created_at DESC LIMIT %s", (owner_id, limit))
                        rows = cur.fetchall()
                        cols = [desc[0] for desc in cur.description]
                        cur.close()
                        for row in rows:
                            pg_lessons.append(dict(zip(cols, row)))
                    except Exception:
                        pass
                    finally:
                        self._put_conn(conn)
        with self._lock:
            json_lessons = list(self._cache.get("lessons_learned", {}).get(owner_id, {}).values())
        lessons = self._merge_entities(pg_lessons, json_lessons, "memory_id")
        return lessons[:limit]
    
    def set_lesson_learned(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        data["updated_at"] = time.time()
        mid = data.get("memory_id") or data.get("id") or f"ll_{uuid.uuid4().hex[:12]}"
        data["memory_id"] = mid
        data.setdefault("created_at", time.time())
        with self._lock:
            self._cache.setdefault("lessons_learned", {}).setdefault(owner_id, {})[mid] = data
        self._persist_kind("lessons_learned")
        return mid
    
    # -- Technical Knowledge --
    
    def list_technical_knowledge(self, owner_id: str, domain: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        self._ensure_loaded_v16("technical_knowledge")
        pg_knowledge = []
        if self._pg.is_enabled():
            pg = get_v16_postgres_backend()
            if pg.is_enabled():
                conn = pg._get_conn()
                if conn:
                    try:
                        cur = conn.cursor()
                        if domain:
                            cur.execute("SELECT * FROM v16_technical_knowledge WHERE owner_id = %s AND domain = %s ORDER BY created_at DESC LIMIT %s", (owner_id, domain, limit))
                        else:
                            cur.execute("SELECT * FROM v16_technical_knowledge WHERE owner_id = %s ORDER BY created_at DESC LIMIT %s", (owner_id, limit))
                        rows = cur.fetchall()
                        cols = [desc[0] for desc in cur.description]
                        cur.close()
                        for row in rows:
                            pg_knowledge.append(dict(zip(cols, row)))
                    except Exception:
                        pass
                    finally:
                        self._put_conn(conn)
        with self._lock:
            json_knowledge = list(self._cache.get("technical_knowledge", {}).get(owner_id, {}).values())
        knowledge = self._merge_entities(pg_knowledge, json_knowledge, "memory_id")
        return knowledge[:limit]
    
    def set_technical_knowledge(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        data["updated_at"] = time.time()
        mid = data.get("memory_id") or data.get("id") or f"tk_{uuid.uuid4().hex[:12]}"
        data["memory_id"] = mid
        data.setdefault("created_at", time.time())
        with self._lock:
            self._cache.setdefault("technical_knowledge", {}).setdefault(owner_id, {})[mid] = data
        self._persist_kind("technical_knowledge")
        return mid
    
    # -- Skills --
    
    def list_skills(self, owner_id: str, category: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        self._ensure_loaded_v16("skills")
        pg_skills = []
        if self._pg.is_enabled():
            pg = get_v16_postgres_backend()
            if pg.is_enabled():
                conn = pg._get_conn()
                if conn:
                    try:
                        cur = conn.cursor()
                        if category:
                            cur.execute("SELECT * FROM v16_skills WHERE owner_id = %s AND category = %s ORDER BY created_at DESC LIMIT %s", (owner_id, category, limit))
                        else:
                            cur.execute("SELECT * FROM v16_skills WHERE owner_id = %s ORDER BY created_at DESC LIMIT %s", (owner_id, limit))
                        rows = cur.fetchall()
                        cols = [desc[0] for desc in cur.description]
                        cur.close()
                        for row in rows:
                            pg_skills.append(dict(zip(cols, row)))
                    except Exception:
                        pass
                    finally:
                        self._put_conn(conn)
        with self._lock:
            json_skills = list(self._cache.get("skills", {}).get(owner_id, {}).values())
        skills = self._merge_entities(pg_skills, json_skills, "memory_id")
        return skills[:limit]
    
    def set_skill(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        data["updated_at"] = time.time()
        mid = data.get("memory_id") or data.get("id") or f"sk_{uuid.uuid4().hex[:12]}"
        data["memory_id"] = mid
        data.setdefault("created_at", time.time())
        with self._lock:
            self._cache.setdefault("skills", {}).setdefault(owner_id, {})[mid] = data
        self._persist_kind("skills")
        return mid
    
    # -- Preferences --
    
    def list_preferences(self, owner_id: str, category: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        self._ensure_loaded_v16("preferences")
        pg_prefs = []
        if self._pg.is_enabled():
            pg = get_v16_postgres_backend()
            if pg.is_enabled():
                conn = pg._get_conn()
                if conn:
                    try:
                        cur = conn.cursor()
                        if category:
                            cur.execute("SELECT * FROM v16_preferences WHERE owner_id = %s AND category = %s ORDER BY created_at DESC LIMIT %s", (owner_id, category, limit))
                        else:
                            cur.execute("SELECT * FROM v16_preferences WHERE owner_id = %s ORDER BY created_at DESC LIMIT %s", (owner_id, limit))
                        rows = cur.fetchall()
                        cols = [desc[0] for desc in cur.description]
                        cur.close()
                        for row in rows:
                            pg_prefs.append(dict(zip(cols, row)))
                    except Exception:
                        pass
                    finally:
                        self._put_conn(conn)
        with self._lock:
            json_prefs = list(self._cache.get("preferences", {}).get(owner_id, {}).values())
        prefs = self._merge_entities(pg_prefs, json_prefs, "memory_id")
        return prefs[:limit]
    
    def set_preference(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        data["updated_at"] = time.time()
        mid = data.get("memory_id") or data.get("id") or f"pr_{uuid.uuid4().hex[:12]}"
        data["memory_id"] = mid
        data.setdefault("created_at", time.time())
        with self._lock:
            self._cache.setdefault("preferences", {}).setdefault(owner_id, {})[mid] = data
        self._persist_kind("preferences")
        return mid
    
    # -- V16.1 Adaptive Learning CRUD --
    
    def set_learned_preference(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        data["updated_at"] = time.time()
        mid = data.get("learning_id") or data.get("id") or f"pref_{uuid.uuid4().hex[:12]}"
        data["learning_id"] = mid
        data.setdefault("created_at", time.time())
        data.setdefault("status", "OBSERVED")
        with self._lock:
            self._cache.setdefault("learned_preferences", {}).setdefault(owner_id, {})[mid] = data
            self._loaded.add("learned_preferences")
        self._persist_kind("learned_preferences")
        return mid
    
    def get_learned_preference(self, owner_id: str, learning_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded_v16("learned_preferences")
        with self._lock:
            return self._cache.get("learned_preferences", {}).get(owner_id, {}).get(learning_id)
    
    def list_learned_preferences(self, owner_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        self._ensure_loaded_v16("learned_preferences")
        pg_prefs = []
        if self._pg.is_enabled():
            pg = get_v16_postgres_backend()
            if pg.is_enabled():
                conn = pg._get_conn()
                if conn:
                    try:
                        cur = conn.cursor()
                        cur.execute("SELECT * FROM v16_learned_preferences WHERE owner_id = %s ORDER BY created_at DESC LIMIT %s", (owner_id, limit))
                        rows = cur.fetchall()
                        cols = [desc[0] for desc in cur.description]
                        cur.close()
                        for row in rows:
                            pg_prefs.append(dict(zip(cols, row)))
                    except Exception:
                        pass
                    finally:
                        self._put_conn(conn)
        with self._lock:
            json_prefs = list(self._cache.get("learned_preferences", {}).get(owner_id, {}).values())
        prefs = self._merge_entities(pg_prefs, json_prefs, "learning_id")
        return prefs[:limit]
    
    def update_learned_preference(self, owner_id: str, learning_id: str, updates: Dict[str, Any]) -> bool:
        self._ensure_loaded_v16("learned_preferences")
        with self._lock:
            owner_map = self._cache.get("learned_preferences", {}).get(owner_id)
            if not owner_map or learning_id not in owner_map:
                return False
            entity = owner_map[learning_id]
            entity.update(updates)
            entity["updated_at"] = time.time()
        self._persist_kind("learned_preferences")
        return True
    
    def set_behavioral_pattern(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        data["updated_at"] = time.time()
        mid = data.get("pattern_id") or data.get("id") or f"pat_{uuid.uuid4().hex[:12]}"
        data["pattern_id"] = mid
        data.setdefault("created_at", time.time())
        data.setdefault("status", "OBSERVED")
        with self._lock:
            self._cache.setdefault("behavioral_patterns", {}).setdefault(owner_id, {})[mid] = data
            self._loaded.add("behavioral_patterns")
        self._persist_kind("behavioral_patterns")
        return mid
    
    def get_behavioral_pattern(self, owner_id: str, pattern_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded_v16("behavioral_patterns")
        with self._lock:
            return self._cache.get("behavioral_patterns", {}).get(owner_id, {}).get(pattern_id)
    
    def list_behavioral_patterns(self, owner_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        self._ensure_loaded_v16("behavioral_patterns")
        pg_patterns = []
        if self._pg.is_enabled():
            pg = get_v16_postgres_backend()
            if pg.is_enabled():
                conn = pg._get_conn()
                if conn:
                    try:
                        cur = conn.cursor()
                        cur.execute("SELECT * FROM v16_behavioral_patterns WHERE owner_id = %s ORDER BY created_at DESC LIMIT %s", (owner_id, limit))
                        rows = cur.fetchall()
                        cols = [desc[0] for desc in cur.description]
                        cur.close()
                        for row in rows:
                            pg_patterns.append(dict(zip(cols, row)))
                    except Exception:
                        pass
                    finally:
                        self._put_conn(conn)
        with self._lock:
            json_patterns = list(self._cache.get("behavioral_patterns", {}).get(owner_id, {}).values())
        patterns = self._merge_entities(pg_patterns, json_patterns, "pattern_id")
        return patterns[:limit]
    
    def set_execution_lesson(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        data["updated_at"] = time.time()
        mid = data.get("lesson_id") or data.get("id") or f"les_{uuid.uuid4().hex[:12]}"
        data["lesson_id"] = mid
        data.setdefault("created_at", time.time())
        data.setdefault("status", "OBSERVED")
        with self._lock:
            self._cache.setdefault("execution_lessons", {}).setdefault(owner_id, {})[mid] = data
            self._loaded.add("execution_lessons")
        self._persist_kind("execution_lessons")
        return mid
    
    def get_execution_lesson(self, owner_id: str, lesson_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded_v16("execution_lessons")
        with self._lock:
            return self._cache.get("execution_lessons", {}).get(owner_id, {}).get(lesson_id)
    
    def list_execution_lessons(self, owner_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        self._ensure_loaded_v16("execution_lessons")
        pg_lessons = []
        if self._pg.is_enabled():
            pg = get_v16_postgres_backend()
            if pg.is_enabled():
                conn = pg._get_conn()
                if conn:
                    try:
                        cur = conn.cursor()
                        cur.execute("SELECT * FROM v16_execution_lessons WHERE owner_id = %s ORDER BY created_at DESC LIMIT %s", (owner_id, limit))
                        rows = cur.fetchall()
                        cols = [desc[0] for desc in cur.description]
                        cur.close()
                        for row in rows:
                            pg_lessons.append(dict(zip(cols, row)))
                    except Exception:
                        pass
                    finally:
                        self._put_conn(conn)
        with self._lock:
            json_lessons = list(self._cache.get("execution_lessons", {}).get(owner_id, {}).values())
        lessons = self._merge_entities(pg_lessons, json_lessons, "lesson_id")
        return lessons[:limit]
    
    def set_learned_item(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        data["updated_at"] = time.time()
        mid = data.get("learning_id") or data.get("id") or f"lrn_{uuid.uuid4().hex[:12]}"
        data["learning_id"] = mid
        data.setdefault("created_at", time.time())
        data.setdefault("status", "OBSERVED")
        with self._lock:
            self._cache.setdefault("learned_items", {}).setdefault(owner_id, {})[mid] = data
            self._loaded.add("learned_items")
        self._persist_kind("learned_items")
        return mid
    
    def list_learned_items(self, owner_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        self._ensure_loaded_v16("learned_items")
        with self._lock:
            items = list(self._cache.get("learned_items", {}).get(owner_id, {}).values())
        items.sort(key=lambda x: x.get("updated_at", 0), reverse=True)
        return items[:limit]

    def set_user_correction(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        data["updated_at"] = time.time()
        mid = data.get("correction_id") or data.get("id") or f"corr_{uuid.uuid4().hex[:12]}"
        data["correction_id"] = mid
        data.setdefault("created_at", time.time())
        data.setdefault("status", "OBSERVED")
        with self._lock:
            self._cache.setdefault("user_corrections", {}).setdefault(owner_id, {})[mid] = data
            self._loaded.add("user_corrections")
        self._persist_kind("user_corrections")
        return mid

    def get_user_correction(self, owner_id: str, correction_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded_v16("user_corrections")
        with self._lock:
            return self._cache.get("user_corrections", {}).get(owner_id, {}).get(correction_id)

    def list_user_corrections(self, owner_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        self._ensure_loaded_v16("user_corrections")
        with self._lock:
            items = list(self._cache.get("user_corrections", {}).get(owner_id, {}).values())
        items.sort(key=lambda x: x.get("created_at", 0), reverse=True)
        return items[:limit]
    
    def set_memory_feedback(self, owner_id: str, data: Dict[str, Any]) -> str:
        data["owner_id"] = owner_id
        data["updated_at"] = time.time()
        mid = data.get("feedback_id") or data.get("id") or f"fb_{uuid.uuid4().hex[:12]}"
        data["feedback_id"] = mid
        data.setdefault("created_at", time.time())
        data.setdefault("status", "OBSERVED")
        with self._lock:
            self._cache.setdefault("memory_feedback", {}).setdefault(owner_id, {})[mid] = data
            self._loaded.add("memory_feedback")
        self._persist_kind("memory_feedback")
        return mid
    
    def get_memory_feedback(self, owner_id: str, feedback_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_loaded_v16("memory_feedback")
        with self._lock:
            return self._cache.get("memory_feedback", {}).get(owner_id, {}).get(feedback_id)
    
    def list_memory_feedback(self, owner_id: str, memory_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        self._ensure_loaded_v16("memory_feedback")
        with self._lock:
            feedbacks = list(self._cache.get("memory_feedback", {}).get(owner_id, {}).values())
        if memory_id:
            feedbacks = [f for f in feedbacks if f.get("memory_id") == memory_id]
        return feedbacks[:limit]
    
    # -- Embedding Operations --
    
    def _get_embedding(self, text: str, model: str = V16_EMBEDDING_MODEL) -> Optional[List[float]]:
        """Get embedding for text with caching."""
        cache = get_embedding_cache()
        cached = cache.get(model, "1.0", text)
        if cached:
            return cached
        
        # Generate embedding via FastEmbed
        try:
            from memory.embedding.router import embedding_router
            result = embedding_router.embed(text, check_policy=True)
            if result:
                vector = result.vector
                # Cache the result
                cache._put_impl("fastembed", "1.0", text, vector)
                return vector
        except Exception as e:
            print(f"[V16 Store] Embedding generation failed: {e}")
        return None
    
    def embed_memory(self, owner_id: str, memory_id: str, text: str, memory_type: str) -> bool:
        """Generate and store embedding for a memory."""
        vector = self._get_embedding(text)
        if not vector:
            return False
        
        content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        
        # Store in PostgreSQL if available
        if self._pg.is_enabled():
            pg = get_v16_postgres_backend()
            if pg.is_enabled():
                conn = pg._get_conn()
                if conn:
                    try:
                        cur = conn.cursor()
                        cur.execute("""
                            INSERT INTO v16_memory_embeddings (memory_id, owner_id, vector, model, model_version, content_hash, created_at, updated_at)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                            ON CONFLICT (memory_id) DO UPDATE SET
                                owner_id = EXCLUDED.owner_id,
                                vector = EXCLUDED.vector,
                                model = EXCLUDED.model,
                                model_version = EXCLUDED.model_version,
                                content_hash = EXCLUDED.content_hash,
                                updated_at = EXCLUDED.updated_at
                        """, (memory_id, owner_id, vector, "all-MiniLM-L6-v2", "1.0", content_hash, time.time(), time.time()))
                        conn.commit()
                        cur.close()
                        return True
                    except Exception as e:
                        conn.rollback()
                        print(f"[V16 Store] Embedding save error: {e}")
                    finally:
                        self._put_conn(conn)
        return False
    
    def search_semantic(self, owner_id: str, query: str, memory_types: Optional[List[str]] = None, 
                        limit: int = 20, similarity_threshold: float = 0.4) -> List[Dict[str, Any]]:
        """Semantic search using pgvector."""
        if not self._pg.is_enabled():
            return []
        
        query_vector = self._get_embedding(query)
        if not query_vector:
            return []
        
        pg = get_v16_postgres_backend()
        if not pg.is_enabled():
            return []
        
        conn = pg._get_conn()
        if not conn:
            return []
        
        try:
            cur = conn.cursor()
            # Build type filter
            type_filter = ""
            params = [owner_id, query_vector, limit]
            if memory_types:
                placeholders = ",".join(["%s"] * len(memory_types))
                type_filter = f"AND me.memory_type IN ({','.join(['%s'] * len(memory_types))})"
                params = [owner_id, query_vector] + memory_types + [limit]
            else:
                type_filter = ""
                params = [owner_id, query_vector, limit]
            
            query = f"""
                SELECT me.memory_id, me.owner_id, me.memory_type, me.title, me.content, me.summary,
                       me.created_at, me.updated_at, 1 - (me.vector <=> %s) AS similarity
                FROM v16_memory_embeddings me
                JOIN (
                    SELECT memory_id FROM v16_consolidated_memories WHERE owner_id = %s
                    UNION SELECT memory_id FROM v16_entity_resolutions WHERE owner_id = %s
                    UNION SELECT memory_id FROM v16_cross_session_syntheses WHERE owner_id = %s
                    UNION SELECT memory_id FROM v16_lessons_learned WHERE owner_id = %s
                    UNION SELECT memory_id FROM v16_technical_knowledge WHERE owner_id = %s
                    UNION SELECT memory_id FROM v16_skills WHERE owner_id = %s
                    UNION SELECT memory_id FROM v16_preferences WHERE owner_id = %s
                ) m ON me.memory_id = m.memory_id
                WHERE 1 - (me.vector <=> %s) >= %s
                ORDER BY me.vector <=> %s
                LIMIT %s
            """
            # Simplified query for now
            cur.execute("""
                SELECT memory_id, owner_id, memory_type, title, content, summary,
                       created_at, updated_at, 1 - (vector <=> %s) AS similarity
                FROM v16_memory_embeddings
                WHERE owner_id = %s AND 1 - (vector <=> %s) >= %s
                ORDER BY vector <=> %s
                LIMIT %s
            """, (query_vector, owner_id, query_vector, similarity_threshold, query_vector, limit))
            
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
            cur.close()
            results = []
            for row in rows:
                d = dict(zip(cols, row))
                d["similarity"] = float(d.get("similarity", 0))
                results.append(d)
            return results
        except Exception as e:
            print(f"[V16 Store] Semantic search error: {e}")
            return []
        finally:
            self._put_conn(conn)
    
    # -- Entity Resolution --
    
    def resolve_entities(self, owner_id: str, memory_ids: List[str], 
                         similarity_threshold: float = 0.85) -> EntityResolutionResult:
        """Resolve potential duplicate entities."""
        if len(memory_ids) < 2:
            return EntityResolutionResult(success=False, error="Need at least 2 memory IDs to resolve")
        
        # Load all memories
        memories = []
        for mid in memory_ids:
            mem = self.get_memory(owner_id, mid)
            if mem:
                memories.append(mem)
        
        if len(memories) < 2:
            return EntityResolutionResult(success=False, error="Could not load sufficient memories")
        
        # Simple similarity-based resolution (can be enhanced with embeddings)
        clusters = self._cluster_similar_memories(memories, similarity_threshold)
        
        results = []
        for cluster in clusters:
            if len(cluster) <= 1:
                continue
            
            # Pick canonical (highest confidence, most recent)
            canonical = max(cluster, key=lambda m: (m.get("confidence", 0), m.get("updated_at", 0)))
            aliases = [m for m in cluster if m["memory_id"] != canonical["memory_id"]]
            
            resolution_id = f"er_{uuid.uuid4().hex[:12]}"
            resolution = EntityResolution(
                resolution_id=resolution_id,
                owner_id=owner_id,
                canonical_entity_id=canonical["memory_id"],
                entity_type=canonical.get("memory_type", "SEMANTIC"),
                canonical_title=canonical.get("title", ""),
                canonical_content=canonical.get("content", ""),
                alias_ids=[a["memory_id"] for a in aliases],
                alias_titles=[a.get("title", "") for a in aliases],
                resolution_status="CANDIDATE",
                resolution_confidence=0.8,
                resolution_evidence=f"Clustered {len(cluster)} similar memories",
                source_memory_ids=[m["memory_id"] for m in cluster]
            )
            
            resolution_id = self.set_entity_resolution(owner_id, resolution.to_memory_record().to_dict())
            results.append(resolution_id)
        
        return EntityResolutionResult(
            success=True,
            resolution_id=results[0] if results else None,
            canonical_entity_id=results[0] if results else None,
            merged_memory_ids=[mid for cluster in clusters for mid in [m["memory_id"] for m in cluster] if len(cluster) > 1],
            resolution_confidence=0.8,
            relationships=[],
        )
    
    def _cluster_similar_memories(self, memories: List[Dict[str, Any]], threshold: float) -> List[List[Dict[str, Any]]]:
        """Simple clustering based on title/content similarity."""
        # This is a placeholder - real implementation would use embeddings
        clusters = []
        used = set()
        for i, mem in enumerate(memories):
            if mem["memory_id"] in used:
                continue
            cluster = [mem]
            used.add(mem["memory_id"])
            for j, other in enumerate(memories[i+1:], i+1):
                if other["memory_id"] in used:
                    continue
                # Simple Jaccard similarity on words
                sim = self._jaccard_similarity(mem.get("title", "") + " " + mem.get("content", ""),
                                               other.get("title", "") + " " + other.get("content", ""))
                if sim >= threshold:
                    cluster.append(other)
                    used.add(other["memory_id"])
            clusters.append(cluster)
        return clusters
    
    def _jaccard_similarity(self, text1: str, text2: str) -> float:
        words1 = set(text1.lower().split())
        words2 = set(text2.lower().split())
        if not words1 or not words2:
            return 0.0
        intersection = words1 & words2
        union = words1 | words2
        return len(intersection) / len(union) if union else 0.0
    
    # -- Cross-Session Synthesis --
    
    def generate_cross_session_synthesis(self, owner_id: str, scope: str = "DAILY",
                                         window_start: Optional[float] = None,
                                         window_end: Optional[float] = None) -> SynthesisResult:
        """Generate a cross-session synthesis for the given time window."""
        now = time.time()
        if window_start is None:
            if scope == "DAILY":
                window_start = now - 86400
            elif scope == "WEEKLY":
                window_start = now - 7 * 86400
            else:
                window_start = now - 86400
        if window_end is None:
            window_end = now
        
        # Collect memories in window
        all_memories = self._collect_memories_in_window(owner_id, window_start, window_end)
        
        if not all_memories:
            return SynthesisResult(success=False, error="No memories in window")
        
        # Generate synthesis using local LLM
        synthesis_content = self._synthesize_memories(all_memories, scope)
        
        synthesis_id = f"syn_{uuid.uuid4().hex[:12]}"
        synthesis = CrossSessionSynthesis(
            synthesis_id=synthesis_id,
            owner_id=owner_id,
            scope=scope,
            window_start=window_start,
            window_end=window_end,
            source_session_ids=[],  # Would track sessions
            source_memory_ids=[m["memory_id"] for m in all_memories],
            title=f"{scope.capitalize()} Synthesis",
            content=synthesis_content,
            summary=synthesis_content[:500] + "..." if len(synthesis_content) > 500 else synthesis_content,
            confidence=0.7,
            key_insights=[],  # Would extract from synthesis
            action_items=[],
            decisions=[],
            open_questions=[],
            patterns_detected=[],
        )
        
        sid = self.set_cross_session_synthesis(owner_id, synthesis.to_memory_record().to_dict())
        
        return SynthesisResult(
            success=True,
            synthesis_id=sid,
            title=synthesis.title,
            content=synthesis.content,
            summary=synthesis.summary,
            confidence=synthesis.confidence,
        )
    
    def _collect_memories_in_window(self, owner_id: str, start: float, end: float) -> List[Dict[str, Any]]:
        """Collect all memories for owner within time window."""
        memories = []
        # This would iterate through all entity types and collect
        # For now, return empty - would be implemented with store queries
        return memories
    
    def _synthesize_memories(self, memories: List[Dict[str, Any]], scope: str) -> str:
        """Synthesize memories into coherent narrative using local LLM."""
        if not memories:
            return "No memories to synthesize."
        
        # Build context for LLM
        context_parts = []
        for m in memories[:20]:  # Limit to avoid token limits
            context_parts.append(f"- {m.get('title', 'Untitled')}: {m.get('content', '')[:200]}")
        
        prompt = f"""You are DOOM's synthesis engine. Synthesize the following memories into a coherent {scope.lower()} summary.
        
Memories:
{chr(10).join(context_parts)}

Provide:
1. A concise summary (2-3 sentences)
2. Key insights (bullet points)
3. Action items (if any)
4. Decisions made (if any)
5. Patterns detected (if any)

Be concise and evidence-based. Do not invent information not in the memories.
"""
        
        try:
            from core.v15.intelligence import _ollama_generate
            result = _ollama_generate(prompt, temperature=0.3, timeout_sec=60)
            return result if result else f"Synthesis of {len(memories)} memories for {scope}."
        except Exception:
            return f"Synthesis of {len(memories)} memories for {scope}. (Model unavailable)"
    
    # -- Memory Retrieval --
    
    def search_memories(self, query: MemorySearchQuery) -> MemorySearchResult:
        """Search memories using hybrid lexical + semantic search."""
        # Implementation would use hybrid search
        # This is a stub - full implementation in search module
        return MemorySearchResult(
            query=query,
            memories=[],
            total_count=0,
            retrieval_mode="HYBRID",
            retrieval_latency_ms=0.0,
        )
    
    # -- Memory Lifecycle --
    
    def supersede_memory(self, owner_id: str, old_memory_id: str, new_memory) -> bool:
        """Supersede an old memory with a new one."""
        # Handle MemoryRecord, dict, or string (memory_id)
        if isinstance(new_memory, MemoryRecord):
            new_memory_id = new_memory.memory_id
        elif isinstance(new_memory, dict):
            new_memory_id = new_memory.get("memory_id")
        else:
            # Assume it's a memory_id string
            new_memory_id = new_memory
        
        # Mark old as superseded
        self.update_memory(owner_id, old_memory_id, {"status": "SUPERSEDED", "superseded_by": new_memory_id})
        # Link new to old
        self.update_memory(owner_id, new_memory_id, {"supersedes": [old_memory_id]})
        return True
    
    def archive_memory(self, owner_id: str, memory_id: str) -> bool:
        """Archive a memory."""
        return self.update_memory(owner_id, memory_id, {"status": "ARCHIVED"})
    
    def delete_memory(self, owner_id: str, memory_id: str) -> bool:
        """Delete a memory (soft delete)."""
        return self.update_memory(owner_id, memory_id, {"status": "DELETED"})
    
    def expire_memories(self, owner_id: str) -> int:
        """Expire old memories based on TTL."""
        # Would implement TTL-based expiration
        return 0
    
    # -- Access Logging --
    
    def log_memory_access(self, owner_id: str, memory_id: str, access_type: str = "READ",
                          query: Optional[str] = None, rank: Optional[int] = None,
                          relevance: Optional[float] = None) -> None:
        """Log memory access for analytics."""
        if not self._pg.is_enabled():
            return
        pg = get_v16_postgres_backend()
        if not pg.is_enabled():
            return
        conn = pg._get_conn()
        if not conn:
            return
        try:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO v16_memory_access_log (log_id, memory_id, owner_id, timestamp, access_type, query, search_rank, relevance_score, session_id, metadata)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """, (f"log_{uuid.uuid4().hex[:12]}", memory_id, owner_id, time.time(), access_type, query, rank, relevance, None, json.dumps({})))
            conn.commit()
            cur.close()
        except Exception:
            conn.rollback()
        finally:
            self._put_conn(conn)
    
    # -- Generic Memory CRUD (for V16 types) --
    
    def get_memory(self, owner_id: str, memory_id: str) -> Optional[Dict[str, Any]]:
        """Get any V16 memory by ID (checks all V16 entity types)."""
        for kind in ("consolidated_memories", "entity_resolutions", "cross_session_syntheses",
                     "lessons_learned", "technical_knowledge", "skills", "preferences",
                     "learned_preferences", "behavioral_patterns", "execution_lessons",
                     "learned_items", "user_corrections", "memory_feedback"):
            self._ensure_loaded_v16(kind)
            with self._lock:
                mem = self._cache.get(kind, {}).get(owner_id, {}).get(memory_id)
                if mem:
                    mem["_v16_kind"] = kind
                    return mem
        return None
    
    def set_memory(self, owner_id: str, data: Dict[str, Any]) -> str:
        """Generic set memory (determines kind from data)."""
        kind = data.get("_v16_kind") or data.get("memory_type", "").lower()
        if kind == "consolidated_memory":
            return self.set_consolidated_memory(owner_id, data)
        elif kind == "entity_resolution":
            return self.set_entity_resolution(owner_id, data)
        elif kind == "cross_session_synthesis":
            return self.set_cross_session_synthesis(owner_id, data)
        elif kind == "lesson_learned":
            return self.set_lesson_learned(owner_id, data)
        elif kind == "technical_knowledge":
            return self.set_technical_knowledge(owner_id, data)
        elif kind == "skill":
            return self.set_skill(owner_id, data)
        elif kind == "preference":
            return self.set_preference(owner_id, data)
        # V16.1 adaptive learning
        elif kind in ("learned_preference", "learned_preferences"):
            return self.set_learned_preference(owner_id, data)
        elif kind in ("behavioral_pattern", "behavioral_patterns"):
            return self.set_behavioral_pattern(owner_id, data)
        elif kind in ("execution_lesson", "execution_lessons"):
            return self.set_execution_lesson(owner_id, data)
        elif kind in ("learned_item", "learned_items"):
            return self.set_learned_item(owner_id, data)
        elif kind in ("user_correction", "user_corrections"):
            return self.set_user_correction(owner_id, data)
        elif kind in ("memory_feedback", "memory_feedbacks"):
            return self.set_memory_feedback(owner_id, data)
        else:
            # Default to consolidated
            return self.set_consolidated_memory(owner_id, data)
    
    def update_memory(self, owner_id: str, memory_id: str, updates: Dict[str, Any]) -> bool:
        """Update any V16 memory by ID."""
        for kind in ("consolidated_memories", "entity_resolutions", "cross_session_syntheses",
                     "lessons_learned", "technical_knowledge", "skills", "preferences",
                     "learned_preferences", "behavioral_patterns", "execution_lessons",
                     "learned_items", "user_corrections", "memory_feedback"):
            self._ensure_loaded_v16(kind)
            with self._lock:
                owner_map = self._cache.get(kind, {}).get(owner_id)
                if owner_map and memory_id in owner_map:
                    entity = owner_map[memory_id]
                    entity.update(updates)
                    entity["updated_at"] = time.time()
                    self._persist_kind(kind)
                    return True
        return False
    
    def delete_memory(self, owner_id: str, memory_id: str) -> bool:
        """Delete any V16 memory by ID."""
        for kind in ("consolidated_memories", "entity_resolutions", "cross_session_syntheses",
                     "lessons_learned", "technical_knowledge", "skills", "preferences",
                     "learned_preferences", "behavioral_patterns", "execution_lessons",
                     "learned_items", "user_corrections", "memory_feedback"):
            self._ensure_loaded_v16(kind)
            with self._lock:
                owner_map = self._cache.get(kind, {}).get(owner_id)
                if owner_map and memory_id in owner_map:
                    del owner_map[memory_id]
                    self._persist_kind(kind)
                    # Also delete from PG
                    if self._pg.is_enabled():
                        pg = get_v16_postgres_backend()
                        if pg.is_enabled():
                            conn = pg._get_conn()
                            if conn:
                                try:
                                    table_map = {
                                        "consolidated_memories": "v16_consolidated_memories",
                                        "entity_resolutions": "v16_entity_resolutions",
                                        "cross_session_syntheses": "v16_cross_session_syntheses",
                                        "lessons_learned": "v16_lessons_learned",
                                        "technical_knowledge": "v16_technical_knowledge",
                                        "skills": "v16_skills",
                                        "preferences": "v16_preferences",
                                    }
                                    table = table_map.get(kind)
                                    if table:
                                        cur = conn.cursor()
                                        cur.execute(f"DELETE FROM {table} WHERE owner_id = %s AND memory_id = %s", (owner_id, memory_id))
                                        conn.commit()
                                        cur.close()
                                except Exception:
                                    conn.rollback()
                                finally:
                                    self._put_conn(conn)
                    return True
        return False
    
    def get_storage_stats(self) -> Dict[str, Any]:
        """Get comprehensive storage statistics."""
        stats = {"json": {}, "postgres": {"enabled": self._pg.is_enabled()}}
        with self._lock:
            for kind in V16_ENTITY_FILES:
                path = _v16_path_for(kind)
                if path.exists():
                    stats["json"][kind] = path.stat().st_size
                else:
                    stats["json"][kind] = 0
        return stats

    def reset(self) -> None:
        """Clear all in-memory cache and on-disk data. Test-only."""
        with self._lock:
            self._cache = {k: {} for k in V16_ENTITY_FILES}
            self._loaded = set()
        for kind in V16_ENTITY_FILES:
            _atomic_write_json(_v16_path_for(kind), {})

    def close(self) -> None:
        """Close the store and release resources."""
        if self._pg and self._pg._pool:
            try:
                self._pg._pool.closeall()
            except Exception:
                pass


# Global V16 store instance (lazy initialization)
_v16_store: Optional[V16PersonalStore] = None
_v16_store_lock = threading.Lock()


def get_v16_store() -> V16PersonalStore:
    """Get the global V16 store instance (lazy initialization)."""
    global _v16_store
    with _v16_store_lock:
        if _v16_store is None:
            _v16_store = V16PersonalStore()
        return _v16_store


def reset_v16_store() -> None:
    """Reset the global V16 store instance (for tests)."""
    global _v16_store
    with _v16_store_lock:
        _v16_store = None
    v16_store = V16PersonalStore()