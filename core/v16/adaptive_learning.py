"""
DOOM V16.1 — Adaptive Learning Engines.

Implements:
- Preference Learning Engine: Learns preferences from repeated interactions and explicit corrections
- Pattern Detection Engine: Detects recurring behavioral and work patterns
- Feedback Engine: Processes memory feedback and adjusts relevance
- Execution Lesson Engine: Extracts lessons from verified execution outcomes
- Decay Validation Engine: Handles memory decay, validation, and supersession
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple, Set
from collections import defaultdict

from core.v15.models import (
    PersonalGoal, PersonalProject, PersonalTask, PersonalDate, PersonalDecision, ProactiveInsight,
    EvidenceSource, ItemStatus, InsightType, InsightCategory, InsightSeverity, InsightStatus, _now
)
from core.v15.store import personal_store as v15_store
from core.v16.models import (
    MemoryRecord, LearnedItem, LearnedPreference, BehavioralPattern, UserCorrection, ExecutionLesson, MemoryFeedback,
    LearningCategory, LearningStatus, ProvenanceType, MemoryType, ConsolidationStatus, _new_v16_id, _now
)
from core.v16.store import get_v16_store
from core.v15.store import personal_store as v15_store
from core.v15.proactive import get_proactive_engine
from core.v16.consolidation import get_consolidation_engine


# ========================================================================
# Preference Learning Engine
# ========================================================================

class PreferenceLearningEngine:
    """
    Learns preferences from repeated interactions and explicit corrections.
    
    Sources:
    - Repeated behavioral patterns (e.g., "always writes tests first")
    - Explicit user statements ("I prefer concise responses")
    - User corrections to assumptions
    - Context-specific preferences (project-scoped, goal-scoped)
    
    Rules:
    - Explicit preferences get higher initial confidence
    - Single ambiguous interaction doesn't establish permanent preference
    - Repeated independent evidence increases confidence
    - Contradictory evidence reduces confidence or creates review requirement
    - Explicit owner corrections must be respected
    - Preferences can be scoped (GLOBAL, PROJECT, GOAL, SESSION)
    """
    
    def __init__(self, store=None) -> None:
        self.v16_store = store or get_v16_store()
        self.v15_store = v15_store
        self._lock = __import__("threading").RLock()
    
    def learn_from_interaction(
        self,
        owner_id: str,
        preference_hint: str,
        context: Dict[str, Any],
        provenance: str = "CONVERSATION_INFERENCE",
        explicit: bool = False,
    ) -> Optional[LearnedPreference]:
        """
        Learn a preference from a single interaction hint.
        
        Args:
            owner_id: Owner identifier
            preference_hint: Description of the preference (e.g., "concise technical explanations")
            context: Context dict with project_id, goal_id, tags, etc.
            provenance: Source of the hint
            explicit: Whether user explicitly stated this
            
        Returns:
            The learned or updated preference, or None if insufficient evidence
        """
        # Generate a normalized key for deduplication
        pref_key = self._normalize_preference(preference_hint)
        
        # Check if preference already exists
        existing = self._find_existing_preference(owner_id, pref_key, context.get("project_id"))
        
        if existing:
            return self._strengthen_preference(owner_id, existing, preference_hint, context, provenance, explicit)
        else:
            return self._create_preference(owner_id, pref_key, preference_hint, context, provenance, explicit)
    
    def learn_from_correction(
        self,
        owner_id: str,
        correction: UserCorrection,
    ) -> Optional[LearnedPreference]:
        """
        Learn from an explicit user correction.
        
        This creates a new preference that supersedes the corrected assumption.
        """
        # Create correction record
        correction_id = correction.correction_id or f"corr_{uuid.uuid4().hex[:12]}"
        correction.correction_id = correction_id
        correction.created_at = correction.created_at or time.time()
        correction.applied_at = time.time()

        # Capture target context before superseding it so the new preference
        # inherits the same scoping/entity linkage.
        inherited_context: Dict[str, Any] = {}
        target = self.v16_store.get_memory(owner_id, correction.target_learning_id)
        if target and isinstance(target.get("metadata"), dict):
            existing_ctx = target["metadata"].get("learning_context")
            if isinstance(existing_ctx, dict):
                inherited_context = dict(existing_ctx)
            if not inherited_context.get("project_id") and target.get("project_id"):
                inherited_context["project_id"] = target.get("project_id")
            if not inherited_context.get("goal_id") and target.get("goal_id"):
                inherited_context["goal_id"] = target.get("goal_id")

        # Store correction using the canonical correction_id identity.
        self.v16_store.set_user_correction(owner_id, correction.to_dict())

        # Apply correction to target learning item
        self._apply_correction(owner_id, correction)

        tags = list(dict.fromkeys(list(correction.context_tags or []) + list(inherited_context.get("tags", []) or [])))
        context: Dict[str, Any] = dict(inherited_context)
        context.update({
            "project_id": correction.project_id or inherited_context.get("project_id"),
            "goal_id": correction.goal_id or inherited_context.get("goal_id"),
            "tags": tags,
            "correction_of": correction.target_learning_id,
            "correction_id": correction_id,
            "signal": "correction",
        })
        context["learning_context"] = {
            k: v for k, v in context.items()
            if k not in ("tags", "source_memory_ids")
        }

        # Create new preference from correction
        pref = self._create_preference(
            owner_id=owner_id,
            pref_key=self._normalize_preference(correction.corrected_content),
            preference_hint=correction.corrected_content,
            context=context,
            provenance="CORRECTION",
            explicit=True,
        )
        pref.correction_of = correction.target_learning_id
        pref.correction_count = int(getattr(pref, "correction_count", 0) or 0) + 1
        pref.metadata["correction_of"] = correction.target_learning_id
        pref.metadata["correction_id"] = correction_id
        pref.metadata["signals"] = [{
            "signal": "correction",
            "reason": correction.correction_reason or "",
            "evidence": "",
            "correction_id": correction_id,
            "timestamp": time.time(),
        }]
        pref.updated_at = time.time()
        pref_dict = pref.to_dict()
        pref_dict["_v16_kind"] = "learned_preferences"
        self.v16_store.set_memory(owner_id, pref_dict)
        return pref
    
    def get_preferences(
        self,
        owner_id: str,
        project_id: Optional[str] = None,
        goal_id: Optional[str] = None,
        min_confidence: float = 0.0,
        status: Optional[str] = None,
    ) -> List[LearnedPreference]:
        """Get learned preferences for an owner, optionally filtered."""
        all_prefs = self.v16_store.list_learned_preferences(owner_id, limit=1000)
        
        results = []
        for pref_data in all_prefs:
            pref = LearnedPreference.from_dict(pref_data)
            
            if pref.owner_id != owner_id:
                continue
            if pref.confidence < min_confidence:
                continue
            if status and pref.status != status:
                continue
            if project_id and pref.project_id != project_id and pref.context_scope != "GLOBAL":
                continue
            if goal_id and pref.goal_id != goal_id:
                continue
            
            results.append(pref)
        
        # Sort by confidence and strength
        results.sort(key=lambda p: (p.confidence, p.strength), reverse=True)
        return results
    
    def update_preference_confidence(
        self,
        owner_id: str,
        learning_id: str,
        delta: float,
        reason: str = "",
    ) -> bool:
        """Update preference confidence based on new evidence."""
        pref_data = self.v16_store.get_memory(owner_id, learning_id)
        if not pref_data or pref_data.get("_v16_kind") != "learned_preferences":
            return False

        pref = LearnedPreference.from_dict(pref_data)
        pref.confidence = max(0.0, min(1.0, pref.confidence + delta))
        pref.last_validated_at = time.time()
        pref.updated_at = time.time()
        pref.metadata["confidence_history"] = pref.metadata.get("confidence_history", []) + [{
            "timestamp": time.time(),
            "delta": delta,
            "reason": reason,
            "new_confidence": pref.confidence,
        }]

        if pref.confidence < 0.3:
            pref.status = "STALE"
        elif pref.confidence >= 0.8 and pref.observation_count >= 3:
            pref.status = "CONFIRMED"

        pref_dict = pref.to_dict()
        pref_dict["_v16_kind"] = "learned_preferences"
        self.v16_store.set_memory(owner_id, pref_dict)
        return True
    
    # ========================================================================
    # Private Methods
    # ========================================================================
    
    def _normalize_preference(self, hint: str) -> str:
        """Normalize preference hint for deduplication."""
        # Simple normalization - lowercase, remove punctuation, take first 50 chars
        import re
        normalized = re.sub(r'[^\w\s]', '', hint.lower())
        words = normalized.split()
        # Remove common stopwords
        stopwords = {"i", "prefer", "like", "want", "need", "would", "please", "to", "the", "a", "an", "for", "in", "on", "at", "with", "by", "from"}
        key_words = [w for w in words if w not in stopwords and len(w) > 2]
        return "_".join(key_words[:8])
    
    def _find_existing_preference(
        self,
        owner_id: str,
        pref_key: str,
        project_id: Optional[str],
    ) -> Optional[LearnedPreference]:
        """Find existing preference matching key and context."""
        prefs = self.get_preferences(owner_id, project_id=project_id)
        inactive = {"SUPERSEDED", "ARCHIVED", "EXPIRED", "STALE", "REJECTED", "DELETED"}

        for pref in prefs:
            if pref.status in inactive or pref.superseded_by:
                continue
            # Match by normalized key stored in metadata
            if pref.metadata.get("pref_key") == pref_key:
                return pref
            # Fallback: match by normalized key in title or tags
            if pref_key and (pref_key in pref.title.lower() or pref_key in "_".join(pref.tags)):
                return pref

        return None
    
    def _create_preference(
        self,
        owner_id: str,
        pref_key: str,
        preference_hint: str,
        context: Dict[str, Any],
        provenance: str,
        explicit: bool,
    ) -> LearnedPreference:
        """Create a new learned preference."""
        learning_id = f"pref_{uuid.uuid4().hex[:12]}"
        
        initial_confidence = 0.8 if explicit else 0.4
        initial_status = "EXPLICIT" if explicit else "OBSERVED"
        
        pref = LearnedPreference(
            learning_id=learning_id,
            owner_id=owner_id,
            title=preference_hint[:100],
            description=preference_hint,
            summary=f"Learned from {provenance.lower()}: {preference_hint[:100]}",
            preference_type="EXPLICIT" if explicit else "INFERRED",
            strength=initial_confidence,
            context_scope=context.get("context_scope", "GLOBAL"),
            provenance=provenance,
            evidence=f"Learned from {provenance.lower()}: {preference_hint}",
            source_memory_ids=context.get("source_memory_ids", []),
            confidence=initial_confidence,
            status=initial_status,
            observation_count=1,
            explicit_confirmation=explicit,
            correction_count=0,
            project_id=context.get("project_id"),
            goal_id=context.get("goal_id"),
            tags=["preference", "learned", provenance.lower()] + context.get("tags", []),
            metadata={
                "pref_key": pref_key,
                "original_hint": preference_hint,
                "learning_context": context,
            },
        )
        
        # Store
        pref_dict = pref.to_dict()
        pref_dict["_v16_kind"] = "learned_preferences"
        self.v16_store.set_memory(owner_id, pref_dict)
        return pref
    
    def _strengthen_preference(
        self,
        owner_id: str,
        existing: LearnedPreference,
        preference_hint: str,
        context: Dict[str, Any],
        provenance: str,
        explicit: bool,
    ) -> LearnedPreference:
        """Strengthen an existing preference with new evidence."""
        # Update observation count
        existing.observation_count += 1
        existing.last_observed_at = time.time()
        existing.updated_at = time.time()
        
        # Increase confidence based on evidence
        confidence_boost = 0.15 if explicit else 0.05
        existing.confidence = min(1.0, existing.confidence + confidence_boost)
        
        # Update status
        if existing.confidence >= 0.8 and existing.observation_count >= 3:
            existing.status = "CONFIRMED"
        elif existing.confidence >= 0.6 and existing.observation_count >= 2:
            existing.status = "REPEATED"
        
        # Track evidence
        existing.evidence += f"; {provenance}: {preference_hint}"
        existing.source_memory_ids.extend(context.get("source_memory_ids", []))
        existing.tags.extend(context.get("tags", []))
        existing.metadata["evidence_history"] = existing.metadata.get("evidence_history", []) + [{
            "timestamp": time.time(),
            "provenance": provenance,
            "hint": preference_hint,
            "explicit": explicit,
        }]
        
        if explicit:
            existing.explicit_confirmation = True
            existing.preference_type = "EXPLICIT"
            existing.strength = min(1.0, existing.strength + 0.1)
        
        # Store updated
        existing_dict = existing.to_dict()
        existing_dict["_v16_kind"] = "learned_preferences"
        self.v16_store.set_memory(owner_id, existing_dict)
        return existing
    
    def _apply_correction(self, owner_id: str, correction: UserCorrection) -> None:
        """Apply a user correction to the target learning item."""
        target = self.v16_store.get_memory(owner_id, correction.target_learning_id)
        if not target:
            return

        kind = target.get("_v16_kind") or ""
        if not kind:
            if "lesson_id" in target:
                kind = "execution_lessons"
            elif "pattern_id" in target:
                kind = "behavioral_patterns"
            elif "learning_id" in target:
                kind = "learned_preferences"
        if kind not in ("learned_preferences", "behavioral_patterns", "execution_lessons", "learned_items"):
            return

        # Mark target as superseded without losing its real kind.
        updated = dict(target)
        updated["superseded_by"] = correction.correction_id
        updated["status"] = "SUPERSEDED"
        updated["updated_at"] = time.time()
        metadata = dict(updated.get("metadata", {}) or {})
        metadata["correction_reason"] = correction.correction_reason or ""
        updated["metadata"] = metadata
        corrections = list(updated.get("corrections", []) or [])
        if correction.correction_id not in corrections:
            corrections.append(correction.correction_id)
        updated["corrections"] = corrections
        updated["correction_count"] = int(updated.get("correction_count", 0) or 0) + 1
        updated["_v16_kind"] = kind
        self.v16_store.set_memory(owner_id, updated)
    
    def record_feedback(
        self,
        owner_id: str,
        memory_id: str,
        feedback_type: str,
        explicit: bool = False,
        reason: str = "",
        query: Optional[str] = None,
        project_id: Optional[str] = None,
        session_id: Optional[str] = None,
        memory_type: str = "",
    ) -> MemoryFeedback:
        """Record feedback on memory usefulness."""
        feedback_id = f"fb_{uuid.uuid4().hex[:12]}"
        
        # Calculate relevance delta
        delta_map = {
            "USEFUL": 0.1,
            "CONFIRMED": 0.15,
            "NOT_USEFUL": -0.1,
            "IRRELEVANT": -0.2,
            "OUTDATED": -0.3,
            "DISMISSED": -0.15,
            "CORRECTED": 0.0,
        }
        relevance_delta = delta_map.get(feedback_type, 0.0)

        memory_type = memory_type or ""
        if not memory_type:
            existing = self.v16_store.get_memory(owner_id, memory_id)
            if existing:
                memory_type = existing.get("_v16_kind", "")

        feedback = MemoryFeedback(
            feedback_id=feedback_id,
            owner_id=owner_id,
            memory_id=memory_id,
            memory_type=memory_type,
            feedback_type=feedback_type,
            query=query,
            session_id=session_id,
            project_id=project_id,
            explicit=explicit,
            reason=reason,
            confidence=1.0 if explicit else 0.5,
            relevance_delta=relevance_delta,
        )

        # Store feedback
        feedback_dict = feedback.to_dict()
        feedback_dict["_v16_kind"] = "memory_feedback"
        self.v16_store.set_memory(owner_id, feedback_dict)

        # Update memory relevance
        self._apply_feedback_to_memory(owner_id, memory_id, feedback)

        return feedback
    
    def _apply_feedback_to_memory(self, owner_id: str, memory_id: str, feedback: MemoryFeedback) -> None:
        """Apply feedback to memory's relevance score."""
        # This would update the memory's metadata with feedback info
        # For now, store feedback separately; search engine can aggregate
        pass


