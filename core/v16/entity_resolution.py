"""
DOOM V16.0 — Entity Resolution Engine.

Resolves duplicate and related entities across the memory system.
Integrates with existing V5.1 relationship engine.
"""

from __future__ import annotations

import hashlib
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple, Set

from core.v16.models import (
    MemoryRecord, EntityResolution, EntityResolutionResult, EntityResolutionStatus,
    EntityRelationshipType, _new_v16_id, _now
)
from core.v16.store import get_v16_store, get_v16_postgres_backend
from core.v15.models import ProactiveInsight
from core.v15.store import personal_store as v15_store


class EntityResolutionEngine:
    """
    Entity Resolution Engine.
    
    Identifies and resolves duplicate/related entities across the memory system.
    
    Capabilities:
    - Detect duplicate entities (same real-world entity, multiple records)
    - Identify relationships between entities (part-of, depends-on, etc.)
    - Merge duplicate entities with evidence preservation
    - Maintain canonical entity registry
    - Track resolution provenance
    
    Never auto-merges without sufficient evidence.
    All resolutions are auditable and reversible.
    """
    
    def __init__(self, store=None) -> None:
        self.store = store or get_v16_store()
        self._pg = get_v16_postgres_backend()
        self._lock = __import__("threading").RLock()
    
    # ========================================================================
    # Public API
    # ========================================================================
    
    def resolve_entities(
        self,
        owner_id: str,
        memory_ids: List[str],
        similarity_threshold: float = 0.85,
        min_confidence: float = 0.7,
    ) -> EntityResolutionResult:
        """
        Resolve potential duplicates among the given memory IDs.
        
        Returns EntityResolutionResult with resolution details.
        """
        if len(memory_ids) < 2:
            return EntityResolutionResult(
                success=False,
                error="Need at least 2 memory IDs to resolve"
            )
        
        # Load all memories
        memories = []
        for mid in memory_ids:
            mem = self.store.get_memory(owner_id, mid)
            if mem:
                memories.append(mem)
        
        if len(memories) < 2:
            return EntityResolutionResult(
                success=False,
                error="Could not load sufficient memories"
            )
        
        # Cluster similar memories
        clusters = self._cluster_memories(memories, similarity_threshold)
        
        resolution_ids = []
        all_merged = []
        all_relationships = []
        
        for cluster in clusters:
            if len(cluster) <= 1:
                continue
            
            # Resolve cluster into canonical entity
            resolution = self._resolve_cluster(owner_id, cluster, min_confidence)
            if resolution.success:
                resolution_ids.append(resolution.resolution_id)
                all_merged.extend(resolution.merged_memory_ids)
                all_relationships.extend(resolution.relationships)
        
        return EntityResolutionResult(
            success=True,
            resolution_id=resolution_ids[0] if resolution_ids else None,
            canonical_entity_id=resolution_ids[0] if resolution_ids else None,
            merged_memory_ids=all_merged,
            resolution_confidence=0.85 if resolution_ids else 0.0,
            relationships=all_relationships,
        )
    
    def find_duplicates(
        self,
        owner_id: str,
        memory_type: Optional[str] = None,
        similarity_threshold: float = 0.85,
        limit: int = 100,
    ) -> List[List[str]]:
        """
        Find potential duplicate groups across all memories.
        
        Returns list of duplicate groups (each group is list of memory_ids).
        """
        # Get all memories of specified type
        memories = self._get_all_memories(owner_id, memory_type, limit=1000)
        
        # Cluster by similarity
        clusters = self._cluster_memories_by_content(memories, similarity_threshold)
        
        # Return only clusters with > 1 member
        duplicate_groups = [cluster for cluster in clusters if len(cluster) > 1]
        
        return duplicate_groups[:limit]
    
    def suggest_merges(
        self,
        owner_id: str,
        memory_id: str,
        top_k: int = 5,
        similarity_threshold: float = 0.8,
    ) -> List[Dict[str, Any]]:
        """
        Find potential merge candidates for a given memory.
        
        Returns list of candidate merges with similarity scores.
        """
        target = self.store.get_memory(owner_id, memory_id)
        if not target:
            return []
        
        # Find similar memories
        candidates = self._find_similar(owner_id, target, similarity_threshold)
        
        # Sort by similarity and return top_k
        candidates.sort(key=lambda x: x["similarity"], reverse=True)
        
        return candidates[:top_k]
    
    def merge_entities(
        self,
        owner_id: str,
        canonical_id: str,
        alias_ids: List[str],
        resolution_confidence: float = 0.9,
        resolution_evidence: str = "Manual merge",
    ) -> EntityResolutionResult:
        """
        Explicitly merge entities: designate one as canonical, others as aliases.
        
        This is an explicit user action, not automatic.
        """
        canonical = self.store.get_memory(owner_id, canonical_id)
        if not canonical:
            return EntityResolutionResult(success=False, error="Canonical memory not found")
        
        aliases = []
        for aid in alias_ids:
            alias = self.store.get_memory(owner_id, aid)
            if alias:
                alias["_v16_alias_of"] = canonical["memory_id"]
                aliases.append(alias)
        
        if not aliases:
            return EntityResolutionResult(success=False, error="No valid aliases to merge")
        
        # Create resolution record
        resolution_id = f"er_{uuid.uuid4().hex[:12]}"
        resolution = EntityResolution(
            resolution_id=f"er_{uuid.uuid4().hex[:12]}",
            owner_id=owner_id,
            canonical_entity_id=canonical["memory_id"],
            entity_type=canonical.get("_v16_kind", "SEMANTIC"),
            canonical_title=canonical.get("title", ""),
            canonical_content=canonical.get("content", ""),
            alias_ids=[a["memory_id"] for a in aliases],
            alias_titles=[a.get("title", "") for a in aliases],
            resolution_status="CONFIRMED",
            resolution_confidence=resolution_confidence,
            resolution_evidence=resolution_evidence,
            source_memory_ids=[canonical["memory_id"]] + alias_ids,
        )
        
        resolution_id = self.store.set_entity_resolution(owner_id, resolution.to_memory_record().to_dict())
        
        # Mark aliases as superseded
        for aid in alias_ids:
            self.store.update_memory(owner_id, aid, {
                "status": "SUPERSEDED",
                "superseded_by": canonical["memory_id"],
            })
        
        # Update canonical to reference aliases
        self.store.update_memory(owner_id, canonical_id, {
            "supersedes": alias_ids,
            "canonical_entity_id": canonical["memory_id"],
        })
        
        return EntityResolutionResult(
            success=True,
            resolution_id=resolution_id,
            canonical_entity_id=canonical["memory_id"],
            merged_memory_ids=alias_ids,
            resolution_confidence=resolution_confidence,
        )
    
    def get_relationships(
        self,
        owner_id: str,
        entity_id: str,
        relationship_types: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Get all relationships for an entity."""
        if not self._pg.is_enabled():
            return []
        
        pg = get_v16_postgres_backend()
        if not pg.is_enabled():
            return []
        
        conn = pg._get_conn()
        if not conn:
            return []
        
        try:
            cur = conn.cursor()
            type_filter = ""
            params = [owner_id, entity_id, entity_id]
            
            if relationship_types:
                placeholders = ",".join(["%s"] * len(relationship_types))
                type_filter = f"AND relationship_type IN ({','.join(['%s'] * len(relationship_types))})"
                params = [owner_id, entity_id, entity_id] + relationship_types
            
            cur.execute(f"""
                SELECT * FROM v16_entity_relationships
                WHERE owner_id = %s AND (source_entity_id = %s OR target_entity_id = %s)
                {type_filter}
                ORDER BY created_at DESC
            """, params)
            
            rows = cur.fetchall()
            cols = [desc[0] for desc in cur.description]
            cur.close()
            
            return [dict(zip(cols, row)) for row in rows]
        except Exception as e:
            print(f"[Entity Resolution] Get relationships error: {e}")
            return []
        finally:
            self._put_conn(conn)
    
    def add_relationship(
        self,
        owner_id: str,
        source_entity_id: str,
        target_entity_id: str,
        relationship_type: str,
        confidence: float = 0.5,
        evidence: str = "",
    ) -> bool:
        """Add a relationship between two entities."""
        if not self._pg.is_enabled():
            return False
        
        pg = get_v16_postgres_backend()
        if not pg.is_enabled():
            return False
        
        conn = pg._get_conn()
        if not conn:
            return False
        
        try:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO v16_entity_relationships (
                    relationship_id, owner_id, source_entity_id, target_entity_id,
                    relationship_type, confidence, evidence, created_at, created_by
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (relationship_id) DO UPDATE SET
                    confidence = EXCLUDED.confidence,
                    evidence = EXCLUDED.evidence
            """, (
                f"rel_{uuid.uuid4().hex[:12]}", owner_id, source_entity_id, target_entity_id,
                relationship_type, confidence, evidence, time.time(), "ENTITY_RESOLUTION_ENGINE"
            ))
            conn.commit()
            cur.close()
            return True
        except Exception as e:
            conn.rollback()
            print(f"[Entity Resolution] Add relationship error: {e}")
            return False
        finally:
            self._put_conn(conn)
    
    # ========================================================================
    # Internal Methods
    # ========================================================================
    
    def _get_all_memories(
        self,
        owner_id: str,
        memory_type: Optional[str] = None,
        limit: int = 1000,
    ) -> List[Dict[str, Any]]:
        """Get all memories for an owner, optionally filtered by type."""
        memories = []
        
        kinds = ["consolidated_memories", "entity_resolutions", "cross_session_syntheses",
                 "lessons_learned", "technical_knowledge", "skills", "preferences",
                 "execution_plans", "execution_records", "execution_events",
                 "daily_briefings", "weekly_briefings", "insights",
                 "goals", "projects", "tasks", "decisions", "dates"]
        
        if memory_type:
            # Filter kinds by memory_type
            type_map = {
                "PROFILE": "profile",
                "GOAL": "goals",
                "PROJECT": "projects",
                "TASK": "tasks",
                "DECISION": "decisions",
                "DATE": "dates",
                "INSIGHT": "insights",
                "EXECUTION_PLAN": "execution_plans",
                "EXECUTION_RECORD": "execution_records",
                "EXECUTION_EVENT": "execution_events",
                "DAILY_BRIEFING": "daily_briefings",
                "WEEKLY_BRIEFING": "weekly_briefings",
                "CONSOLIDATED_MEMORY": "consolidated_memories",
                "ENTITY_RESOLUTION": "entity_resolutions",
                "CROSS_SESSION_SYNTHESIS": "cross_session_syntheses",
                "LESSON_LEARNED": "lessons_learned",
                "TECHNICAL_KNOWLEDGE": "technical_knowledge",
                "SKILL": "skills",
                "PREFERENCE": "preferences",
            }
            kinds = [type_map.get(memory_type, "consolidated_memories")]
        
        for kind in kinds:
            self.store._ensure_loaded_v16(kind)
            with self.store._lock:
                owner_memories = self.store._cache.get(kind, {}).get(owner_id, {})
                for mem in owner_memories.values():
                    mem["_v16_kind"] = kind
                    memories.append(mem)
                    if len(memories) >= limit:
                        break
            if len(memories) >= limit:
                break
        
        return memories[:limit]
    
    def _cluster_memories(
        self,
        memories: List[Dict[str, Any]],
        similarity_threshold: float,
    ) -> List[List[Dict[str, Any]]]:
        """Cluster memories by content similarity."""
        clusters = []
        used = set()
        
        for i, mem in enumerate(memories):
            mid = mem.get("memory_id")
            if mid in used:
                continue
            
            cluster = [mem]
            used.add(mem["memory_id"])
            
            for j, other in enumerate(memories[i+1:], i+1):
                oid = other.get("memory_id")
                if oid in used:
                    continue
                
                sim = self._compute_similarity(mem, other)
                if sim >= similarity_threshold:
                    cluster.append(other)
                    used.add(other["memory_id"])
            
            clusters.append(cluster)
        
        return clusters
    
    def _cluster_memories_by_content(
        self,
        memories: List[Dict[str, Any]],
        similarity_threshold: float,
    ) -> List[List[str]]:
        """Cluster memories and return lists of memory_ids."""
        clusters = self._cluster_memories(memories, similarity_threshold)
        return [[m["memory_id"] for m in cluster] for cluster in clusters if len(cluster) > 1]
    
    def _resolve_cluster(
        self,
        owner_id: str,
        cluster: List[Dict[str, Any]],
        min_confidence: float,
    ) -> EntityResolutionResult:
        """Resolve a cluster of similar memories into a canonical entity."""
        if len(cluster) <= 1:
            return EntityResolutionResult(success=False, error="Cluster too small")
        
        # Select canonical (highest confidence, most recent, most complete)
        canonical = max(cluster, key=lambda m: (
            m.get("confidence", 0),
            m.get("updated_at", 0),
            len(m.get("content", "")),
        ))
        
        aliases = [m for m in cluster if m["memory_id"] != canonical["memory_id"]]
        
        # Build relationships
        relationships = []
        for alias in cluster:
            if alias["memory_id"] != canonical["memory_id"]:
                relationships.append({
                    "entity_id": alias["memory_id"],
                    "relationship_type": "DUPLICATE_OF",
                    "confidence": 0.9,
                })
        
        # Create resolution
        resolution_id = f"er_{uuid.uuid4().hex[:12]}"
        resolution = EntityResolution(
            resolution_id=f"er_{uuid.uuid4().hex[:12]}",
            owner_id=owner_id,
            canonical_entity_id=canonical["memory_id"],
            entity_type=canonical.get("_v16_kind", "SEMANTIC"),
            canonical_title=canonical.get("title", ""),
            canonical_content=canonical.get("content", ""),
            alias_ids=[a["memory_id"] for a in aliases],
            alias_titles=[a.get("title", "") for a in aliases],
            resolution_status="CANDIDATE",
            resolution_confidence=min(0.95, max(c.get("confidence", 0.5) for c in cluster)),
            resolution_evidence=f"Clustered {len(cluster)} similar memories",
            source_memory_ids=[m["memory_id"] for m in cluster],
        )
        
        resolution_id = self.store.set_entity_resolution(owner_id, resolution.to_memory_record().to_dict())
        
        return EntityResolutionResult(
            success=True,
            resolution_id=resolution_id,
            canonical_entity_id=canonical["memory_id"],
            merged_memory_ids=[a["memory_id"] for a in aliases],
            resolution_confidence=resolution.resolution_confidence,
            relationships=relationships,
        )
    
    def _find_similar(
        self,
        owner_id: str,
        target: Dict[str, Any],
        similarity_threshold: float,
    ) -> List[Dict[str, Any]]:
        """Find memories similar to target."""
        candidates = []
        
        # Search in same type
        kind = target.get("_v16_kind", "consolidated_memories")
        memories = self._get_all_memories(target["owner_id"], limit=500)
        
        for mem in memories:
            if mem["memory_id"] == target["memory_id"]:
                continue
            
            sim = self._compute_similarity(target, mem)
            if sim >= similarity_threshold:
                candidates.append({
                    "memory_id": mem["memory_id"],
                    "title": mem.get("title", ""),
                    "similarity": sim,
                    "kind": mem.get("_v16_kind", ""),
                })
        
        return sorted(candidates, key=lambda x: x["similarity"], reverse=True)
    
    def _compute_similarity(self, mem1: Dict[str, Any], mem2: Dict[str, Any]) -> float:
        """Compute similarity between two memories."""
        # Use title + content for comparison
        text1 = f"{mem1.get('title', '')} {mem1.get('content', '')}"
        text2 = f"{mem2.get('title', '')} {mem2.get('content', '')}"
        
        # Jaccard similarity on words
        words1 = set(text1.lower().split())
        words2 = set(text2.lower().split())
        
        if not words1 or not words2:
            return 0.0
        
        intersection = words1 & words2
        union = words1 | words2
        
        if not union:
            return 0.0
        
        jaccard = len(intersection) / len(union)
        
        # Also check title similarity
        title1 = mem1.get("title", "").lower()
        title2 = mem2.get("title", "").lower()
        title_sim = 1.0 if title1 == title2 else 0.0
        
        # Weighted combination
        return 0.7 * jaccard + 0.3 * title_sim
    
    def _compute_text_similarity(self, text1: str, text2: str) -> float:
        """Compute similarity between two texts."""
        words1 = set(text1.lower().split())
        words2 = set(text2.lower().split())
        
        if not words1 or not words2:
            return 0.0
        
        intersection = words1 & words2
        union = words1 | words2
        
        return len(intersection) / len(union) if union else 0.0
    
    def _put_conn(self, conn) -> None:
        pg = get_v16_postgres_backend()
        if pg and pg._pool and conn:
            try:
                pg._pool.putconn(conn)
            except Exception:
                pass


# Global instance
_entity_resolution_engine: Optional[EntityResolutionEngine] = None
_entity_resolution_lock = __import__("threading").Lock()


def get_entity_resolution_engine() -> EntityResolutionEngine:
    global _entity_resolution_engine
    with _entity_resolution_lock:
        if _entity_resolution_engine is None:
            _entity_resolution_engine = EntityResolutionEngine()
        return _entity_resolution_engine


def reset_entity_resolution_engine() -> None:
    global _entity_resolution_engine
    with _entity_resolution_lock:
        _entity_resolution_engine = None