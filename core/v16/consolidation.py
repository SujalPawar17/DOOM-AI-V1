"""
DOOM V16.0 — Memory Consolidation Engine.

Converts raw information into durable, synthesized long-term memories.
Integrates with V15 proactive engine, V15 store, and V16 store.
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
from core.v16.models import (
    MemoryRecord, ConsolidatedMemory, ConsolidationResult, ConsolidationSource, ConsolidationStatus,
    V16_CONSOLIDATION_MIN_CONFIDENCE, V16_CONSOLIDATION_MIN_SOURCES,
    V16_CONSOLIDATION_SIMILARITY_THRESHOLD, _new_v16_id, _now
)
from core.v16.store import get_v16_store
from core.v15.store import personal_store as v15_store
from core.v15.proactive import get_proactive_engine


class ConsolidationEngine:
    """
    Memory Consolidation Engine.
    
    Detects patterns across memories and synthesizes them into durable,
    high-confidence consolidated memories.
    
    Sources:
    - Proactive insights (deadlines, project health, goal health, etc.)
    - Execution outcomes (success/failure/partial)
    - Conversation patterns
    - Cross-session patterns
    - Explicit user statements
    
    Never auto-replaces authoritative facts without evidence.
    All consolidations are evidence-based and auditable.
    """
    
    def __init__(self, store=None) -> None:
        self.v16_store = store or get_v16_store()
        self.v15_store = v15_store
        self.proactive_engine = get_proactive_engine()
        self._lock = __import__("threading").RLock()
    
    # ========================================================================
    # Public API
    # ========================================================================
    
    def run_consolidation_cycle(self, owner_id: str) -> List[ConsolidationResult]:
        """Run a full consolidation cycle for an owner."""
        results = []
        
        # 1. Consolidate proactive insights into lessons learned
        results.extend(self._consolidate_insights_to_lessons(owner_id))
        
        # 2. Consolidate execution outcomes into technical knowledge
        results.extend(self._consolidate_execution_to_knowledge(owner_id))
        
        # 3. Consolidate cross-session patterns into preferences
        results.extend(self._consolidate_patterns_to_preferences(owner_id))
        
        # 4. Consolidate project/task patterns into skills
        results.extend(self._consolidate_tasks_to_skills(owner_id))
        
        # 5. Detect and consolidate contradictory information
        results.extend(self._detect_and_resolve_contradictions(owner_id))
        
        # 6. Consolidate cross-session patterns
        results.extend(self._consolidate_cross_session(owner_id))
        
        return results
    
    def consolidate_specific(
        self,
        owner_id: str,
        source_memory_ids: List[str],
        consolidation_source: str = "EXPLICIT_USER",
    ) -> ConsolidationResult:
        """Consolidate specific memories on demand."""
        # Load source memories
        store = get_v16_store()
        memories = []
        for mid in source_memory_ids:
            mem = self.store.get_memory(owner_id, mid)
            if mem:
                memories.append(mem)
        
        if len(memories) < 2:
            return ConsolidationResult(
                success=False,
                error="Need at least 2 source memories for consolidation"
            )
        
        # Generate consolidation
        return self._perform_consolidation(owner_id, memories, consolidation_source="EXPLICIT_USER")
    
    # ========================================================================
    # Consolidation Strategies
    # ========================================================================
    
    def _consolidate_insights_to_lessons(self, owner_id: str) -> List[ConsolidationResult]:
        """Convert validated proactive insights into lesson learned memories."""
        results = []
        
        # Get validated insights
        proactive = get_proactive_engine()
        insights = proactive.get_insights(owner_id, status_filter="VALIDATED", limit=100)
        
        # Group by category
        by_category: Dict[str, List[ProactiveInsight]] = {}
        for ins in insights:
            cat = ins.category or "UNCATEGORIZED"
            by_category.setdefault(cat, []).append(ins)
        
        for category, insights_list in by_category.items():
            if len(insights_list) < 2:
                continue
            
            # Check if we already have a lesson for this pattern
            existing = self._find_existing_lesson(owner_id, category, insights_list)
            if existing:
                # Update existing lesson with new evidence
                result = self._update_lesson(owner_id, existing, insights_list)
                if result.success:
                    results.append(result)
            else:
                # Create new lesson
                result = self._create_lesson_from_insights(owner_id, category, insights_list)
                if result.success:
                    results.append(result)
        
        return results
    
    def _consolidate_execution_to_knowledge(self, owner_id: str) -> List[ConsolidationResult]:
        """Extract technical knowledge from execution records."""
        results = []
        
        # Get recent execution records from V15 store
        records = self.v15_store.list_execution_records(owner_id)
        records = records[:50]  # Limit to 50
        
        # Group by project/domain
        by_domain: Dict[str, List[Dict]] = {}
        for rec in records:
            domain = rec.get("category", "general")
            by_domain.setdefault(domain, []).append(rec)
        
        for domain, records_list in by_domain.items():
            if len(records_list) < 2:
                continue
            
            # Check for successful patterns
            successful = [r for r in records_list if r.get("status") == "COMPLETED" and r.get("verification") == "VERIFIED"]
            failed = [r for r in records_list if r.get("status") == "FAILED"]
            
            if successful and len(successful) >= 2:
                # Extract successful pattern
                result = self._create_technical_knowledge(
                    owner_id, domain, successful, "SUCCESS_PATTERN"
                )
                if result.success:
                    results.append(result)
            
            if failed and len(failed) >= 2:
                # Extract failure pattern (what NOT to do)
                result = self._create_technical_knowledge(
                    owner_id, domain, failed, "FAILURE_PATTERN"
                )
                if result.success:
                    results.append(result)
        
        return results
    
    def _consolidate_patterns_to_preferences(self, owner_id: str) -> List[ConsolidationResult]:
        """Detect repeated patterns and create preferences."""
        results = []
        
        # Analyze task/project patterns
        tasks = self.v15_store.list_tasks(owner_id)
        tasks = tasks[:200]
        projects = self.v15_store.list_projects(owner_id)
        projects = projects[:50]
        
        # Detect recurring patterns (e.g., "always creates tests before code")
        patterns = self._detect_behavioral_patterns(tasks, projects)
        
        for pattern in patterns:
            if pattern.get("confidence", 0) >= 0.7:
                # Check if preference exists
                existing = self._find_existing_preference(owner_id, pattern)
                if existing:
                    # Strengthen existing preference
                    result = self._update_preference(owner_id, existing, pattern)
                    if result.success:
                        results.append(result)
                else:
                    # Create new preference
                    result = self._create_preference(owner_id, pattern)
                    if result.success:
                        results.append(result)
        
        return results
    
    def _consolidate_tasks_to_skills(self, owner_id: str) -> List[ConsolidationResult]:
        """Extract skills from repeated task patterns."""
        results = []
        
        # Use V15 store for tasks
        tasks = self.v15_store.list_tasks(owner_id)
        tasks = tasks[:500]
        
        # Group by category/domain
        by_category: Dict[str, List[Dict]] = {}
        for task in tasks:
            if task.get("owner_confirmed"):
                cat = task.get("project_id", "general")
                # Try to infer category from task description
                cat = self._infer_skill_category(task)
                by_category.setdefault(cat, []).append(task)
        
        for category, tasks_list in by_category.items():
            if len(tasks_list) >= 3:
                # Check for skill progression
                verified_tasks = [t for t in tasks_list if t.get("status") == "COMPLETED" and t.get("owner_confirmed")]
                if len(verified_tasks) >= 3:
                    # Determine proficiency
                    proficiency = self._calculate_proficiency(verified_tasks)
                    
                    # Check if skill exists
                    existing = self._find_existing_skill(owner_id, category)
                    if existing:
                        # Upgrade proficiency if warranted
                        result = self._upgrade_skill(owner_id, existing, proficiency, verified_tasks)
                        if result.success:
                            results.append(result)
                    else:
                        # Create new skill
                        result = self._create_skill(owner_id, category, proficiency, verified_tasks)
                        if result.success:
                            results.append(result)
        
        return results
    
    def _detect_and_resolve_contradictions(self, owner_id: str) -> List[ConsolidationResult]:
        """Detect and flag contradictory information."""
        results = []
        
        # Check for contradictory decisions
        decisions = self.v15_store.list_decisions(owner_id)
        decisions = decisions[:100]
        contradictions = self._find_contradictory_decisions(decisions)
        
        for contradiction in contradictions:
            # Create a consolidated memory documenting the contradiction
            result = self._create_contradiction_record(owner_id, contradiction)
            if result.success:
                results.append(result)
        
        # Check for contradictory insights
        proactive = get_proactive_engine()
        insights = proactive.get_insights(owner_id)
        insights = insights[:100]
        insight_contradictions = self._find_contradictory_insights(insights)
        
        for contradiction in insight_contradictions:
            result = self._create_contradiction_record(owner_id, contradiction)
            if result.success:
                results.append(result)
        
        return results
    
    def _consolidate_cross_session(self, owner_id: str) -> List[ConsolidationResult]:
        """Consolidate patterns across sessions."""
        results = []
        
        # This would be triggered by the synthesis engine
        # For now, return empty - synthesis engine handles this
        return results
    
    # ========================================================================
    # Helper Methods
    # ========================================================================
    
    def _find_existing_lesson(self, owner_id: str, category: str, insights: List[ProactiveInsight]) -> Optional[Dict]:
        """Find existing lesson for this category/pattern."""
        lessons = self.v16_store.list_lessons_learned(owner_id, limit=100)
        
        # Match by tags or content similarity
        for lesson in lessons:
            lesson_cat = lesson.get("metadata", {}).get("category")
            if lesson_cat and lesson_cat.lower() == category.lower():
                return lesson
        
        return None
    
    def _update_lesson(self, owner_id: str, existing: Dict, insights: List[ProactiveInsight]) -> ConsolidationResult:
        """Update existing lesson with new evidence."""
        
        new_facts = existing.get("facts", [])
        new_inferences = existing.get("inferences", [])
        new_recommendations = existing.get("recommendations", [])
        
        for ins in insights:
            if ins.facts:
                new_facts.extend(ins.facts)
            if ins.inferences:
                new_inferences.extend(ins.inferences)
            if ins.recommendations:
                new_recommendations.extend(ins.recommendations)
        
        # Update confidence based on new evidence
        new_confidence = min(1.0, existing.get("confidence", 0.5) + 0.1 * len(insights))
        
        updates = {
            "facts": list(set(new_facts))[:10],
            "inferences": list(set(new_inferences))[:10],
            "recommendations": list(set(new_recommendations))[:10],
            "confidence": new_confidence,
            "evidence": f"Updated with {len(insights)} new insights",
            "updated_at": time.time(),
        }
        
        self.v16_store.update_lesson_learned(owner_id, existing["memory_id"], updates)
        
        return ConsolidationResult(
            success=True,
            consolidated_memory_id=existing["memory_id"],
            source_memory_ids=[ins.insight_id for ins in insights],
            consolidation_confidence=new_confidence,
        )
    
    def _create_lesson_from_insights(self, owner_id: str, category: str, insights: List[ProactiveInsight]) -> ConsolidationResult:
        """Create a new lesson learned from insights."""
        store = get_v16_store()
        
        # Aggregate facts, inferences, recommendations
        all_facts = []
        all_inferences = []
        all_recommendations = []
        
        for ins in insights:
            all_facts.extend(ins.facts)
            all_inferences.extend(ins.inferences)
            all_recommendations.extend(ins.recommendations)
        
        # Determine title and content
        category_title = category.replace("_", " ").title()
        title = f"Lesson: {category_title}"
        
        content_parts = [
            f"# {title}",
            f"**Category:** {category}",
            f"**Source:** {len(insights)} proactive insights",
            f"**Confidence:** {sum(i.confidence for i in insights) / len(insights):.0%}",
            "",
            "## Facts",
        ]
        for fact in set(all_facts):
            content_parts.append(f"- {fact}")
        
        content_parts.extend(["", "## Inferences"])
        for inf in set(all_inferences):
            content_parts.append(f"- {inf}")
        
        content_parts.extend(["", "## Recommendations"])
        for rec in set(all_recommendations):
            content_parts.append(f"- {rec}")
        
        content = "\n".join(content_parts)
        
        # Create lesson
        lesson_id = f"ll_{uuid.uuid4().hex[:12]}"
        lesson_data = {
            "memory_id": lesson_id,
            "owner_id": owner_id,
            "title": title,
            "content": content,
            "summary": f"Consolidated from {len(insights)} {category} insights",
            "source": "CONSOLIDATION_ENGINE",
            "confidence": sum(i.confidence for i in insights) / len(insights),
            "evidence": f"Derived from {len(insights)} insights of type {category}",
            "facts": list(set(all_facts))[:10],
            "inferences": list(set(all_inferences))[:10],
            "recommendations": list(set(all_recommendations))[:10],
            "tags": ["lesson", category.lower(), "consolidated"],
            "metadata": {
                "category": category,
                "source_insight_ids": [i.insight_id for i in insights],
                "source_insight_count": len(insights),
            },
        }
        
        self.v16_store.set_lesson_learned(owner_id, lesson_data)
        
        return ConsolidationResult(
            success=True,
            consolidated_memory_id=lesson_id,
            source_memory_ids=[i.insight_id for i in insights],
            consolidation_confidence=sum(i.confidence for i in insights) / len(insights),
        )
    
    def _create_technical_knowledge(
        self,
        owner_id: str,
        domain: str,
        records: List[Dict],
        pattern_type: str,
    ) -> ConsolidationResult:
        """Create technical knowledge from execution records."""
        store = get_v16_store()
        
        # Analyze records for patterns
        if pattern_type == "SUCCESS_PATTERN":
            title = f"Success Pattern: {domain}"
            content_parts = [
                f"# Success Pattern: {domain}",
                f"**Type:** SUCCESS_PATTERN",
                f"**Source:** {len(records)} verified executions",
                "",
                "## Pattern",
            ]
            # Extract common steps
            for rec in records:
                content_parts.append(f"- {rec.get('target', 'Action')}: {rec.get('description', 'Verified execution')}")
        else:  # FAILURE_PATTERN
            title = f"Failure Pattern: {domain}"
            content_parts = [
                f"# Failure Pattern: {domain}",
                f"**Type:** FAILURE_PATTERN",
                f"**Source:** {len(records)} failed executions",
                "",
                "## Pattern",
            ]
            for rec in records:
                content_parts.append(f"- {rec.get('target', 'Action')}: {rec.get('error', 'Failed')}")
        
        content = "\n".join(content_parts)
        
        knowledge_id = f"tk_{uuid.uuid4().hex[:12]}"
        knowledge_data = {
            "memory_id": f"tk_{uuid.uuid4().hex[:12]}",
            "owner_id": owner_id,
            "title": title,
            "content": content,
            "summary": f"{pattern_type} in {domain} from {len(records)} executions",
            "domain": domain,
            "difficulty": "intermediate",
            "prerequisites": [],
            "references": [r.get("execution_id", "") for r in records if r.get("execution_id")],
            "confidence": 0.7,
            "verified": True,
            "tags": ["technical_knowledge", pattern_type.lower(), domain],
            "metadata": {
                "pattern_type": pattern_type,
                "source_records": [r.get("record_id", "") for r in records],
            },
        }
        
        self.v16_store.set_technical_knowledge(owner_id, knowledge_data)
        
        return ConsolidationResult(
            success=True,
            consolidated_memory_id=knowledge_id,
            source_memory_ids=[r.get("record_id", "") for r in records],
            consolidation_confidence=0.7,
        )
    
    def _detect_behavioral_patterns(self, tasks: List[Dict], projects: List[Dict]) -> List[Dict]:
        """Detect recurring behavioral patterns."""
        patterns = []
        
        # Pattern: Always creates tests before code
        test_first_tasks = [t for t in tasks if "test" in t.get("description", "").lower() and "create" in t.get("description", "").lower()]
        if len(test_first_tasks) >= 3:
            patterns.append({
                "type": "TEST_FIRST",
                "title": "Writes tests before implementation",
                "confidence": min(0.9, 0.5 + 0.1 * len(test_first_tasks)),
                "evidence": f"{len(test_first_tasks)} tasks show test-first pattern",
                "recommendation": "Continue test-first approach",
            })
        
        # Pattern: Works in small increments
        small_tasks = [t for t in tasks if t.get("estimated_duration_minutes", 0) > 0 and t.get("estimated_duration_minutes", 0) <= 60]
        if len(small_tasks) >= 10:
            patterns.append({
                "type": "SMALL_INCREMENTS",
                "title": "Prefers small, incremental tasks",
                "confidence": 0.8,
                "evidence": f"{len(small_tasks)} tasks estimated at ≤60 minutes",
            })
        
        # Pattern: Prefers specific tools
        # Could analyze tool usage patterns
        
        return patterns
    
    def _find_existing_preference(self, owner_id: str, pattern: Dict) -> Optional[Dict]:
        """Find existing preference matching pattern."""
        prefs = self.v16_store.list_preferences(owner_id, limit=100)
        
        for pref in prefs:
            if pref.get("title", "").lower() == pattern["title"].lower():
                return pref
        return None
    
    def _update_preference(self, owner_id: str, existing: Dict, pattern: Dict) -> ConsolidationResult:
        """Strengthen existing preference with new evidence."""
        
        new_strength = min(1.0, existing.get("strength", 0.5) + 0.1)
        new_confidence = min(1.0, existing.get("confidence", 0.5) + 0.05)
        
        updates = {
            "strength": new_strength,
            "confidence": new_confidence,
            "evidence": f"{existing.get('evidence', '')}; {pattern['evidence']}",
            "updated_at": time.time(),
        }
        
        self.v16_store.update_preference(owner_id, existing["memory_id"], updates)
        
        return ConsolidationResult(
            success=True,
            consolidated_memory_id=existing["memory_id"],
            source_memory_ids=[],
            consolidation_confidence=new_confidence,
        )
    
    def _create_preference(self, owner_id: str, pattern: Dict) -> ConsolidationResult:
        """Create new preference from pattern."""
        store = get_v16_store()
        
        pref_id = f"pr_{uuid.uuid4().hex[:12]}"
        pref_data = {
            "memory_id": pref_id,
            "owner_id": owner_id,
            "title": pattern["title"],
            "content": pattern.get("recommendation", pattern["title"]),
            "summary": pattern.get("evidence", pattern["title"]),
            "category": "behavioral",
            "strength": pattern.get("confidence", 0.7),
            "explicit": False,
            "confidence": pattern.get("confidence", 0.7),
            "tags": ["preference", "behavioral", "inferred"],
            "metadata": {
                "pattern_type": pattern.get("type", "BEHAVIORAL"),
                "evidence": pattern.get("evidence", ""),
            },
        }
        
        self.v16_store.set_preference(owner_id, pref_data)
        
        return ConsolidationResult(
            success=True,
            consolidated_memory_id=pref_id,
            source_memory_ids=[],
            consolidation_confidence=pattern.get("confidence", 0.7),
        )
    
    def _infer_skill_category(self, task: Dict) -> str:
        """Infer skill category from task description."""
        desc = task.get("description", "").lower()
        
        if any(kw in desc for kw in ["test", "pytest", "unit test", "integration test"]):
            return "testing"
        if any(kw in desc for kw in ["git", "commit", "push", "pull", "merge", "branch"]):
            return "version_control"
        if any(kw in desc for kw in ["deploy", "deploy", "ci", "cd", "pipeline", "docker", "kubernetes"]):
            return "devops"
        if any(kw in desc for kw in ["api", "rest", "graphql", "endpoint", "route"]):
            return "api_design"
        if any(kw in desc for kw in ["database", "sql", "query", "migration", "schema"]):
            return "database"
        if any(kw in desc for kw in ["refactor", "cleanup", "lint", "format", "style"]):
            return "code_quality"
        if any(kw in desc for kw in ["debug", "fix", "bug", "issue", "error"]):
            return "debugging"
        
        return "general"
    
    def _calculate_proficiency(self, tasks: List[Dict]) -> str:
        """Calculate proficiency level from completed tasks."""
        count = len(tasks)
        if count >= 20:
            return "expert"
        elif count >= 10:
            return "advanced"
        elif count >= 5:
            return "intermediate"
        elif count >= 2:
            return "beginner"
        return "novice"
    
    def _find_existing_skill(self, owner_id: str, category: str) -> Optional[Dict]:
        skills = self.v16_store.list_skills(owner_id, category=category, limit=10)
        
        for skill in skills:
            if skill.get("category", "").lower() == category.lower():
                return skill
        return None
    
    def _upgrade_skill(self, owner_id: str, existing: Dict, proficiency: str, tasks: List[Dict]) -> ConsolidationResult:
        """Upgrade skill proficiency."""
        
        # Map proficiency to strength
        strength_map = {"novice": 0.2, "beginner": 0.4, "intermediate": 0.6, "advanced": 0.8, "expert": 1.0}
        new_strength = strength_map.get(proficiency, 0.5)
        
        updates = {
            "proficiency": proficiency,
            "strength": new_strength,
            "evidence": f"{existing.get('evidence', '')}; Upgraded based on {len(tasks)} verified tasks",
            "updated_at": time.time(),
        }
        
        self.v16_store.update_skill(owner_id, existing["memory_id"], updates)
        
        return ConsolidationResult(
            success=True,
            consolidated_memory_id=existing["memory_id"],
            source_memory_ids=[],
            consolidation_confidence=0.8,
        )
    
    def _create_skill(self, owner_id: str, category: str, proficiency: str, tasks: List[Dict]) -> ConsolidationResult:
        """Create a new skill from verified tasks."""
        
        strength_map = {"novice": 0.2, "beginner": 0.4, "intermediate": 0.6, "advanced": 0.8, "expert": 1.0}
        
        skill_id = f"sk_{uuid.uuid4().hex[:12]}"
        skill_data = {
            "memory_id": f"sk_{uuid.uuid4().hex[:12]}",
            "owner_id": owner_id,
            "title": f"Skill: {category.title()}",
            "content": f"Proficiency in {category} demonstrated through {len(tasks)} verified tasks",
            "summary": f"{proficiency.title()} level in {category}",
            "category": category,
            "proficiency": proficiency,
            "evidence": f"Based on {len(tasks)} completed tasks",
            "confidence": 0.7,
            "verified": False,
            "tags": ["skill", category, proficiency],
            "metadata": {
                "source_tasks": [t.get("task_id", "") for t in tasks[:10]],
            },
        }
        
        self.v16_store.set_skill(owner_id, skill_data)
        
        return ConsolidationResult(
            success=True,
            consolidated_memory_id=skill_data["memory_id"],
            source_memory_ids=[t.get("task_id", "") for t in tasks],
            consolidation_confidence=0.7,
        )
    
    def _find_contradictory_decisions(self, decisions: List[Dict]) -> List[Dict]:
        """Find pairs of decisions that contradict each other."""
        contradictions = []
        
        for i, d1 in enumerate(decisions):
            for d2 in decisions[i+1:]:
                if self._decisions_contradict(d1, d2):
                    contradictions.append({
                        "type": "DECISION_CONTRADICTION",
                        "decision_1": d1,
                        "decision_2": d2,
                        "reason": self._contradiction_reason(d1, d2),
                    })
        
        return contradictions
    
    def _decisions_contradict(self, d1: Dict, d2: Dict) -> bool:
        """Check if two decisions contradict."""
        # Simple check: same project/context, opposite statements
        stmt1 = d1.get("statement", "").lower()
        stmt2 = d2.get("statement", "").lower()
        
        # Check for negation patterns by looking at word sequences
        words1 = stmt1.split()
        words2 = stmt2.split()
        
        # Find negated terms in each statement
        def get_negated_terms(words):
            negated = set()
            for i, w in enumerate(words):
                if w in ("not", "don't", "won't", "shouldn't", "can't", "never", "no"):
                    # The term being negated is typically the next word
                    if i + 1 < len(words):
                        negated.add(words[i + 1])
            return negated
        
        negated1 = get_negated_terms(words1)
        negated2 = get_negated_terms(words2)
        
        # Check if negated term in one appears as positive in the other
        positive1 = set(words1) - {"not", "don't", "won't", "shouldn't", "can't", "never", "no"}
        positive2 = set(words2) - {"not", "don't", "won't", "shouldn't", "can't", "never", "no"}
        
        # If statement 1 negates something that statement 2 affirms
        if negated1 & positive2:
            return True
        # If statement 2 negates something that statement 1 affirms
        if negated2 & positive1:
            return True
        
        return False
    
    def _contradiction_reason(self, d1: Dict, d2: Dict) -> str:
        return f"Decisions appear contradictory: '{d1.get('statement', '')[:50]}...' vs '{d2.get('statement', '')[:50]}...'"
    
    def _find_contradictory_insights(self, insights: List[ProactiveInsight]) -> List[Dict]:
        """Find contradictory insights."""
        contradictions = []
        
        for i, ins1 in enumerate(insights):
            for ins2 in insights[i+1:]:
                if self._insights_contradict(ins1, ins2):
                    contradictions.append({
                        "type": "INSIGHT_CONTRADICTION",
                        "insight_1": ins1,
                        "insight_2": ins2,
                        "reason": f"Conflicting insights: {ins1.title} vs {ins2.title}",
                    })
        
        return contradictions
    
    def _insights_contradict(self, ins1: ProactiveInsight, ins2: ProactiveInsight) -> bool:
        """Check if two insights contradict."""
        # Same type but opposite implications
        if ins1.insight_type == ins2.insight_type:
            # Check if titles suggest opposite
            title1 = ins1.title.lower()
            title2 = ins2.title.lower()
            
            opposite_pairs = [
                ("overdue", "on track"),
                ("blocked", "unblocked"),
                ("stalled", "progressing"),
                ("no progress", "progress"),
                ("no next action", "has next action"),
            ]
            
            for w1, w2 in opposite_pairs:
                if w1 in title1 and w2 in title2:
                    return True
                if w2 in title1 and w1 in title2:
                    return True
        
        return False
    
    def _create_contradiction_record(self, owner_id: str, contradiction: Dict) -> ConsolidationResult:
        """Create a consolidated memory documenting a contradiction."""
        store = get_v16_store()
        
        cont_id = f"cm_{uuid.uuid4().hex[:12]}"
        
        if contradiction["type"] == "DECISION_CONTRADICTION":
            title = f"Contradiction: Conflicting Decisions"
            content = f"## Contradictory Decisions\n\n"
            content += f"**Decision 1:** {contradiction['decision_1'].get('statement', '')}\n\n"
            content += f"**Decision 2:** {contradiction['decision_2'].get('statement', '')}\n\n"
            content += f"**Reason:** {contradiction['reason']}\n\n"
            content += "**Resolution Required:** These decisions conflict and need reconciliation."
        else:
            title = f"Contradiction: {contradiction['type']}"
            content = f"## Contradictory Insights\n\n"
            content += f"**Insight 1:** {contradiction['insight_1'].title}\n"
            content += f"**Insight 2:** {contradiction['insight_2'].title}\n\n"
            content += f"**Reason:** {contradiction['reason']}\n\n"
            content += "**Action Required:** Review and reconcile."
        
        cont_data = {
            "memory_id": f"cm_{uuid.uuid4().hex[:12]}",
            "owner_id": owner_id,
            "title": title,
            "content": content,
            "summary": f"Documented contradiction requiring resolution",
            "source": "CONSOLIDATION_ENGINE",
            "confidence": 0.9,
            "consolidation_source": "CONTRADICTION_DETECTION",
            "consolidation_status": "VALIDATED",
            "consolidation_parent_ids": [],
            "consolidation_confidence": 0.9,
            "consolidation_evidence": contradiction.get("reason", "Contradiction detected"),
            "tags": ["contradiction", "requires_resolution"],
            "metadata": {"contradiction_type": contradiction["type"]},
        }
        
        store.set_consolidated_memory(owner_id, cont_data)
        
        return ConsolidationResult(
            success=True,
            consolidated_memory_id=cont_data["memory_id"],
            source_memory_ids=[],
            consolidation_confidence=0.9,
        )
    
    def _perform_consolidation(
        self,
        owner_id: str,
        memories: List[Dict],
        consolidation_source: str,
    ) -> ConsolidationResult:
        """Generic consolidation from multiple memories."""
        if len(memories) < 2:
            return ConsolidationResult(success=False, error="Need at least 2 memories")
        
        # This is a generic consolidation - would be called by specific methods
        return ConsolidationResult(success=False, error="Use specific consolidation methods")


# Global instance
_consolidation_engine: Optional[ConsolidationEngine] = None
_consolidation_lock = __import__("threading").Lock()


def get_consolidation_engine() -> ConsolidationEngine:
    global _consolidation_engine
    with _consolidation_lock:
        if _consolidation_engine is None:
            _consolidation_engine = ConsolidationEngine()
        return _consolidation_engine


def reset_consolidation_engine() -> None:
    global _consolidation_engine
    with _consolidation_lock:
        _consolidation_engine = None