# ========================================================================
# Pattern Detection Engine
# ========================================================================

class PatternDetectionEngine:
    """
    Detects recurring behavioral and work patterns from memory history.
    
    Detects:
    - Repeated project workflows
    - Frequently postponed tasks
    - Recurring blockers
    - Repeated technical problems
    - Common task dependencies
    - Typical work sequences
    - Repeated planning preferences
    - Recurring project risks
    - Common causes of failed execution
    
    Rules:
    - Use evidence from existing stored history
    - Require sufficient observations before declaring a pattern
    - Store observation counts and source references
    - Distinguish detected patterns from verified facts
    - Detect when patterns become outdated
    - Avoid treating temporary behavior as permanent trait
    """
    
    def __init__(self, store=None) -> None:
        self.v16_store = store or get_v16_store()
        self.v15_store = v15_store
        self._lock = __import__("threading").RLock()
    
    def detect_patterns(
        self,
        owner_id: str,
        min_occurrences: int = 3,
        pattern_types: Optional[List[str]] = None,
    ) -> List[BehavioralPattern]:
        """Detect all patterns for an owner."""
        all_patterns = []
        
        if not pattern_types or "TASK_SEQUENCE" in pattern_types:
            all_patterns.extend(self._detect_task_sequences(owner_id, min_occurrences))
        
        if not pattern_types or "RECURRING_BLOCKER" in pattern_types:
            all_patterns.extend(self._detect_recurring_blockers(owner_id, min_occurrences))
        
        if not pattern_types or "TECHNICAL_ISSUE" in pattern_types:
            all_patterns.extend(self._detect_technical_patterns(owner_id, min_occurrences))
        
        if not pattern_types or "PLANNING_PATTERN" in pattern_types:
            all_patterns.extend(self._detect_planning_patterns(owner_id, min_occurrences))
        
        if not pattern_types or "WORKFLOW" in pattern_types:
            all_patterns.extend(self._detect_workflows(owner_id, min_occurrences))
        
        if not pattern_types or "POSTPONED_TASK" in pattern_types:
            all_patterns.extend(self._detect_postponed_tasks(owner_id, min_occurrences))
        
        # Store new patterns
        for pattern in all_patterns:
            self._store_pattern(owner_id, pattern)
        
        return all_patterns
    
    def get_patterns(
        self,
        owner_id: str,
        pattern_type: Optional[str] = None,
        project_id: Optional[str] = None,
        min_confidence: float = 0.0,
        status: Optional[str] = None,
    ) -> List[BehavioralPattern]:
        """Get detected patterns for an owner."""
        patterns_data = self.v16_store.list_behavioral_patterns(owner_id, limit=1000)
        
        results = []
        for pattern_data in patterns_data:
            pattern = BehavioralPattern.from_dict(pattern_data)
            
            if pattern.owner_id != owner_id:
                continue
            if pattern.confidence < min_confidence:
                continue
            if pattern_type and pattern.pattern_type != pattern_type:
                continue
            if project_id and pattern.project_id != project_id:
                continue
            if status and pattern.status != status:
                continue
            
            results.append(pattern)
        
        results.sort(key=lambda p: (p.confidence, p.occurrence_count), reverse=True)
        return results
    
    def validate_pattern(
        self,
        owner_id: str,
        pattern_id: str,
        validated: bool = True,
    ) -> bool:
        """Validate or invalidate a pattern."""
        pattern_data = self.v16_store.get_memory(owner_id, pattern_id)
        if not pattern_data:
            return False
        
        pattern = BehavioralPattern.from_dict(pattern_data)
        pattern.last_validated_at = time.time()
        pattern.updated_at = time.time()
        
        if validated:
            pattern.confidence = min(1.0, pattern.confidence + 0.1)
            if pattern.occurrence_count >= pattern.min_occurrences_for_confirmed:
                pattern.status = "CONFIRMED"
        else:
            pattern.confidence = max(0.0, pattern.confidence - 0.2)
            if pattern.confidence < 0.3:
                pattern.status = "REJECTED"
        
        pattern_dict = pattern.to_dict()
        pattern_dict["_v16_kind"] = "behavioral_patterns"
        self.v16_store.set_memory(owner_id, pattern_dict)
        return True
    
    # ========================================================================
    # Private Detection Methods
    # ========================================================================
    
    def _detect_task_sequences(self, owner_id: str, min_occurrences: int) -> List[BehavioralPattern]:
        """Detect recurring task sequences."""
        patterns = []
        tasks = self.v15_store.list_tasks(owner_id)
        
        # Group by project
        by_project: Dict[str, List[Dict]] = defaultdict(list)
        for task in tasks:
            pid = task.get("project_id") or "no_project"
            by_project[pid].append(task)
        
        for project_id, project_tasks in by_project.items():
            if len(project_tasks) < min_occurrences:
                continue
            
            # Look for repeated sequences of task types
            sequences = self._extract_sequences(project_tasks)
            
            for seq, count in sequences.items():
                if count >= min_occurrences:
                    pattern = BehavioralPattern(
                        pattern_id=f"pat_{uuid.uuid4().hex[:12]}",
                        owner_id=owner_id,
                        title=f"Recurring Task Sequence: {' -> '.join(seq[:5])}",
                        description=f"Repeated sequence of {len(seq)} task types observed {count} times",
                        summary=f"Task sequence pattern in project {project_id or 'global'}",
                        pattern_type="TASK_SEQUENCE",
                        detection_method="SEQUENCE_MINING",
                        evidence=f"Found {count} occurrences of sequence: {' -> '.join(seq)}",
                        source_memory_ids=[t.get("task_id", "") for t in project_tasks if t.get("task_id")],
                        occurrence_count=count,
                        first_occurrence_at=min(t.get("created_at", time.time()) for t in project_tasks),
                        last_occurrence_at=max(t.get("updated_at", time.time()) for t in project_tasks),
                        occurrences=[{"sequence": seq, "count": count, "project_id": project_id}],
                        confidence=min(0.9, 0.4 + 0.1 * count),
                        status="OBSERVED" if count < 5 else "REPEATED",
                        min_occurrences_for_confirmed=min_occurrences,
                        project_id=project_id if project_id != "no_project" else None,
                        context_tags=["task_sequence", "workflow"],
                        tags=["pattern", "task_sequence"],
                        metadata={"sequence": seq, "project_id": project_id},
                    )
                    patterns.append(pattern)
        
        return patterns
    
    def _extract_sequences(self, tasks: List[Dict]) -> Dict[Tuple[str, ...], int]:
        """Extract common subsequences from task list."""
        # Simple approach: look at consecutive task type pairs/triplets
        sequences = defaultdict(int)
        
        # Sort by creation time
        sorted_tasks = sorted(tasks, key=lambda t: t.get("created_at", 0))
        
        # Extract task types
        task_types = []
        for t in sorted_tasks:
            desc = t.get("description", "").lower()
            if "test" in desc:
                task_types.append("TEST")
            elif "deploy" in desc:
                task_types.append("DEPLOY")
            elif "review" in desc or "pr" in desc:
                task_types.append("REVIEW")
            elif "refactor" in desc or "cleanup" in desc:
                task_types.append("REFACTOR")
            elif "implement" in desc or "create" in desc or "build" in desc:
                task_types.append("IMPLEMENT")
            elif "debug" in desc or "fix" in desc:
                task_types.append("DEBUG")
            else:
                task_types.append("OTHER")
        
        # Find repeated subsequences of length 2-4
        for length in [2, 3, 4]:
            for i in range(len(task_types) - length + 1):
                seq = tuple(task_types[i:i+length])
                sequences[seq] += 1
        
        return sequences
    
    def _detect_recurring_blockers(self, owner_id: str, min_occurrences: int) -> List[BehavioralPattern]:
        """Detect recurring task blockers."""
        patterns = []
        tasks = self.v15_store.list_tasks(owner_id)
        
        # Group by blocker type
        blocker_counts = defaultdict(list)
        for task in tasks:
            if task.get("status") == "BLOCKED" or "block" in task.get("description", "").lower():
                blocker_type = self._classify_blocker(task.get("description", ""))
                blocker_counts[blocker_type].append(task)
        
        for blocker_type, blocked_tasks in blocker_counts.items():
            if len(blocked_tasks) >= min_occurrences:
                pattern = BehavioralPattern(
                    pattern_id=f"pat_{uuid.uuid4().hex[:12]}",
                    owner_id=owner_id,
                    title=f"Recurring Blocker: {blocker_type}",
                    description=f"Task blocker '{blocker_type}' observed {len(blocked_tasks)} times",
                    summary=f"Recurring blocker pattern: {blocker_type}",
                    pattern_type="RECURRING_BLOCKER",
                    detection_method="BLOCKER_CLASSIFICATION",
                    evidence=f"Found {len(blocked_tasks)} tasks blocked by {blocker_type}",
                    source_memory_ids=[t.get("task_id", "") for t in blocked_tasks if t.get("task_id")],
                    occurrence_count=len(blocked_tasks),
                    first_occurrence_at=min(t.get("created_at", time.time()) for t in blocked_tasks),
                    last_occurrence_at=max(t.get("updated_at", time.time()) for t in blocked_tasks),
                    occurrences=[{"blocker_type": blocker_type, "count": len(blocked_tasks)}],
                    confidence=min(0.9, 0.4 + 0.1 * len(blocked_tasks)),
                    status="OBSERVED" if len(blocked_tasks) < 5 else "REPEATED",
                    min_occurrences_for_confirmed=min_occurrences,
                    context_tags=["blocker", blocker_type.lower()],
                    tags=["pattern", "blocker", blocker_type.lower()],
                    metadata={"blocker_type": blocker_type},
                )
                patterns.append(pattern)
        
        return patterns
    
    def _classify_blocker(self, description: str) -> str:
        """Classify blocker type from description."""
        desc = description.lower()
        if any(w in desc for w in ["depend", "wait", "blocked by"]):
            return "DEPENDENCY"
        if any(w in desc for w in ["review", "approval", "approve"]):
            return "REVIEW_APPROVAL"
        if any(w in desc for w in ["deploy", "infrastructure", "environment"]):
            return "INFRASTRUCTURE"
        if any(w in desc for w in ["test", "flaky", "failing test"]):
            return "TEST_FAILURE"
        if any(w in desc for w in ["requirement", "spec", "unclear"]):
            return "REQUIREMENTS"
        return "UNKNOWN"
    
    def _detect_technical_patterns(self, owner_id: str, min_occurrences: int) -> List[BehavioralPattern]:
        """Detect recurring technical issues."""
        patterns = []
        
        # Check execution records for repeated failures
        records = self.v15_store.list_execution_records(owner_id)
        failed = [r for r in records if r.get("status") == "FAILED"]
        
        # Group by error type
        error_counts = defaultdict(list)
        for rec in failed:
            error = rec.get("error", "")[:100]
            error_type = self._classify_error(error)
            error_counts[error_type].append(rec)
        
        for error_type, error_records in error_counts.items():
            if len(error_records) >= min_occurrences:
                pattern = BehavioralPattern(
                    pattern_id=f"pat_{uuid.uuid4().hex[:12]}",
                    owner_id=owner_id,
                    title=f"Recurring Technical Issue: {error_type}",
                    description=f"Execution failure '{error_type}' occurred {len(error_records)} times",
                    summary=f"Repeated technical failure pattern: {error_type}",
                    pattern_type="TECHNICAL_ISSUE",
                    detection_method="ERROR_CLASSIFICATION",
                    evidence=f"Found {len(error_records)} executions failing with {error_type}",
                    source_memory_ids=[r.get("execution_id", "") for r in error_records if r.get("execution_id")],
                    occurrence_count=len(error_records),
                    first_occurrence_at=min(r.get("created_at", time.time()) for r in error_records),
                    last_occurrence_at=max(r.get("updated_at", time.time()) for r in error_records),
                    occurrences=[{"error_type": error_type, "count": len(error_records)}],
                    confidence=min(0.9, 0.4 + 0.1 * len(error_records)),
                    status="OBSERVED" if len(error_records) < 5 else "REPEATED",
                    min_occurrences_for_confirmed=min_occurrences,
                    context_tags=["technical", "failure", error_type.lower()],
                    tags=["pattern", "technical", "failure", error_type.lower()],
                    metadata={"error_type": error_type},
                )
                patterns.append(pattern)
        
        return patterns
    
    def _classify_error(self, error: str) -> str:
        """Classify error type."""
        err = error.lower()
        if any(w in err for w in ["connection", "timeout", "network", "dns"]):
            return "NETWORK"
        if any(w in err for w in ["permission", "access", "auth", "unauthorized"]):
            return "PERMISSION"
        if any(w in err for w in ["syntax", "parse", "compile", "type"]):
            return "SYNTAX"
        if any(w in err for w in ["null", "none", "undefined", "attribute"]):
            return "NULL_REFERENCE"
        if any(w in err for w in ["timeout", "deadlock", "slow"]):
            return "PERFORMANCE"
        if any(w in err for w in ["test", "assert", "expect"]):
            return "TEST_FAILURE"
        return "OTHER"
    
    def _detect_planning_patterns(self, owner_id: str, min_occurrences: int) -> List[BehavioralPattern]:
        """Detect recurring planning preferences."""
        patterns = []
        
        # Check for repeated planning patterns in goals/projects
        goals = self.v15_store.list_goals(owner_id)
        projects = self.v15_store.list_projects(owner_id)
        
        # Pattern: Goal decomposition style
        decomposition_counts = defaultdict(int)
        for goal in goals:
            if goal.get("related_task_ids"):
                decomposition_counts["DECOMPOSES_TO_TASKS"] += 1
            if goal.get("related_project_ids"):
                decomposition_counts["DECOMPOSES_TO_PROJECTS"] += 1
        
        for pattern_type, count in decomposition_counts.items():
            if count >= min_occurrences:
                pattern = BehavioralPattern(
                    pattern_id=f"pat_{uuid.uuid4().hex[:12]}",
                    owner_id=owner_id,
                    title=f"Planning Pattern: {pattern_type.replace('_', ' ').title()}",
                    description=f"Goal planning pattern '{pattern_type}' used {count} times",
                    summary=f"Repeated planning approach: {pattern_type}",
                    pattern_type="PLANNING_PATTERN",
                    detection_method="GOAL_ANALYSIS",
                    evidence=f"Observed {count} goals using {pattern_type} decomposition",
                    source_memory_ids=[g.get("goal_id", "") for g in goals if g.get("goal_id")],
                    occurrence_count=count,
                    confidence=min(0.8, 0.4 + 0.1 * count),
                    status="OBSERVED" if count < 5 else "REPEATED",
                    min_occurrences_for_confirmed=min_occurrences,
                    context_tags=["planning", pattern_type.lower()],
                    tags=["pattern", "planning"],
                    metadata={"planning_type": pattern_type},
                )
                patterns.append(pattern)
        
        return patterns
    
    def _detect_workflows(self, owner_id: str, min_occurrences: int) -> List[BehavioralPattern]:
        """Detect recurring project workflows."""
        patterns = []
        projects = self.v15_store.list_projects(owner_id)
        
        # Group projects by domain/type and look for similar task patterns
        by_domain: Dict[str, List[Dict]] = defaultdict(list)
        for proj in projects:
            domain = proj.get("domain", "general")
            by_domain[domain].append(proj)
        
        for domain, domain_projects in by_domain.items():
            if len(domain_projects) < min_occurrences:
                continue
            
            # Check for similar task patterns across projects
            pattern = BehavioralPattern(
                pattern_id=f"pat_{uuid.uuid4().hex[:12]}",
                owner_id=owner_id,
                title=f"Recurring Workflow: {domain.title()} Projects",
                description=f"Similar workflow pattern across {len(domain_projects)} {domain} projects",
                summary=f"Repeated project workflow in {domain} domain",
                pattern_type="WORKFLOW",
                detection_method="PROJECT_COMPARISON",
                evidence=f"Found {len(domain_projects)} projects in {domain} with similar structure",
                source_memory_ids=[p.get("project_id", "") for p in domain_projects if p.get("project_id")],
                occurrence_count=len(domain_projects),
                confidence=min(0.8, 0.3 + 0.1 * len(domain_projects)),
                status="OBSERVED" if len(domain_projects) < 5 else "REPEATED",
                min_occurrences_for_confirmed=min_occurrences,
                project_id=None,  # Multiple projects
                context_tags=["workflow", domain],
                tags=["pattern", "workflow", domain],
                metadata={"domain": domain, "project_count": len(domain_projects)},
            )
            patterns.append(pattern)
        
        return patterns
    
    def _detect_postponed_tasks(self, owner_id: str, min_occurrences: int) -> List[BehavioralPattern]:
        """Detect frequently postponed tasks."""
        patterns = []
        tasks = self.v15_store.list_tasks(owner_id)
        
        # Find tasks with multiple status changes to/from PAUSED
        postponed = []
        for task in tasks:
            # Simple heuristic: task with deadline in past but not completed
            if task.get("deadline") and task.get("status") != "COMPLETED":
                try:
                    deadline = time.strptime(task["deadline"], "%Y-%m-%d")
                    deadline_ts = time.mktime(deadline)
                    if deadline_ts < time.time():
                        postponed.append(task)
                except:
                    pass
        
        if len(postponed) >= min_occurrences:
            pattern = BehavioralPattern(
                pattern_id=f"pat_{uuid.uuid4().hex[:12]}",
                owner_id=owner_id,
                title="Frequently Postponed Tasks",
                description=f"{len(postponed)} tasks with past deadlines still incomplete",
                summary="Pattern of postponing tasks past their deadlines",
                pattern_type="POSTPONED_TASK",
                detection_method="DEADLINE_ANALYSIS",
                evidence=f"Found {len(postponed)} overdue incomplete tasks",
                source_memory_ids=[t.get("task_id", "") for t in postponed if t.get("task_id")],
                occurrence_count=len(postponed),
                confidence=min(0.8, 0.3 + 0.1 * len(postponed)),
                status="OBSERVED" if len(postponed) < 5 else "REPEATED",
                min_occurrences_for_confirmed=min_occurrences,
                context_tags=["postponed", "deadline", "time_management"],
                tags=["pattern", "postponed", "deadline"],
                metadata={"postponed_count": len(postponed)},
            )
            patterns.append(pattern)
        
        return patterns
    
    def _store_pattern(self, owner_id: str, pattern: BehavioralPattern) -> None:
        """Store a detected pattern."""
        # Check if similar pattern already exists (check cache directly to avoid clearing it)
        self.v16_store._ensure_loaded_v16("behavioral_patterns")
        with self.v16_store._lock:
            existing_patterns = self.v16_store._cache.get("behavioral_patterns", {}).get(owner_id, {})
        
        # Check for existing pattern and merge if found
        merged = False
        for existing in list(existing_patterns.values()):
            if existing.get("title") == pattern.title and existing.get("pattern_type") == pattern.pattern_type:
                # Merge occurrences
                existing["occurrence_count"] += pattern.occurrence_count
                existing["last_occurrence_at"] = max(existing.get("last_occurrence_at", 0), pattern.last_occurrence_at)
                existing["occurrences"].extend(pattern.occurrences)
                existing["confidence"] = max(existing.get("confidence", 0), pattern.confidence)
                existing["updated_at"] = time.time()
                existing["_v16_kind"] = "behavioral_patterns"
                self.v16_store.set_memory(owner_id, existing)
                merged = True
                break
        
        # Store new pattern if no matching pattern was found
        if not merged:
            pattern_dict = pattern.to_dict()
            pattern_dict["_v16_kind"] = "behavioral_patterns"
            self.v16_store.set_memory(owner_id, pattern_dict)


