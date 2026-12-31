"""
DOOM V16.0 — Memory Search Module.

Hybrid lexical + semantic search with six-factor ranking.
Integrates V15 store, V5.1 memory retriever, and V16 embeddings.
"""

from __future__ import annotations

import hashlib
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from core.v15.store import personal_store as v15_store
from core.v16.models import (
    MemoryRecord, MemorySearchQuery, MemorySearchResult, SemanticMatch, LexicalMatch,
    V16_MAX_LEXICAL_CANDIDATES, V16_MAX_SEMANTIC_CANDIDATES, V16_MAX_MERGED_CANDIDATES,
    V16_MAX_RESULTS, V16_SEMANTIC_SIMILARITY_THRESHOLD, V16_RELEVANCE_THRESHOLD,
    V16_MAX_RETRIEVAL_RECORDS, V16_HYBRID_WEIGHTS, HybridRankingWeights,
    MemorySearchQuery, MemorySearchResult, SemanticMatch, LexicalMatch,
    _now
)
from core.v16.store import get_v16_store
from core.v15.store import personal_store as v15_store


class MemorySearchEngine:
    """
    V16 Memory Search Engine.
    
    Hybrid search combining:
    - Lexical search (keyword/BM25-style)
    - Semantic search (vector similarity via pgvector)
    - Six-factor hybrid ranking
    
    Features:
    - Owner-scoped (strict isolation)
    - Bounded candidates at each stage
    - Policy filtering (privacy, project, type)
    - Graceful degradation (semantic failure falls back to lexical)
    - Access logging for relevance tuning
    """
    
    def __init__(self, store=None) -> None:
        self.store = store or get_v16_store()
        self._lock = __import__("threading").RLock()
    
    # ========================================================================
    # Public API
    # ========================================================================
    
    def search(self, query: MemorySearchQuery) -> MemorySearchResult:
        """
        Main search entry point.
        
        Combines lexical and semantic search with hybrid ranking.
        """
        t_start = time.time()
        
        # Phase 1: Lexical candidate retrieval
        lexical_candidates = self._lexical_search(query)
        
        # Phase 2: Semantic candidate retrieval
        semantic_matches = []
        if query.enable_semantic:
            semantic_matches = self._semantic_search(query)
        
        # Phase 3: Merge and deduplicate
        merged_candidates = self._merge_candidates(lexical_candidates, semantic_matches)
        
        # Phase 4: Hybrid ranking
        ranked = self._hybrid_rank(query, merged_candidates)
        
        # Phase 5: Final filtering and bounding
        final_memories = self._finalize_results(query, ranked)
        
        # Log access for relevance tuning
        for i, mem in enumerate(final_memories):
            mem_id = mem.get("memory_id") or mem.get("id") or mem.get("goal_id") or mem.get("project_id") or mem.get("task_id") or mem.get("decision_id") or mem.get("date_id") or mem.get("insight_id")
            if mem_id:
                self.store.log_memory_access(
                    query.owner_id,
                    mem_id,
                    "SEARCH_MATCH",
                    query=query.query,
                    rank=i + 1,
                    relevance=mem.get("_relevance_score", 0.0)
                )
        
        return MemorySearchResult(
            query=query,
            memories=final_memories,
            total_count=len(final_memories),
            retrieval_mode=self._determine_mode(lexical_candidates, semantic_matches),
            retrieval_latency_ms=(time.time() - t_start) * 1000,
            semantic_candidates=len(semantic_matches),
            lexical_candidates=len(lexical_candidates),
            merged_candidates=len(merged_candidates),
        )
    
    def search_simple(
        self,
        owner_id: str,
        query: str,
        memory_types: Optional[List[str]] = None,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        """Simplified search interface."""
        query_obj = MemorySearchQuery(
            owner_id=owner_id,
            query=query,
            memory_types=[MemoryType(t) for t in memory_types] if memory_types else None,
            max_results=limit,
        )
        result = self.search(query_obj)
        return result.memories
    
    def search_by_project(
        self,
        owner_id: str,
        project_id: str,
        query: str = "",
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        """Search memories within a specific project."""
        query_obj = MemorySearchQuery(
            owner_id=owner_id,
            query=query,
            project_id=project_id,
            max_results=limit,
        )
        result = self.search(query_obj)
        return result.memories
    
    def search_preferences(
        self,
        owner_id: str,
        query: str = "",
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """Search user preferences."""
        query_obj = MemorySearchQuery(
            owner_id=owner_id,
            query=query,
            memory_types=[MemoryType.PREFERENCE],
            max_results=limit,
        )
        result = self.search(query_obj)
        return result.memories
    
    def search_learned_preferences(
        self,
        owner_id: str,
        query: str = "",
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """Search learned preferences."""
        query_obj = MemorySearchQuery(
            owner_id=owner_id,
            query=query,
            memory_types=[MemoryType.LEARNED_PREFERENCE],
            max_results=limit,
        )
        result = self.search(query_obj)
        return result.memories
    
    def search_patterns(
        self,
        owner_id: str,
        query: str = "",
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """Search behavioral patterns."""
        query_obj = MemorySearchQuery(
            owner_id=owner_id,
            query=query,
            memory_types=[MemoryType.BEHAVIORAL_PATTERN],
            max_results=limit,
        )
        result = self.search(query_obj)
        return result.memories
    
    def search_execution_lessons(
        self,
        owner_id: str,
        query: str = "",
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """Search execution lessons."""
        query_obj = MemorySearchQuery(
            owner_id=owner_id,
            query=query,
            memory_types=[MemoryType.EXECUTION_LESSON],
            max_results=limit,
        )
        result = self.search(query_obj)
        return result.memories
    
    def search_feedback(
        self,
        owner_id: str,
        query: str = "",
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """Search memory feedback."""
        query_obj = MemorySearchQuery(
            owner_id=owner_id,
            query=query,
            memory_types=[MemoryType.MEMORY_FEEDBACK],
            max_results=limit,
        )
        result = self.search(query_obj)
        return result.memories
    
    # ========================================================================
    # Private Methods - Phase 1: Lexical Search
    # ========================================================================
    
    def _lexical_search(self, query: MemorySearchQuery) -> List[LexicalMatch]:
        """Lexical (keyword-based) candidate retrieval."""
        # Extract search terms
        terms = self._extract_search_terms(query.query) if query.query else []
        
        # If no query terms, no tags, and no explicit request for all memories, return empty
        # Allow searching by owner_id alone (returns all memories for owner)
        if not query.query and not query.tags:
            # Allow empty query to return all memories for owner (for browsing)
            pass  # Continue to search all memories
        
        # Extract search terms
        terms = self._extract_search_terms(query.query) if query.query else []
        
        # Collect candidates from all V16 memory types
        candidates: Dict[str, Tuple[Dict, float]] = {}  # memory_id -> (record, score)
        
        # Search each V16 entity type
        for kind in ("consolidated_memories", "entity_resolutions", "cross_session_syntheses",
                      "lessons_learned", "technical_knowledge", "skills", "preferences",
                      "learned_preferences", "behavioral_patterns", "execution_lessons",
                      "learned_items", "user_corrections", "memory_feedback"):
            self.store._ensure_loaded_v16(kind)
            
            with self.store._lock:
                owner_bucket = self.store._cache.get(kind, {}).get(query.owner_id, {})
                for mem_id, mem in owner_bucket.items():
                    score = self._lexical_score(mem, terms) if terms else 0.0
                    # Include all memories if no terms (for tag-only search), or if score > 0
                    if not terms or score > 0:
                        # Add kind info for type filtering
                        mem_with_kind = dict(mem)
                        mem_with_kind["_v16_kind"] = kind
                        if mem_id not in candidates or score > candidates[mem_id][1]:
                            candidates[mem_id] = (mem_with_kind, score)
        
        # Also search V15 entities (goals, projects, tasks, etc.)
        v15_kinds = ("goals", "projects", "tasks", "decisions", "dates", "insights")
        for kind in v15_kinds:
            v15_store._ensure_loaded(kind)
            with v15_store._lock:
                owner_bucket = v15_store._cache.get(kind, {}).get(query.owner_id, {})
                for mem_id, mem in owner_bucket.items():
                    score = self._lexical_score(mem, terms) if terms else 0.0
                    if not terms or score > 0:
                        mem_with_kind = dict(mem)
                        mem_with_kind["_v16_kind"] = kind
                        if mem_id not in candidates or score > candidates[mem_id][1]:
                            candidates[mem_id] = (mem_with_kind, score)
        
        # Convert to LexicalMatch objects
        matches = []
        for mem_id, (mem, score) in candidates.items():
            matched_terms = self._get_matched_terms(mem, terms) if terms else []
            matches.append(LexicalMatch(
                memory_id=mem_id,
                score=score,
                matched_terms=matched_terms,
                record=mem,
            ))
        
        # Sort by score descending and bound
        matches.sort(key=lambda x: x.score, reverse=True)
        return matches[:V16_MAX_LEXICAL_CANDIDATES]
    
    def _extract_search_terms(self, query: str) -> List[str]:
        """Extract significant search terms from query."""
        # Simple tokenization
        words = re.findall(r'\b\w{3,}\b', query.lower())
        
        # Filter stopwords
        stopwords = {
            "what", "which", "where", "when", "that", "this", "with", "from",
            "have", "been", "about", "the", "and", "for", "are", "not", "but",
            "can", "you", "how", "who", "why", "was", "were", "has", "had",
            "your", "will", "should", "could", "would", "there", "their",
        }
        
        significant = [w for w in words if w not in stopwords and len(w) >= 3]
        return significant[:5]  # Limit to top 5 terms
    
    def _lexical_score(self, memory: Dict[str, Any], terms: List[str]) -> float:
        """Compute lexical relevance score for a memory."""
        if not terms:
            return 0.0
        
        # Build searchable text
        text_parts = [
            memory.get("title", ""),
            memory.get("content", ""),
            memory.get("summary", ""),
            " ".join(memory.get("tags", [])),
            memory.get("search_text", ""),
        ]
        full_text = " ".join(filter(None, text_parts)).lower()
        
        if not full_text:
            return 0.0
        
        # Score: count term occurrences with position weighting
        score = 0.0
        for term in terms:
            # Title matches weighted higher
            title = memory.get("title", "").lower()
            content = memory.get("content", "").lower()
            
            if term in title:
                score += 2.0
            if term in content:
                score += 1.0
            if term in memory.get("summary", "").lower():
                score += 1.5
            if term in " ".join(memory.get("tags", [])).lower():
                score += 1.0
        
        # Normalize by text length (rough)
        text_len = len(full_text)
        if text_len > 0:
            score = score / (1 + text_len / 1000)
        
        return score
    
    def _get_matched_terms(self, memory: Dict[str, Any], terms: List[str]) -> List[str]:
        """Get list of terms that matched in memory."""
        text = " ".join([
            memory.get("title", ""),
            memory.get("content", ""),
            memory.get("summary", ""),
            " ".join(memory.get("tags", [])),
        ]).lower()
        
        return [t for t in terms if t in text]
    
    # ========================================================================
    # Private Methods - Phase 2: Semantic Search
    # ========================================================================
    
    def _semantic_search(self, query: MemorySearchQuery) -> List[SemanticMatch]:
        """Semantic (vector similarity) search using pgvector."""
        if not query.query or not query.query.strip():
            return []
        
        if not self.store._pg.is_enabled():
            return []
        
        # Generate query embedding
        query_vector = self.store._get_embedding(query.query)
        if not query_vector:
            return []
        
        # Search via pgvector
        results = self.store.search_semantic(
            owner_id=query.owner_id,
            query=query.query,
            memory_types=[t.value for t in query.memory_types] if query.memory_types else None,
            limit=V16_MAX_SEMANTIC_CANDIDATES,
            similarity_threshold=V16_SEMANTIC_SIMILARITY_THRESHOLD,
        )
        
        matches = []
        for r in results:
            matches.append(SemanticMatch(
                memory_id=r.get("memory_id", ""),
                similarity=r.get("similarity", 0.0),
                distance=1.0 - r.get("similarity", 0.0),
                record=r,
            ))
        
        return matches
    
    # ========================================================================
    # Private Methods - Phase 3: Merge Candidates
    # ========================================================================
    
    def _merge_candidates(
        self,
        lexical: List[LexicalMatch],
        semantic: List[SemanticMatch],
    ) -> List[Tuple[Dict[str, Any], float, float]]:
        """Merge lexical and semantic candidates by memory_id."""
        candidate_map: Dict[str, Tuple[Dict, float, float]] = {}
        
        # Add lexical candidates
        for match in lexical:
            if match.record:
                candidate_map[match.memory_id] = (match.record, match.score, 0.0)
        
        # Add semantic candidates (merge or add)
        for match in semantic:
            mid = match.memory_id
            if mid in candidate_map:
                existing_rec, lex_score, _ = candidate_map[mid]
                candidate_map[mid] = (existing_rec, lex_score, match.similarity)
            else:
                if match.record:
                    candidate_map[mid] = (match.record, 0.0, match.similarity)
        
        # Convert to list of (record, lexical_score, semantic_score)
        return list(candidate_map.values())
    
    # ========================================================================
    # Private Methods - Phase 4: Hybrid Ranking
    # ========================================================================
    
    def _hybrid_rank(
        self,
        query: MemorySearchQuery,
        candidates: List[Tuple[Dict, float, float]],
    ) -> List[Tuple[Dict, float]]:
        """Six-factor hybrid ranking with tag relevance bonus."""
        weights = query.weights or V16_HYBRID_WEIGHTS
        
        scored = []
        for record, lex_score, sem_score in candidates:
            # Compute six factors
            s_lex = lex_score
            s_sem = sem_score
            s_imp = self._importance_score(record)
            s_rec = self._recency_score(record)
            s_conf = record.get("confidence", 0.5)
            s_proj = self._project_relevance(query, record)
            
            # Tag relevance bonus for tag-only searches
            tag_bonus = 0.0
            if query.tags and not query.query:
                record_tags = set(record.get("tags", []))
                query_tags = set(query.tags)
                if query.tags_mode == "ANY" and query_tags & set(record.get("tags", [])):
                    tag_bonus = 0.3
                elif query.tags_mode == "ALL" and query_tags.issubset(set(record.get("tags", []))):
                    tag_bonus = 0.4
                elif query.tags_mode == "NONE" and not query_tags & set(record.get("tags", [])):
                    tag_bonus = 0.3
                else:
                    tag_bonus = 0.0
            
            # Weighted sum
            score = (
                weights.weight_lexical * s_lex +
                weights.weight_semantic * s_sem +
                weights.weight_importance * s_imp +
                weights.weight_recency * s_rec +
                weights.weight_confidence * s_conf +
                weights.weight_project * s_proj +
                0.15 * tag_bonus  # Tag relevance bonus
            )
            
            scored.append((record, score))
        
        # Sort by score descending
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored
    
    def _importance_score(self, record: Dict) -> float:
        """Compute importance score (0-1)."""
        # Base on explicit importance, tags, type
        base = record.get("metadata", {}).get("importance", 0.5)
        tags = record.get("tags", [])
        if "important" in tags or "critical" in tags:
            base = max(base, 0.8)
        if "reference" in tags or "archive" in tags:
            base = min(base, 0.3)
        return base
    
    def _recency_score(self, record: Dict) -> float:
        """Compute recency score (0-1, newer = higher)."""
        updated = record.get("updated_at") or record.get("created_at") or 0
        if updated == 0:
            return 0.5
        
        age_days = (time.time() - updated) / 86400
        # Exponential decay with 30-day half-life
        return max(0.0, min(1.0, 2 ** (-age_days / 30.0)))
    
    def _project_relevance(self, query: MemorySearchQuery, record: Dict) -> float:
        """Compute project relevance score."""
        if not query.project_id:
            return 0.0
        
        record_project = record.get("project_id") or record.get("metadata", {}).get("project_id")
        if record_project == query.project_id:
            return 1.0
        return 0.0
    
    # ========================================================================
    # Private Methods - Phase 5: Finalize Results
    # ========================================================================
    
    def _finalize_results(
        self,
        query: MemorySearchQuery,
        ranked: List[Tuple[Dict, float]],
    ) -> List[Dict[str, Any]]:
        """Apply final filters and bounds."""
        results = []
        
        # Lower threshold for tag-only searches and empty queries (browse all)
        relevance_threshold = V16_RELEVANCE_THRESHOLD
        if not query.query and query.tags:
            relevance_threshold = 0.1  # Lower threshold for tag-only searches
        elif not query.query and not query.tags:
            relevance_threshold = 0.1  # Lower threshold for browse-all queries
        
        for record, score in ranked:
            # Relevance threshold
            if score < relevance_threshold:
                continue
            
            # Confidence filter
            if record.get("confidence", 0.5) < query.min_confidence:
                continue
            
            # Type filter
            if query.memory_types:
                mem_type = record.get("memory_type") or record.get("_v16_kind")
                if mem_type and mem_type not in [t.value for t in query.memory_types]:
                    continue
            
            # Recency filter
            if query.recency_days:
                updated = record.get("updated_at") or record.get("created_at") or 0
                age_days = (time.time() - updated) / 86400
                if age_days > query.recency_days:
                    continue
            
            # Tag filter
            if query.tags:
                tags = set(record.get("tags", []))
                query_tags = set(query.tags)
                if query.tags_mode == "ALL":
                    if not query_tags.issubset(tags):
                        continue
                elif query.tags_mode == "ANY":
                    if not query_tags & tags:
                        continue
                    elif query.tags_mode == "NONE":
                        if query_tags & tags:
                            continue
            
            # Add relevance score and add to results
            record["_relevance_score"] = score
            results.append(record)
            
            if len(results) >= query.max_results:
                break
        
        return results
    
    def _determine_mode(
        self,
        lexical: List[LexicalMatch],
        semantic: List[SemanticMatch],
    ) -> str:
        """Determine retrieval mode."""
        has_lex = len(lexical) > 0
        has_sem = len(semantic) > 0
        
        if has_lex and has_sem:
            return "HYBRID"
        elif has_sem:
            return "SEMANTIC"
        elif has_lex:
            return "LEXICAL"
        else:
            return "DEGRADED"


# Global instance
_search_engine: Optional[MemorySearchEngine] = None
_search_lock = __import__("threading").Lock()


def get_search_engine() -> MemorySearchEngine:
    global _search_engine
    with _search_lock:
        if _search_engine is None:
            _search_engine = MemorySearchEngine()
        return _search_engine


def reset_search_engine() -> None:
    global _search_engine
    with _search_lock:
        _search_engine = None