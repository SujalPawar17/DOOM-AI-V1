"""
DOOM V16.0 — Cross-Session Synthesis Engine.

Generates coherent summaries and insights across multiple sessions.
Integrates with proactive engine and V15 memory systems.
"""

from __future__ import annotations

import hashlib
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from core.v15.models import (
    PersonalGoal, PersonalProject, PersonalTask, PersonalDate, PersonalDecision, ProactiveInsight,
    EvidenceSource, ItemStatus, InsightType, InsightCategory, InsightSeverity, InsightStatus, _now
)
from core.v15.store import personal_store as v15_store
from core.v15.proactive import get_proactive_engine
from core.v16.models import (
    CrossSessionSynthesis, SynthesisResult, SynthesisScope, _now
)
from core.v16.store import get_v16_store
from core.v16.models import (
    CrossSessionSynthesis, SynthesisResult, SynthesisScope, _now
)
from core.v16.store import get_v16_store
from core.v15.proactive import get_proactive_engine


class SynthesisEngine:
    """
    Cross-Session Synthesis Engine.
    
    Synthesizes memories across sessions into coherent summaries.
    
    Capabilities:
    - Daily synthesis (what happened today)
    - Weekly synthesis (weekly review)
    - Project synthesis (project retrospectives)
    - Goal synthesis (goal progress reviews)
    - Custom time-window synthesis
    
    Uses local LLM for synthesis; falls back to deterministic extraction.
    """
    
    def __init__(self, store=None) -> None:
        self.store = store or get_v16_store()
        self._lock = __import__("threading").RLock()
    
    # ========================================================================
    # Public API
    # ========================================================================
    
    def generate_synthesis(
        self,
        owner_id: str,
        scope: str = "DAILY",
        window_start: Optional[float] = None,
        window_end: Optional[float] = None,
        source_session_ids: Optional[List[str]] = None,
        source_memory_ids: Optional[List[str]] = None,
    ) -> SynthesisResult:
        """
        Generate a cross-session synthesis for the given scope and time window.
        
        Args:
            owner_id: Owner identifier
            scope: DAILY, WEEKLY, PROJECT, GOAL, or CUSTOM
            window_start: Start timestamp (defaults to scope-appropriate)
            window_end: End timestamp (defaults to now)
            source_session_ids: Optional explicit session IDs
            source_memory_ids: Optional explicit memory IDs
            
        Returns SynthesisResult with synthesized content.
        """
        now = time.time()
        
        # Determine window
        if window_start is None:
            if scope == "DAILY":
                window_start = time.time() - 86400
            elif scope == "WEEKLY":
                window_start = time.time() - 7 * 86400
            elif scope == "PROJECT":
                window_start = time.time() - 30 * 86400
            else:
                window_start = time.time() - 86400
        
        if window_end is None:
            window_end = time.time()
        
        # Collect memories in window
        if source_memory_ids:
            memories = self._load_memories_by_ids(owner_id, source_memory_ids)
        elif source_session_ids:
            memories = self._load_memories_by_sessions(owner_id, source_session_ids)
        else:
            memories = self._collect_memories_in_window(owner_id, window_start, window_end)
        
        if not memories:
            return SynthesisResult(
                success=False,
                error="No memories found in specified window"
            )
        
        # Generate synthesis
        synthesis_content = self._synthesize_memories(memories, scope)
        
        if not synthesis_content or synthesis_content.strip() == "":
            return SynthesisResult(
                success=False,
                error="Synthesis produced empty content"
            )
        
        # Create synthesis record
        synthesis_id = f"syn_{uuid.uuid4().hex[:12]}"
        synthesis = CrossSessionSynthesis(
            synthesis_id=f"syn_{uuid.uuid4().hex[:12]}",
            owner_id=owner_id,
            scope=scope,
            window_start=window_start,
            window_end=window_end,
            source_session_ids=source_session_ids or [],
            source_memory_ids=[m.get("memory_id", "") for m in memories],
            title=f"{scope.capitalize()} Synthesis",
            content=synthesis_content,
            summary=synthesis_content[:500] + "..." if len(synthesis_content) > 500 else synthesis_content,
            confidence=0.7,
            key_insights=[],
            action_items=[],
            decisions=[],
            open_questions=[],
            patterns_detected=[],
        )
        
        # Extract structured elements from synthesis
        self._extract_structured_elements(synthesis, synthesis_content)
        
        # Persist
        sid = self.store.set_cross_session_synthesis(owner_id, synthesis.to_memory_record().to_dict())
        
        return SynthesisResult(
            success=True,
            synthesis_id=sid,
            title=synthesis.title,
            content=synthesis.content,
            summary=synthesis.summary,
            confidence=synthesis.confidence,
            key_insights=synthesis.key_insights,
            action_items=synthesis.action_items,
            decisions=synthesis.decisions,
            open_questions=synthesis.open_questions,
            patterns_detected=synthesis.patterns_detected,
        )
    
    def get_synthesis(self, owner_id: str, synthesis_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve a synthesis by ID."""
        return self.store.get_cross_session_synthesis(owner_id, synthesis_id)
    
    def list_syntheses(
        self,
        owner_id: str,
        scope: Optional[str] = None,
        limit: int = 30,
    ) -> List[Dict[str, Any]]:
        """List syntheses for an owner."""
        return self.store.list_cross_session_syntheses(owner_id, limit=limit)
    
    def get_recent_syntheses(
        self,
        owner_id: str,
        days: int = 7,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        """Get syntheses from the last N days."""
        cutoff = time.time() - (days * 86400)
        syntheses = self.list_syntheses(owner_id, limit=limit)
        return [s for s in syntheses if s.get("created_at", 0) >= cutoff]
    
    # ========================================================================
    # Private Methods
    # ========================================================================
    
    def _collect_memories_in_window(
        self,
        owner_id: str,
        window_start: float,
        window_end: float,
    ) -> List[Dict[str, Any]]:
        """Collect all memories for owner within time window."""
        memories = []
        
        # Get memories from V16 store
        store = get_v16_store()
        
        # Consolidated memories
        for mem in store.list_consolidated_memories(owner_id, limit=200):
            created = mem.get("created_at", 0)
            if window_start <= created <= window_end:
                mem["_v16_kind"] = "consolidated_memories"
                memories.append(mem)
        
        # Entity resolutions
        for mem in store.list_entity_resolutions(owner_id, limit=100):
            created = mem.get("resolved_at", 0) or mem.get("created_at", 0)
            if window_start <= created <= window_end:
                mem["_v16_kind"] = "entity_resolutions"
                memories.append(mem)
        
        # Syntheses
        for mem in store.list_cross_session_syntheses(owner_id, limit=50):
            created = mem.get("created_at", 0)
            if window_start <= created <= window_end:
                mem["_v16_kind"] = "cross_session_syntheses"
                memories.append(mem)
        
        # Lessons learned
        for mem in store.list_lessons_learned(owner_id, limit=100):
            created = mem.get("created_at", 0)
            if window_start <= created <= window_end:
                mem["_v16_kind"] = "lessons_learned"
                memories.append(mem)
        
        # Technical knowledge
        for mem in store.list_technical_knowledge(owner_id, limit=100):
            created = mem.get("created_at", 0)
            if window_start <= created <= window_end:
                mem["_v16_kind"] = "technical_knowledge"
                memories.append(mem)
        
        # Skills
        for mem in store.list_skills(owner_id, limit=100):
            created = mem.get("created_at", 0)
            if window_start <= created <= window_end:
                mem["_v16_kind"] = "skills"
                memories.append(mem)
        
        # Preferences
        for mem in store.list_preferences(owner_id, limit=100):
            created = mem.get("created_at", 0)
            if window_start <= created <= window_end:
                mem["_v16_kind"] = "preferences"
                memories.append(mem)
        
        # Also include V15 entities created in window
        from core.v15.store import personal_store as v15_store
        v15_kinds = ("goals", "projects", "tasks", "decisions", "dates", "insights")
        for kind in v15_kinds:
            v15_store._ensure_loaded(kind)
            with v15_store._lock:
                owner_bucket = v15_store._cache.get(kind, {}).get(owner_id, {})
                for mem_id, mem in owner_bucket.items():
                    created = mem.get("created_at", 0)
                    if window_start <= created <= window_end:
                        mem_with_kind = dict(mem)
                        mem_with_kind["_v16_kind"] = kind
                        memories.append(mem_with_kind)
        
        return memories
    
    def _load_memories_by_ids(self, owner_id: str, memory_ids: List[str]) -> List[Dict]:
        """Load specific memories by IDs."""
        memories = []
        for mid in memory_ids:
            mem = self.store.get_memory(owner_id, mid)
            if mem:
                memories.append(mem)
        return memories
    
    def _load_memories_by_sessions(self, owner_id: str, session_ids: List[str]) -> List[Dict]:
        """Load memories associated with session IDs."""
        # This would require session tracking - for now return empty
        # In a full implementation, this would query session->memory mapping
        return []
    
    def _synthesize_memories(self, memories: List[Dict], scope: str) -> str:
        """Synthesize memories into coherent narrative."""
        if not memories:
            return "No memories to synthesize."
        
        # Build context for LLM
        context_parts = []
        for m in memories[:30]:  # Limit to avoid token limits
            title = m.get("title", "Untitled")
            content = m.get("content", "")[:300]
            mem_type = m.get("_v16_kind", m.get("memory_type", "unknown"))
            context_parts.append(f"[{mem_type}] {title}: {content}")
        
        # Build scope-specific prompt
        scope_prompts = {
            "DAILY": "Summarize today's activities, decisions, and progress.",
            "WEEKLY": "Provide a weekly retrospective: accomplishments, blockers, patterns, and next week's focus.",
            "PROJECT": "Summarize project progress, decisions, blockers, and trajectory.",
            "GOAL": "Review goal progress, obstacles, and trajectory.",
            "CUSTOM": "Synthesize the provided memories into a coherent narrative.",
        }
        
        scope_instruction = scope_prompts.get(scope, scope_prompts["CUSTOM"])
        
        prompt = f"""You are DOOM's synthesis engine. {scope_instruction}

Memories to synthesize ({len(context_parts)} items):
{chr(10).join(context_parts[:50])}

Provide:
1. A concise executive summary (3-5 sentences)
2. Key insights (bullet points, evidence-based)
3. Action items (if any)
4. Decisions made (if any)
5. Open questions (if any)
6. Patterns detected (if any)

Be concise, evidence-based, and cite specific memories. Do not invent information.
If information is missing, state what's unknown.
"""
        
        try:
            from core.v15.intelligence import _ollama_generate
            result = _ollama_generate(prompt, temperature=0.3, timeout_sec=60)
            return result if result else self._fallback_synthesis(memories, scope)
        except Exception as e:
            print(f"[Synthesis Engine] LLM synthesis failed: {e}")
            return self._fallback_synthesis(memories, scope)
    
    def _fallback_synthesis(self, memories: List[Dict], scope: str) -> str:
        """Deterministic fallback when LLM unavailable."""
        lines = [f"# {scope.capitalize()} Synthesis ({len(memories)} memories)\n"]
        
        # Group by type
        by_type: Dict[str, List[Dict]] = {}
        for m in memories:
            t = m.get("_v16_kind", m.get("memory_type", "unknown"))
            t = t if t else "unknown"
            if t not in by_type:
                by_type[t] = []
            by_type[t].append(m)
        
        for mem_type, items in by_type.items():
            lines.append(f"\n## {mem_type.title()} ({len(items)})")
            for item in items[:10]:
                title = item.get("title", "Untitled")
                content = item.get("content", "")[:200]
                lines.append(f"  • {title}: {content}")
        
        return "\n".join(lines)
    
    def _extract_structured_elements(self, synthesis: CrossSessionSynthesis, content: str) -> None:
        """Extract structured elements from synthesis text."""
        lines = content.split("\n")
        current_section = None
        
        for line in lines:
            line = line.strip()
            if not line:
                continue
            
            # Detect sections
            lower = line.lower()
            if any(kw in lower for kw in ["key insight", "insight:", "insights"]):
                current_section = "insights"
                continue
            elif any(kw in lower for kw in ["action item", "action:", "recommend", "should do", "todo"]):
                current_section = "actions"
                continue
            elif any(kw in lower for kw in ["decision", "decided", "decided to"]):
                current_section = "decisions"
                continue
            elif any(kw in lower for kw in ["question", "unknown", "unclear", "?"]):
                current_section = "questions"
                continue
            elif any(kw in lower for kw in ["pattern", "trend", "recurring", "always", "often"]):
                current_section = "patterns"
                continue
            
            # Extract content
            if line.startswith(("- ", "• ", "* ", "1.", "2.", "3.")):
                clean = line.lstrip("-•*0123456789. ").strip()
                if current_section == "insights":
                    synthesis.key_insights.append(clean)
                elif current_section == "actions":
                    synthesis.action_items.append(clean)
                elif current_section == "decisions":
                    synthesis.decisions.append(clean)
                elif current_section == "questions":
                    synthesis.open_questions.append(clean)
                elif current_section == "patterns":
                    synthesis.patterns_detected.append(clean)
    
    def _generate_daily_synthesis(self, owner_id: str) -> SynthesisResult:
        """Generate daily synthesis (convenience method)."""
        return self.generate_synthesis(owner_id, scope="DAILY")
    
    def _generate_weekly_synthesis(self, owner_id: str) -> SynthesisResult:
        """Generate weekly synthesis (convenience method)."""
        return self.generate_synthesis(owner_id, scope="WEEKLY")
    
    def generate_project_synthesis(
        self,
        owner_id: str,
        project_id: str,
        window_days: int = 30,
    ) -> SynthesisResult:
        """Generate project-specific synthesis."""
        store = get_v16_store()
        project = store.get_project(owner_id, project_id)
        
        if not project:
            return SynthesisResult(success=False, error=f"Project {project_id} not found")
        
        # Collect project-related memories
        memories = []
        # ... would collect project-related memories
        
        return self.generate_synthesis(
            owner_id,
            scope="PROJECT",
            source_memory_ids=[m.get("memory_id") for m in memories],
        )
    
    def generate_goal_synthesis(
        self,
        owner_id: str,
        goal_id: str,
    ) -> SynthesisResult:
        """Generate goal-specific synthesis."""
        store = get_v16_store()
        goal = store.get_goal(owner_id, goal_id)
        
        if not goal:
            return SynthesisResult(success=False, error=f"Goal {goal_id} not found")
        
        return self.generate_synthesis(
            owner_id,
            scope="GOAL",
            source_memory_ids=[goal_id],
        )
    
    def get_synthesis_history(
        self,
        owner_id: str,
        scope: Optional[str] = None,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        """Get synthesis history."""
        return self.list_syntheses(owner_id, scope=scope, limit=limit)
    
    def compare_syntheses(
        self,
        owner_id: str,
        synthesis_id_1: str,
        synthesis_id_2: str,
    ) -> Dict[str, Any]:
        """Compare two syntheses."""
        s1 = self.get_synthesis(owner_id, synthesis_id_1)
        s2 = self.get_synthesis(owner_id, synthesis_id_2)
        
        if not s1 or not s2:
            return {"error": "One or both syntheses not found"}
        
        # Simple comparison
        return {
            "synthesis_1": {"id": synthesis_id_1, "title": s1.get("title"), "confidence": s1.get("confidence")},
            "synthesis_2": {"id": synthesis_id_2, "title": s2.get("title"), "confidence": s2.get("confidence")},
            "content_overlap": self._compute_content_overlap(s1.get("content", ""), s2.get("content", "")),
            "source_overlap": len(set(s1.get("source_memory_ids", [])) & set(s2.get("source_memory_ids", []))),
        }
    
    def _compute_content_overlap(self, text1: str, text2: str) -> float:
        """Compute Jaccard similarity between two texts."""
        words1 = set(text1.lower().split())
        words2 = set(text2.lower().split())
        if not words1 or not words2:
            return 0.0
        return len(words1 & words2) / len(words1 | words2)


# Global instance
_synthesis_engine: Optional[SynthesisEngine] = None
_synthesis_lock = __import__("threading").Lock()


def get_synthesis_engine() -> SynthesisEngine:
    global _synthesis_engine
    with _synthesis_lock:
        if _synthesis_engine is None:
            _synthesis_engine = SynthesisEngine()
        return _synthesis_engine


def reset_synthesis_engine() -> None:
    global _synthesis_engine
    with _synthesis_lock:
        _synthesis_engine = None