# ========================================================================
# Feedback Engine
# ========================================================================

class FeedbackEngine:
    """
    Processes memory feedback and adjusts relevance scores.
    
    Captures signals:
    - Memory retrieved
    - Memory referenced in response
    - Memory explicitly confirmed
    - Memory corrected
    - Memory dismissed
    - Memory found irrelevant
    - Memory associated with successful outcome
    
    Does not assume retrieval means usefulness.
    Implements transparent relevance adjustment mechanism.
    """
    
    def __init__(self, store=None) -> None:
        self.v16_store = store or get_v16_store()
        self._lock = __import__("threading").RLock()
    
    def record_feedback(
        self,
        owner_id: str,
        memory_id: str,
        memory_type: str,
        feedback_type: str,  # USEFUL, NOT_USEFUL, IRRELEVANT, OUTDATED, CONFIRMED, CORRECTED, DISMISSED
        explicit: bool = False,
        reason: str = "",
        query: Optional[str] = None,
        project_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> MemoryFeedback:
        """Record feedback on memory usefulness."""
        feedback_id = f"fb_{uuid.uuid4().hex[:12]}"
        
        delta_map = {
            "USEFUL": 0.1,
            "CONFIRMED": 0.15,
            "NOT_USEFUL": -0.1,
            "IRRELEVANT": -0.2,
            "OUTDATED": -0.3,
            "DISMISSED": -0.15,
            "CORRECTED": 0.0,  # Neutral - correction handled separately
        }
        relevance_delta = delta_map.get(feedback_type, 0.0)
        
        feedback = MemoryFeedback(
            feedback_id=feedback_id,
            owner_id=owner_id,
            memory_id=memory_id,
            memory_type=memory_type,
            feedback_type=feedback_type,
            query=query,
            session_id=session_id,
            project_id=project_id,
            explicit=explicit,
            reason=reason,
            confidence=1.0 if explicit else 0.5,
            relevance_delta=relevance_delta,
        )
        
        # Store feedback
        feedback_dict = feedback.to_dict()
        feedback_dict["_v16_kind"] = "memory_feedback"
        self.v16_store.set_memory(owner_id, feedback_dict)

        # Apply to memory
        self._apply_feedback(owner_id, memory_id, memory_type, feedback)

        return feedback
    
    def get_feedback_stats(self, owner_id: str, memory_id: str) -> Dict[str, Any]:
        """Get aggregated feedback stats for a memory."""
        feedbacks = self._get_feedbacks_for_memory(owner_id, memory_id)
        
        if not feedbacks:
            return {"count": 0, "avg_relevance_delta": 0.0, "types": {}, "explicit_count": 0}
        
        type_counts = defaultdict(int)
        total_delta = 0.0
        explicit_count = 0
        
        for fb in feedbacks:
            type_counts[fb.feedback_type] += 1
            total_delta += fb.relevance_delta
            if fb.explicit:
                explicit_count += 1
        
        return {
            "count": len(feedbacks),
            "avg_relevance_delta": total_delta / len(feedbacks),
            "types": dict(type_counts),
            "explicit_count": explicit_count,
            "recent_feedback": feedbacks[-5:] if len(feedbacks) > 5 else feedbacks,
        }
    
    def adjust_relevance_scores(
        self,
        owner_id: str,
        memories: List[Dict],
        query: MemorySearchQuery,
    ) -> List[Dict]:
        """Adjust relevance scores based on feedback history."""
        adjusted = []
        
        for mem in memories:
            mem_id = mem.get("memory_id")
            if not mem_id:
                adjusted.append(mem)
                continue
            
            stats = self.get_feedback_stats(owner_id, mem_id)
            
            # Apply feedback adjustment
            base_relevance = mem.get("_relevance_score", 0.5)
            feedback_adjustment = stats["avg_relevance_delta"] * min(1.0, stats["count"] / 10.0)
            
            # Weight explicit feedback more
            if stats["explicit_count"] > 0:
                feedback_adjustment *= 1.5
            
            adjusted_relevance = max(0.0, min(1.0, base_relevance + feedback_adjustment))
            
            mem_copy = dict(mem)
            mem_copy["_relevance_score"] = adjusted_relevance
            mem_copy["_feedback_adjustment"] = feedback_adjustment
            mem_copy["_feedback_stats"] = stats
            adjusted.append(mem_copy)
        
        # Re-sort by adjusted relevance
        adjusted.sort(key=lambda m: m.get("_relevance_score", 0), reverse=True)
        return adjusted
    
    def _apply_feedback(self, owner_id: str, memory_id: str, memory_type: str, feedback: MemoryFeedback) -> None:
        """Apply feedback to memory metadata."""
        mem = self.v16_store.get_memory(owner_id, memory_id)
        if not mem:
            return

        updated = dict(mem)
        kind = updated.get("_v16_kind")
        metadata = dict(updated.get("metadata", {}) or {})
        feedback_list = list(metadata.get("feedback_history", []) or [])
        feedback_list.append({
            "feedback_id": feedback.feedback_id,
            "type": feedback.feedback_type,
            "explicit": feedback.explicit,
            "timestamp": feedback.created_at,
            "relevance_delta": feedback.relevance_delta,
        })

        # Keep last 50 feedback entries
        metadata["feedback_history"] = feedback_list[-50:]
        updated["metadata"] = metadata

        # Update confidence based on feedback
        if feedback.feedback_type in ("CONFIRMED", "USEFUL"):
            updated["confidence"] = min(1.0, float(updated.get("confidence", 0.5)) + 0.05)
        elif feedback.feedback_type in ("NOT_USEFUL", "IRRELEVANT", "OUTDATED"):
            updated["confidence"] = max(0.1, float(updated.get("confidence", 0.5)) - 0.05)

        updated["updated_at"] = time.time()
        if kind:
            updated["_v16_kind"] = kind
        self.v16_store.set_memory(owner_id, updated)
    
    def _get_feedbacks_for_memory(self, owner_id: str, memory_id: str) -> List[MemoryFeedback]:
        """Get all feedback entries for a memory."""
        # Get all feedback entries for this owner
        self.v16_store._ensure_loaded_v16("memory_feedback")
        with self.v16_store._lock:
            all_feedback = self.v16_store._cache.get("memory_feedback", {}).get(owner_id, {})
        return [MemoryFeedback.from_dict(fb) for fb in all_feedback.values() if fb.get("memory_id") == memory_id]


# ========================================================================
# Execution Lesson Engine
# ========================================================================

class ExecutionLessonEngine:
    """
    Extracts lessons from verified execution outcomes.
    
    Learns from:
    - Successful approaches (what worked)
    - Failed approaches (what didn't work)
    - Common failure causes
    - Effective recovery strategies
    - Reusable technical solutions
    - Project-specific implementation lessons
    
    Rules:
    - Only verified execution outcomes can establish outcome-based lessons
    - Approval alone is not a successful execution
    - Planned actions must not be represented as completed actions
    - Failed or uncertain outcomes must remain distinguishable
    - Preserve execution IDs and evidence references
    - Prevent duplicate lesson generation
    - Keep lessons project-scoped when appropriate
    """
    
    def __init__(self, store=None) -> None:
        self.v16_store = store or get_v16_store()
        self.v15_store = v15_store
        self._lock = __import__("threading").RLock()
    
    def extract_lessons(
        self,
        owner_id: str,
        min_executions: int = 2,
    ) -> List[ExecutionLesson]:
        """Extract lessons from verified execution history.

        Only independently verified execution outcomes can establish lessons.
        The same execution records never inflate lesson counts on repeat runs.
        """
        lessons = []
        min_executions = max(2, int(min_executions or 2))

        # Get verified execution records
        records = self.v15_store.list_execution_records(owner_id) or []
        verified = [
            r for r in records
            if str(r.get("verification", "")).upper() == "VERIFIED"
        ]
        verified.sort(key=self._record_time)

        # Group by domain (execution category)
        by_domain: Dict[str, List[Dict]] = defaultdict(list)
        for rec in verified:
            domain = rec.get("category") or rec.get("domain") or "general"
            by_domain[domain].append(rec)

        for domain, domain_records in by_domain.items():
            if len(domain_records) < min_executions:
                continue

            # Separate successful and failed (verified outcomes only)
            successful = [
                r for r in domain_records
                if str(r.get("status", "")).upper() in ("COMPLETED", "VERIFIED", "SUCCESS")
            ]
            failed = [
                r for r in domain_records
                if str(r.get("status", "")).upper() in ("FAILED", "BLOCKED", "TESTS_FAILED")
            ]

            candidates: List[ExecutionLesson] = []

            # Extract success patterns
            if len(successful) >= min_executions:
                candidates.append(self._create_success_lesson(owner_id, domain, successful))

            # Extract failure patterns
            if len(failed) >= min_executions:
                candidates.append(self._create_failure_lesson(owner_id, domain, failed))

            # Extract recovery patterns
            recovery_lesson = self._extract_recovery_patterns(owner_id, domain, domain_records)
            if recovery_lesson is not None:
                candidates.append(recovery_lesson)

            for lesson in candidates:
                stored = self._store_lesson(owner_id, lesson)
                if stored is not None:
                    lessons.append(stored)

        return lessons
    
    def get_lessons(
        self,
        owner_id: str,
        lesson_type: Optional[str] = None,
        project_id: Optional[str] = None,
        domain: Optional[str] = None,
        min_confidence: float = 0.0,
    ) -> List[ExecutionLesson]:
        """Get extracted lessons."""
        lessons_data = self.v16_store.list_execution_lessons(owner_id, limit=1000)
        
        results = []
        for lesson_data in lessons_data:
            lesson = ExecutionLesson.from_dict(lesson_data)
            
            if lesson.owner_id != owner_id:
                continue
            if lesson.confidence < min_confidence:
                continue
            if lesson_type and lesson.lesson_type != lesson_type:
                continue
            if project_id and lesson.project_id != project_id:
                continue
            if domain and lesson.domain != domain:
                continue
            
            results.append(lesson)
        
        results.sort(key=lambda l: (l.confidence, l.execution_count), reverse=True)
        return results
    
    def get_lessons_for_planning(
        self,
        owner_id: str,
        project_id: Optional[str] = None,
        domain: Optional[str] = None,
    ) -> List[ExecutionLesson]:
        """Get lessons relevant for planning a new execution."""
        lessons = self.get_lessons(owner_id, project_id=project_id, domain=domain, min_confidence=0.6)
        
        # Filter to actionable lessons
        actionable = []
        for lesson in lessons:
            if lesson.lesson_type in ("SUCCESS_PATTERN", "TECHNICAL_SOLUTION", "RECOVERY_STRATEGY"):
                actionable.append(lesson)
            elif lesson.lesson_type == "FAILURE_PATTERN":
                # Include failure patterns as warnings
                actionable.append(lesson)
        
        return actionable
    
    # ========================================================================
    # Private Methods
    # ========================================================================
    
    def _create_success_lesson(
        self,
        owner_id: str,
        domain: str,
        successful: List[Dict],
    ) -> ExecutionLesson:
        """Create a lesson from successful executions."""
        lesson_id = f"les_{uuid.uuid4().hex[:12]}"
        
        # Extract common steps
        common_steps = self._extract_common_steps(successful)
        
        # Extract conditions
        conditions = self._extract_conditions(successful)
        
        execution_ids = [self._execution_id(r) for r in successful]
        execution_ids = [i for i in execution_ids if i]
        project_id = next((r.get("project_id") for r in successful if r.get("project_id")), None)

        lesson = ExecutionLesson(
            lesson_id=lesson_id,
            owner_id=owner_id,
            title=f"Success Pattern: {domain.title()}",
            description=f"Verified successful approach for {domain} based on {len(successful)} executions",
            summary=f"Success pattern in {domain}: {', '.join(common_steps[:3])}",
            lesson_type="SUCCESS_PATTERN",
            execution_ids=execution_ids,
            execution_count=len(successful),
            successful_count=len(successful),
            failed_count=0,
            pattern="; ".join(common_steps),
            conditions=conditions,
            actions=common_steps,
            avoidances=[],
            confidence=min(0.95, 0.6 + 0.05 * len(successful)),
            status="CONFIRMED" if len(successful) >= 5 else "OBSERVED",
            verified=True,
            verification_source=f"{len(successful)} verified executions",
            project_id=project_id,
            domain=domain,
            context_tags=["success", domain],
            tags=["lesson", "success", domain],
            metadata={
                "source_executions": execution_ids,
                "source_record_ids": [str(r.get("record_id") or "") for r in successful if r.get("record_id")],
                "common_steps": common_steps,
            },
        )
        return lesson
    
    def _create_failure_lesson(
        self,
        owner_id: str,
        domain: str,
        failed: List[Dict],
    ) -> ExecutionLesson:
        """Create a lesson from failed executions."""
        lesson_id = f"les_{uuid.uuid4().hex[:12]}"
        
        # Extract common failure causes
        failure_causes = self._extract_failure_causes(failed)
        
        execution_ids = [self._execution_id(r) for r in failed]
        execution_ids = [i for i in execution_ids if i]
        project_id = next((r.get("project_id") for r in failed if r.get("project_id")), None)

        lesson = ExecutionLesson(
            lesson_id=lesson_id,
            owner_id=owner_id,
            title=f"Failure Pattern: {domain.title()}",
            description=f"Repeated failure pattern in {domain} based on {len(failed)} failed executions",
            summary=f"Failure pattern in {domain}: {', '.join(failure_causes[:3])}",
            lesson_type="FAILURE_PATTERN",
            execution_ids=execution_ids,
            execution_count=len(failed),
            successful_count=0,
            failed_count=len(failed),
            pattern="; ".join(failure_causes),
            conditions=self._extract_conditions(failed),
            actions=[],  # What not to do
            avoidances=failure_causes,
            confidence=min(0.9, 0.5 + 0.05 * len(failed)),
            status="CONFIRMED" if len(failed) >= 5 else "OBSERVED",
            verified=True,
            verification_source=f"{len(failed)} verified failed executions",
            project_id=project_id,
            domain=domain,
            context_tags=["failure", domain],
            tags=["lesson", "failure", domain],
            metadata={
                "source_executions": execution_ids,
                "source_record_ids": [str(r.get("record_id") or "") for r in failed if r.get("record_id")],
                "failure_causes": failure_causes,
            },
        )
        return lesson
    
    def _extract_recovery_patterns(
        self,
        owner_id: str,
        domain: str,
        records: List[Dict],
    ) -> Optional[ExecutionLesson]:
        """Extract recovery strategies from failed-then-successful sequences."""
        ordered = sorted(records, key=self._record_time)
        recovery_pairs = []
        used_success_indices: Set[int] = set()

        for i, rec in enumerate(ordered):
            if str(rec.get("status", "")).upper() not in ("FAILED", "BLOCKED", "TESTS_FAILED"):
                continue
            # Look for subsequent verified success on same target/action
            for j in range(i + 1, min(i + 6, len(ordered))):
                if j in used_success_indices:
                    continue
                next_rec = ordered[j]
                if str(next_rec.get("status", "")).upper() not in ("COMPLETED", "VERIFIED", "SUCCESS"):
                    continue
                same_target = bool(rec.get("target")) and next_rec.get("target") == rec.get("target")
                same_action = (
                    bool(rec.get("action_id"))
                    and not same_target
                    and next_rec.get("action_id") == rec.get("action_id")
                )
                if same_target or same_action:
                    recovery_pairs.append((rec, next_rec))
                    used_success_indices.add(j)
                    break

        if len(recovery_pairs) < 2:
            return None

        lesson_id = f"les_{uuid.uuid4().hex[:12]}"
        recovery_strategies = []
        execution_ids = []
        record_ids = []
        avoidances = []

        for failed_rec, success_rec in recovery_pairs:
            failure_label = failed_rec.get("error") or failed_rec.get("verification") or "failure"
            strategy = f"After {failure_label}: {self._record_description(success_rec)}"
            recovery_strategies.append(strategy)
            avoidances.append(f"Repeating failed approach: {failed_rec.get('error') or 'error'}")
            for r in (failed_rec, success_rec):
                eid = self._execution_id(r)
                if eid and eid not in execution_ids:
                    execution_ids.append(eid)
                rid = str(r.get("record_id") or "")
                if rid:
                    record_ids.append(rid)

        lesson = ExecutionLesson(
            lesson_id=lesson_id,
            owner_id=owner_id,
            title=f"Recovery Strategy: {domain.title()}",
            description=f"Effective recovery approaches for {domain} based on {len(recovery_pairs)} observed recoveries",
            summary=f"Recovery patterns in {domain}: {', '.join(recovery_strategies[:3])}",
            lesson_type="RECOVERY_STRATEGY",
            execution_ids=execution_ids,
            execution_count=len(recovery_pairs) * 2,
            successful_count=len(recovery_pairs),
            failed_count=len(recovery_pairs),
            pattern="; ".join(recovery_strategies),
            conditions=["Previous execution failed", "Same target/domain"],
            actions=recovery_strategies,
            avoidances=avoidances,
            confidence=min(0.9, 0.6 + 0.05 * len(recovery_pairs)),
            status="OBSERVED",
            verified=True,
            verification_source=f"{len(recovery_pairs)} observed recovery sequences",
            project_id=None,
            domain=domain,
            context_tags=["recovery", domain],
            tags=["lesson", "recovery", domain],
            metadata={
                "recovery_pairs": len(recovery_pairs),
                "source_executions": execution_ids,
                "source_record_ids": list(dict.fromkeys(record_ids)),
            },
        )
        return lesson
    
    @staticmethod
    def _execution_id(rec: Dict) -> str:
        ev = rec.get("evidence")
        if rec.get("execution_id"):
            return str(rec["execution_id"])
        if isinstance(ev, dict) and ev.get("execution_id"):
            return str(ev["execution_id"])
        return str(rec.get("record_id") or "")

    @staticmethod
    def _record_description(rec: Dict) -> str:
        return str(
            rec.get("description")
            or rec.get("target")
            or rec.get("action_id")
            or rec.get("category")
            or "execution"
        )

    @staticmethod
    def _record_time(rec: Dict) -> float:
        for key in ("started_at", "completed_at", "created_at", "updated_at", "timestamp"):
            value = rec.get(key)
            if isinstance(value, (int, float)):
                return float(value)
        return 0.0

    def _extract_common_steps(self, records: List[Dict]) -> List[str]:
        """Extract common steps from successful executions."""
        steps = []
        for rec in records:
            desc = self._record_description(rec)
            if desc:
                steps.append(desc)
        return list(dict.fromkeys(steps))[:10]

    def _extract_conditions(self, records: List[Dict]) -> List[str]:
        """Extract common conditions from executions."""
        conditions = []
        for rec in records:
            if rec.get("project_id"):
                conditions.append(f"Project: {rec['project_id']}")
            if rec.get("category") or rec.get("domain"):
                conditions.append(f"Domain: {rec.get('category') or rec.get('domain')}")
        return sorted(set(conditions))

    def _extract_failure_causes(self, records: List[Dict]) -> List[str]:
        """Extract common failure causes."""
        causes = []
        for rec in records:
            error = rec.get("error") or ""
            if error:
                causes.append(str(error)[:100])
            else:
                verification = rec.get("verification") or "UNVERIFIED"
                causes.append(
                    f"{rec.get('category') or 'execution'} failed (verification={verification})"
                )
        return list(dict.fromkeys(causes))[:10]

    def _store_lesson(self, owner_id: str, lesson: ExecutionLesson) -> Optional[ExecutionLesson]:
        """Store or merge a lesson without duplicating evidence counts."""
        existing = self.get_lessons(owner_id, domain=lesson.domain, lesson_type=lesson.lesson_type)
        new_records = set((lesson.metadata or {}).get("source_record_ids", []) or [])

        for ex in existing:
            if ex.domain != lesson.domain or ex.lesson_type != lesson.lesson_type:
                continue
            old_records = set((ex.metadata or {}).get("source_record_ids", []) or [])
            new_exec = [i for i in lesson.execution_ids if i and i not in ex.execution_ids]
            new_rec_ids = new_records - old_records
            if not new_exec and not new_rec_ids:
                return ex

            ex.execution_ids = list(dict.fromkeys(list(ex.execution_ids) + list(lesson.execution_ids)))
            if ex.execution_ids:
                ex.execution_count = len(ex.execution_ids)
            else:
                ex.execution_count = ex.execution_count + lesson.execution_count
            if lesson.lesson_type == "SUCCESS_PATTERN":
                ex.successful_count = ex.execution_count
                ex.failed_count = 0
            elif lesson.lesson_type == "FAILURE_PATTERN":
                ex.failed_count = ex.execution_count
                ex.successful_count = 0
            else:
                pairs_delta = (len(new_exec) // 2) if new_exec else (len(new_rec_ids) // 2)
                pairs_delta = max(1, pairs_delta)
                ex.successful_count += pairs_delta
                ex.failed_count += pairs_delta
                ex.execution_count = ex.successful_count + ex.failed_count
            ex.confidence = max(ex.confidence, lesson.confidence)
            if ex.execution_count >= 5 and ex.status == "OBSERVED":
                ex.status = "CONFIRMED"
            ex.pattern = lesson.pattern or ex.pattern
            ex.actions = lesson.actions or ex.actions
            ex.avoidances = lesson.avoidances or ex.avoidances
            meta = dict(ex.metadata or {})
            meta["source_record_ids"] = sorted(old_records | new_records)
            meta["source_executions"] = list(dict.fromkeys(
                list(meta.get("source_executions", []) or []) + list(lesson.execution_ids)
            ))
            if (lesson.metadata or {}).get("common_steps"):
                meta["common_steps"] = lesson.metadata["common_steps"]
            if (lesson.metadata or {}).get("failure_causes"):
                meta["failure_causes"] = lesson.metadata["failure_causes"]
            if (lesson.metadata or {}).get("recovery_pairs"):
                meta["recovery_pairs"] = max(
                    int(meta.get("recovery_pairs", 0) or 0),
                    int(lesson.metadata["recovery_pairs"]),
                    ex.successful_count,
                )
            ex.metadata = meta
            ex.updated_at = time.time()
            ex_dict = ex.to_dict()
            ex_dict["_v16_kind"] = "execution_lessons"
            self.v16_store.set_memory(owner_id, ex_dict)
            return ex

        lesson_dict = lesson.to_dict()
        lesson_dict["_v16_kind"] = "execution_lessons"
        self.v16_store.set_memory(owner_id, lesson_dict)
        return lesson


# ========================================================================
# Decay Validation Engine
# ========================================================================

class DecayValidationEngine:
    """
    Handles memory decay, validation, and supersession.
    
    Supports:
    - Stale preference detection
    - Outdated project assumptions
    - Superseded technical knowledge
    - Expired temporary observations
    - Contradictory memories
    - Revalidation requirements
    - Confidence recalculation
    
    Important:
    - Memory decay must not silently delete important facts
    - Do not automatically discard:
      - Explicit owner decisions
      - Important commitments
      - Critical project history
      - Verified execution evidence
      - Audit history
    - Use existing ACTIVE, SUPERSEDED, ARCHIVED, DELETED, EXPIRED lifecycle semantics
    - Preserve historical evidence when records are superseded
    """
    
    def __init__(self, store=None) -> None:
        self.v16_store = store or get_v16_store()
        self._lock = __import__("threading").RLock()
        
        # Default TTLs (in days)
        self.default_ttls = {
            "OBSERVED": 30,
            "REPEATED": 90,
            "CONFIRMED": 365,
            "EXPLICIT": 365,
            "SUPERSEDED": 30,
            "ARCHIVED": 90,
            "STALE": 14,
            "REJECTED": 7,
        }
    
    def validate_all(self, owner_id: str) -> Dict[str, int]:
        """Run full validation cycle for an owner."""
        stats = {
            "checked": 0,
            "expired": 0,
            "stale": 0,
            "archived": 0,
            "superseded": 0,
            "confidence_recalculated": 0,
        }
        
        # Validate each learning type
        for kind in ("learned_preferences", "behavioral_patterns", "execution_lessons", "learned_items"):
            result = self._validate_kind(owner_id, kind)
            for k, v in result.items():
                stats[k] = stats.get(k, 0) + v

        return stats
    
    def validate_kind(self, owner_id: str, kind: str) -> Dict[str, int]:
        """Validate a specific kind of learning item."""
        return self._validate_kind(owner_id, kind)
    
    def recalculate_confidence(self, owner_id: str) -> int:
        """Recalculate confidence scores based on evidence."""
        updated = 0
        list_method_map = {
            "learned_preferences": lambda: self.v16_store.list_learned_preferences(owner_id, limit=1000),
            "behavioral_patterns": lambda: self.v16_store.list_behavioral_patterns(owner_id, limit=1000),
            "execution_lessons": lambda: self.v16_store.list_execution_lessons(owner_id, limit=1000),
            "learned_items": lambda: self.v16_store.list_learned_items(owner_id, limit=1000),
        }

        for kind, list_method in list_method_map.items():
            try:
                items = list_method() or []
            except Exception:
                items = []
            for item_data in items:
                item = self._deserialize_item(kind, item_data)
                if not item:
                    continue

                new_confidence = self._calculate_confidence(item)
                if abs(new_confidence - item.confidence) > 0.05:
                    item.confidence = new_confidence
                    item.updated_at = time.time()
                    item.last_validated_at = time.time()
                    item_dict = item.to_dict()
                    item_dict["_v16_kind"] = kind
                    self.v16_store.set_memory(owner_id, item_dict)
                    updated += 1

        return updated
    
    def check_contradictions(self, owner_id: str) -> List[Dict]:
        """Check for contradictory learning items."""
        contradictions = []
        
        # Check preferences vs patterns
        prefs = self._get_all_preferences(owner_id)
        patterns = self._get_all_patterns(owner_id)
        
        for pref in prefs:
            for pattern in patterns:
                if self._items_contradict(pref, pattern):
                    contradictions.append({
                        "type": "PREFERENCE_VS_PATTERN",
                        "preference_id": pref.learning_id if hasattr(pref, 'learning_id') else pref.get("learning_id"),
                        "pattern_id": pattern.pattern_id if hasattr(pattern, 'pattern_id') else pattern.get("pattern_id"),
                        "reason": f"Preference '{pref.title if hasattr(pref, 'title') else pref.get('title')}' conflicts with pattern '{pattern.title if hasattr(pattern, 'title') else pattern.get('title')}'",
                    })
        
        return contradictions
    
    def supersede_item(
        self,
        owner_id: str,
        old_learning_id: str,
        new_learning_id: str,
        kind: str,
        reason: str = "Superseded by newer learning",
    ) -> bool:
        """Mark an item as superseded by another."""
        old_item = self.v16_store.get_memory(owner_id, old_learning_id)
        if not old_item:
            return False
        
        # Mark old as superseded
        old_item["status"] = "SUPERSEDED"
        old_item["superseded_by"] = new_learning_id
        old_item["updated_at"] = time.time()
        old_item.setdefault("metadata", {})["supersession_reason"] = reason
        old_item["_v16_kind"] = kind
        self.v16_store.set_memory(owner_id, old_item)
        
        # Link new to old
        new_item = self.v16_store.get_memory(owner_id, new_learning_id)
        if new_item:
            new_item["supersedes"] = new_item.get("supersedes", []) + [old_learning_id]
            new_item.setdefault("metadata", {})["supersedes_reason"] = reason
            new_item["_v16_kind"] = kind
            self.v16_store.set_memory(owner_id, new_item)
        
        return True
    
    # ========================================================================
    # Private Methods
    # ========================================================================
    
    def _validate_kind(self, owner_id: str, kind: str) -> Dict[str, int]:
        """Validate items of a specific kind."""
        stats = {"checked": 0, "expired": 0, "stale": 0, "archived": 0, "superseded": 0, "confidence_recalculated": 0}
        
        # Get items using the appropriate list method for the kind
        list_method_map = {
            "learned_preferences": self.v16_store.list_learned_preferences,
            "behavioral_patterns": self.v16_store.list_behavioral_patterns,
            "execution_lessons": self.v16_store.list_execution_lessons,
            "learned_items": self.v16_store.list_learned_items,
        }

        list_method = list_method_map.get(kind)
        if not list_method:
            return stats

        items = list_method(owner_id, limit=1000) or []
        now = time.time()

        for item_data in items:
            stats["checked"] += 1
            item = self._deserialize_item(kind, item_data)
            if not item:
                continue

            # Check expiration (only for items that have expires_at)
            if getattr(item, 'expires_at', None) and item.expires_at < now:
                item.status = "EXPIRED"
                item.updated_at = now
                item_dict = item.to_dict()
                item_dict["_v16_kind"] = kind
                self.v16_store.set_memory(owner_id, item_dict)
                stats["expired"] += 1
                continue

            # Check staleness based on status and TTL
            ttl_days = self.default_ttls.get(item.status, 30)
            last_observed = getattr(item, 'last_observed_at', getattr(item, 'updated_at', getattr(item, 'created_at', now)))
            age_days = (now - last_observed) / 86400
            mutated = False

            if age_days > ttl_days:
                if item.status in ("OBSERVED", "REPEATED"):
                    item.status = "STALE"
                    stats["stale"] += 1
                    mutated = True
                elif item.status == "CONFIRMED" and age_days > ttl_days * 2:
                    item.status = "ARCHIVED"
                    stats["archived"] += 1
                    mutated = True
                elif item.status == "SUPERSEDED":
                    stats["superseded"] += 1
                if mutated:
                    item.updated_at = now
                    item_dict = item.to_dict()
                    item_dict["_v16_kind"] = kind
                    self.v16_store.set_memory(owner_id, item_dict)

            # Recalculate confidence
            new_conf = self._calculate_confidence(item)
            if abs(new_conf - item.confidence) > 0.05:
                item.confidence = new_conf
                item.last_validated_at = now
                item.updated_at = now
                item_dict = item.to_dict()
                item_dict["_v16_kind"] = kind
                self.v16_store.set_memory(owner_id, item_dict)
                stats["confidence_recalculated"] += 1

        return stats
    
    def _calculate_confidence(self, item) -> float:
        """Calculate confidence based on evidence and observations."""
        base = item.confidence
        
        # Boost for explicit confirmation
        if getattr(item, 'explicit_confirmation', False):
            base = max(base, 0.8)
        
        # Boost for high observation count
        obs_count = getattr(item, 'observation_count', getattr(item, 'occurrence_count', 1))
        if obs_count >= 10:
            base = min(1.0, base + 0.15)
        elif obs_count >= 5:
            base = min(1.0, base + 0.1)
        elif obs_count >= 3:
            base = min(1.0, base + 0.05)
        
        # Boost for explicit confirmation
        if getattr(item, 'explicit_confirmation', False):
            base = max(base, 0.85)
        
        # Boost for verified status
        if getattr(item, 'verified', False):
            base = max(base, 0.9)
        
        # Decay for age
        last_observed = getattr(item, 'last_observed_at', getattr(item, 'updated_at', getattr(item, 'created_at', time.time())))
        age_days = (time.time() - last_observed) / 86400
        if age_days > 90:
            base *= 0.9
        if age_days > 180:
            base *= 0.8
        if age_days > 365:
            base *= 0.7
        
        # Decay for lack of recent validation
        last_validated = getattr(item, "last_validated_at", None)
        if last_validated:
            validation_age = (time.time() - last_validated) / 86400
            if validation_age > 30:
                base *= 0.95
            if validation_age > 90:
                base *= 0.9
        
        # Reduce for superseded items
        if item.status == "SUPERSEDED":
            base *= 0.5
        elif item.status == "STALE":
            base *= 0.7
        elif item.status == "ARCHIVED":
            base *= 0.6
        elif item.status == "REJECTED":
            base = 0.1
        elif item.status == "EXPIRED":
            base = 0.0
        
        return max(0.0, min(1.0, base))
    
    def _deserialize_item(self, kind: str, data: Dict) -> Optional[Any]:
        """Deserialize item based on kind."""
        try:
            if kind == "learned_preferences":
                return LearnedPreference.from_dict(data)
            elif kind == "behavioral_patterns":
                return BehavioralPattern.from_dict(data)
            elif kind == "execution_lessons":
                return ExecutionLesson.from_dict(data)
            elif kind == "learned_items":
                return LearnedItem.from_dict(data)
            elif kind == "user_corrections":
                return UserCorrection.from_dict(data)
        except Exception:
            pass
        return None
    
    def _get_all_preferences(self, owner_id: str) -> List:
        return self.v16_store.list_learned_preferences(owner_id, limit=1000)
    
    def _get_all_patterns(self, owner_id: str) -> List:
        return self.v16_store.list_behavioral_patterns(owner_id, limit=1000)
    
    def _items_contradict(self, item1, item2) -> bool:
        """Check if two items contradict."""
        # Simple contradiction check based on titles and content
        title1 = getattr(item1, 'title', item1.get('title', '')).lower()
        title2 = getattr(item2, 'title', item2.get('title', '')).lower()
        content1 = getattr(item1, 'description', item1.get('description', '')).lower()
        content2 = getattr(item2, 'description', item2.get('description', '')).lower()
        
        # Check for negation patterns
        negation_words = ["not", "don't", "won't", "shouldn't", "can't", "never", "no"]
        
        words1 = set(title1.split()) | set(content1.split())
        words2 = set(title2.split()) | set(content2.split())
        
        for w1 in words1:
            if w1 in negation_words:
                base = w1.replace("not ", "").replace("don't ", "").replace("won't ", "").replace("shouldn't ", "").replace("can't ", "")
                if base in words2 or any(base in w for w in words2):
                    return True
        
        for w2 in words2:
            if w2 in negation_words:
                base = w2.replace("not ", "").replace("don't ", "").replace("won't ", "").replace("shouldn't ", "").replace("can't ", "")
                if base in words1 or any(base in w for w in words1):
                    return True
        
        return False


# ========================================================================
# Global Engine Instances
# ========================================================================

_preference_learning_engine: Optional[PreferenceLearningEngine] = None
_preference_learning_lock = __import__("threading").Lock()

_pattern_detection_engine: Optional[PatternDetectionEngine] = None
_pattern_detection_lock = __import__("threading").Lock()

_feedback_engine: Optional[FeedbackEngine] = None
_feedback_lock = __import__("threading").Lock()

_execution_lesson_engine: Optional[ExecutionLessonEngine] = None
_execution_lesson_lock = __import__("threading").Lock()

_decay_validation_engine: Optional[DecayValidationEngine] = None
_decay_validation_lock = __import__("threading").Lock()


def get_preference_learning_engine() -> PreferenceLearningEngine:
    global _preference_learning_engine
    with _preference_learning_lock:
        if _preference_learning_engine is None:
            _preference_learning_engine = PreferenceLearningEngine()
        return _preference_learning_engine


def reset_preference_learning_engine() -> None:
    global _preference_learning_engine
    with _preference_learning_lock:
        _preference_learning_engine = None


def get_pattern_detection_engine() -> PatternDetectionEngine:
    global _pattern_detection_engine
    with _pattern_detection_lock:
        if _pattern_detection_engine is None:
            _pattern_detection_engine = PatternDetectionEngine()
        return _pattern_detection_engine


def reset_pattern_detection_engine() -> None:
    global _pattern_detection_engine
    with _pattern_detection_lock:
        _pattern_detection_engine = None


def get_feedback_engine() -> FeedbackEngine:
    global _feedback_engine
    with _feedback_lock:
        if _feedback_engine is None:
            _feedback_engine = FeedbackEngine()
        return _feedback_engine


def reset_feedback_engine() -> None:
    global _feedback_engine
    with _feedback_lock:
        _feedback_engine = None


def get_execution_lesson_engine() -> ExecutionLessonEngine:
    global _execution_lesson_engine
    with _execution_lesson_lock:
        if _execution_lesson_engine is None:
            _execution_lesson_engine = ExecutionLessonEngine()
        return _execution_lesson_engine


def reset_execution_lesson_engine() -> None:
    global _execution_lesson_engine
    with _execution_lesson_lock:
        _execution_lesson_engine = None


def get_decay_validation_engine() -> DecayValidationEngine:
    global _decay_validation_engine
    with _decay_validation_lock:
        if _decay_validation_engine is None:
            _decay_validation_engine = DecayValidationEngine()
        return _decay_validation_engine


def reset_decay_validation_engine() -> None:
    global _decay_validation_engine
    with _decay_validation_lock:
        _decay_validation_engine = None