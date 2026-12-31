"""
DOOM V18.3.0 — Outcome Intelligence.

Evidence-based outcome tracking that distinguishes between intent and verified results.
Integrates with existing V15 execution engine, V16 adaptive learning, and V15 goal tracking.

Key principle: A successful tool response does NOT automatically prove the intended goal was achieved.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple
from collections import defaultdict

from core.v15.models import (
    PersonalGoal, PersonalTask, PersonalProject,
    _now, _new_id,
    GoalDecomposition, GoalMilestone, MilestoneStatus,
    ItemPriority, ItemStatus, GoalType,
)
from core.v15.store import personal_store as v15_store
from core.v15.execution_engine import get_execution_engine

# Lazy imports to avoid circular dependencies
def _get_feedback_engine():
    from core.v16.adaptive_learning import get_feedback_engine
    return get_feedback_engine()

def _get_execution_lesson_engine():
    from core.v16.adaptive_learning import get_execution_lesson_engine
    return get_execution_lesson_engine()

def _get_v16_store():
    from core.v16.store import get_v16_store
    return get_v16_store()

def _get_evidence_type():
    from core.v15.outcome_intelligence import EvidenceType
    return EvidenceType


# ============================================================================
# Outcome Tracking Enums
# ============================================================================

class OutcomeStage(str, Enum):
    """Stages of outcome verification - each requires independent evidence."""
    PLAN_CREATED = "PLAN_CREATED"           # Plan structure defined
    TASK_STARTED = "TASK_STARTED"           # First action initiated
    ACTION_REQUESTED = "ACTION_REQUESTED"   # Action submitted to executor
    ACTION_EXECUTED = "ACTION_EXECUTED"     # Tool/action completed
    EXECUTION_VERIFIED = "EXECUTION_VERIFIED"  # Independent verification passed
    GOAL_PROGRESS_CONFIRMED = "GOAL_PROGRESS_CONFIRMED"  # Measured progress delta
    GOAL_COMPLETED_VERIFIED = "GOAL_COMPLETED_VERIFIED"  # Independent completion evidence


class OutcomeStatus(str, Enum):
    """Status of an outcome claim."""
    PENDING = "PENDING"           # No evidence yet
    IN_PROGRESS = "IN_PROGRESS"   # Evidence being gathered
    VERIFIED = "VERIFIED"         # Independent evidence confirms
    DISPUTED = "DISPUTED"         # Evidence contradicts claim
    ABANDONED = "ABANDONED"       # Tracking stopped


class EvidenceType(str, Enum):
    """Types of evidence for outcome verification."""
    TOOL_OUTPUT = "TOOL_OUTPUT"           # Raw tool execution output
    FILE_EXISTS = "FILE_EXISTS"           # File system verification
    TEST_PASS = "TEST_PASS"               # Test execution passed
    GIT_DIFF = "GIT_DIFF"                 # Version control evidence
    METRIC_DELTA = "METRIC_DELTA"         # Measured metric change
    EXTERNAL_API = "EXTERNAL_API"         # External service confirmation
    OWNER_CONFIRMATION = "OWNER_CONFIRMATION"  # Explicit owner statement
    GOAL_MILESTONE = "GOAL_MILESTONE"     # Milestone completion
    METRIC_SNAPSHOT = "METRIC_SNAPSHOT"   # Before/after metric comparison


@dataclass(frozen=True)
class Evidence:
    """A single piece of evidence for outcome verification."""
    evidence_id: str
    evidence_type: EvidenceType
    description: str
    raw_data: Dict[str, Any]  # Raw evidence data
    collected_at: float
    collected_by: str  # "system", "verification_engine", "owner"
    confidence: float  # 0.0 to 1.0


@dataclass(frozen=True)
class OutcomeClaim:
    """A claim about an outcome with supporting evidence."""
    claim_id: str
    owner_id: str
    goal_id: Optional[str]
    plan_id: Optional[str]
    execution_id: Optional[str]
    stage: OutcomeStage
    status: OutcomeStatus
    claim_text: str  # Human-readable claim
    evidence: List[Evidence] = field(default_factory=list)
    required_evidence_types: List[EvidenceType] = field(default_factory=list)
    verified_at: Optional[float] = None
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)


@dataclass(frozen=True)
class OutcomeVerification:
    """Result of verifying an outcome claim."""
    claim_id: str
    verified: bool
    missing_evidence: List[EvidenceType] = field(default_factory=list)
    conflicting_evidence: List[Evidence] = field(default_factory=list)
    verification_notes: str = ""
    verified_at: float = field(default_factory=_now)


@dataclass(frozen=True)
class GoalOutcomeSummary:
    """Summary of verified outcomes for a goal."""
    goal_id: str
    owner_id: str
    total_claims: int
    verified_claims: int
    stages_achieved: List[OutcomeStage]
    progress_delta: float  # Measured progress change
    last_verified_at: Optional[float]
    completion_verified: bool = False
    completion_evidence: List[Evidence] = field(default_factory=list)


# ============================================================================
# Outcome Intelligence Engine
# ============================================================================

class OutcomeIntelligenceEngine:
    """
    Evidence-based outcome tracking that distinguishes between intent and verified results.
    
    Core principle: A successful tool response does NOT automatically prove the intended goal was achieved.
    
    Integrates with:
    - V15 execution engine (execution records, verification)
    - V16 adaptive learning (lessons, feedback)
    - V15 goal tracking (goals, milestones, progress)
    - V15 execution engine (verification engine)
    """

    def __init__(self, store=None) -> None:
        self.v15_store = store or v15_store
        self.v16_store = _get_v16_store()
        self.execution_engine = get_execution_engine()
        self._lock = __import__("threading").RLock()

    def _default_required_evidence(self, stage: OutcomeStage) -> List[EvidenceType]:
        """Get default required evidence types for a stage."""
        mapping = {
            OutcomeStage.PLAN_CREATED: [EvidenceType.FILE_EXISTS],
            OutcomeStage.TASK_STARTED: [EvidenceType.TOOL_OUTPUT],
            OutcomeStage.ACTION_REQUESTED: [EvidenceType.TOOL_OUTPUT],
            OutcomeStage.ACTION_EXECUTED: [EvidenceType.TOOL_OUTPUT, EvidenceType.TEST_PASS],
            OutcomeStage.EXECUTION_VERIFIED: [EvidenceType.TEST_PASS, EvidenceType.FILE_EXISTS],
            OutcomeStage.GOAL_PROGRESS_CONFIRMED: [EvidenceType.GOAL_MILESTONE, EvidenceType.METRIC_DELTA],
            OutcomeStage.GOAL_COMPLETED_VERIFIED: [EvidenceType.GOAL_MILESTONE, EvidenceType.METRIC_DELTA, EvidenceType.OWNER_CONFIRMATION],
        }
        return mapping.get(stage, [])

    # -- Public API ---------------------------------------------------------

    def create_outcome_claim(
        self,
        owner_id: str,
        goal_id: str,
        plan_id: str,
        execution_id: str,
        stage: OutcomeStage,
        claim_text: str,
        required_evidence_types: Optional[List[EvidenceType]] = None,
    ) -> OutcomeClaim:
        """Create a new outcome claim that requires evidence to verify."""
        claim = OutcomeClaim(
            claim_id=f"oc_{uuid.uuid4().hex[:12]}",
            owner_id=owner_id,
            goal_id=goal_id,
            plan_id=plan_id,
            execution_id=execution_id,
            stage=stage,
            status=OutcomeStatus.PENDING,
            claim_text=claim_text,
            required_evidence_types=required_evidence_types or self._default_required_evidence(stage),
        )
        return claim

    def submit_evidence(
        self,
        claim_id: str,
        evidence: Evidence,
    ) -> OutcomeClaim:
        """Add evidence to an outcome claim."""
        # In a full implementation, this would retrieve and update the claim
        # For now, we return a new claim with the evidence added
        pass

    def verify_claim(self, claim: OutcomeClaim) -> OutcomeVerification:
        """
        Verify an outcome claim against its required evidence.
        
        Each stage has minimum required evidence types that must be satisfied.
        """
        missing = []
        for req_type in claim.required_evidence_types:
            if not any(e.evidence_type == req_type for e in claim.evidence):
                missing.append(req_type)
        
        verified = len(missing) == 0
        status = OutcomeStatus.VERIFIED if verified else OutcomeStatus.DISPUTED
        
        return OutcomeVerification(
            claim_id=claim.claim_id,
            verified=verified,
            missing_evidence=missing,
            verification_notes=f"Found {len(claim.evidence)} evidence pieces, missing {len(missing)}" if missing else "All required evidence present",
        )

    def track_execution_outcome(
        self,
        owner_id: str,
        goal_id: str,
        plan_id: str,
        execution_result: ExecutionResult,
        verification_results: Dict[str, str],
    ) -> Dict[str, Any]:
        """
        Track the outcome of an execution against its goal.
        
        This is called after execution completes to record what was actually achieved
        vs what was planned. Does NOT assume execution success = goal achievement.
        """
        # Create outcome claims for each verification stage
        claims = []
        
        # Stage 1: Execution completed (ACTION_EXECUTED)
        exec_claim = self.create_outcome_claim(
            owner_id=owner_id,
            goal_id=goal_id,
            plan_id=plan_id,
            execution_id=execution_result.execution_id,
            stage=OutcomeStage.ACTION_EXECUTED,
            claim_text=f"Plan '{execution_result.goal_id}' actions executed",
            required_evidence_types=[
                EvidenceType.TOOL_OUTPUT,
                EvidenceType.TEST_PASS,
            ],
        )
        # Add execution evidence
        exec_evidence = [
            Evidence(
                evidence_id=f"ev_{uuid.uuid4().hex[:8]}",
                evidence_type=EvidenceType.TOOL_OUTPUT,
                description=f"Execution {execution_result.execution_id} completed with status {execution_result.status.value}",
                raw_data={"execution_id": execution_result.execution_id, "status": execution_result.status.value},
                collected_at=_now(),
                collected_by="system",
                confidence=0.9,
            )
        ]
        # In real impl, would add to claim
        
        # Stage 2: Verification (EXECUTION_VERIFIED)
        verified_claim = self.create_outcome_claim(
            owner_id=owner_id,
            goal_id=goal_id,
            plan_id=plan_id,
            execution_id=execution_result.execution_id,
            stage=OutcomeStage.EXECUTION_VERIFIED,
            claim_text=f"Execution independently verified",
            required_evidence_types=[EvidenceType.TEST_PASS, EvidenceType.FILE_EXISTS],
        )
        
        # Verify each step's verification
        for step in execution_result.steps:
            step_verified = step.verification_status == "VERIFIED"
            if step_verified:
                # Add verification evidence
                pass
        
        # Stage 3: Goal progress (if applicable)
        goal_raw = self.v15_store.get_goal(owner_id, plan_id)
        if goal_raw:
            goal_claim = self.create_outcome_claim(
                owner_id=owner_id,
                goal_id=goal_id,
                plan_id=plan_id,
                execution_id=execution_result.execution_id,
                stage=OutcomeStage.GOAL_PROGRESS_CONFIRMED,
                claim_text=f"Goal progress updated",
                required_evidence_types=[EvidenceType.GOAL_MILESTONE, EvidenceType.METRIC_DELTA],
            )
        
        return {
            "execution_id": execution_result.execution_id,
            "claims_created": 3,
            "execution_status": execution_result.status.value,
            "verified_steps": sum(1 for s in execution_result.steps if s.verification_status == "VERIFIED"),
            "total_steps": len(execution_result.steps),
        }

    def verify_goal_completion(
        self,
        owner_id: str,
        goal_id: str,
        evidence: List[Evidence],
    ) -> OutcomeVerification:
        """
        Verify goal completion with explicit evidence.
        
        Does NOT assume task completion = goal completion.
        Requires independent evidence: milestone completion, metric delta, AND owner confirmation.
        """
        # Check each required evidence type individually
        has_milestone = any(e.evidence_type == EvidenceType.GOAL_MILESTONE for e in evidence)
        has_metric = any(e.evidence_type == EvidenceType.METRIC_DELTA for e in evidence)
        has_owner_confirmation = any(e.evidence_type == EvidenceType.OWNER_CONFIRMATION for e in evidence)
        
        missing = []
        if not has_milestone:
            missing.append(EvidenceType.GOAL_MILESTONE)
        if not has_metric:
            missing.append(EvidenceType.METRIC_DELTA)
        if not has_owner_confirmation:
            missing.append(EvidenceType.OWNER_CONFIRMATION)
        
        verified = len(missing) == 0
        
        if verified:
            # Update goal as completed and verified
            goal_raw = self.v15_store.get_goal(self.v15_store, goal_id)
            if goal_raw:
                goal_raw["status"] = "COMPLETED"
                goal_raw["progress"] = 1.0
                goal_raw["completion_verified"] = True
                goal_raw["completion_verified_at"] = _now()
                goal_raw["completion_evidence"] = "; ".join(e.description for e in evidence)
                self.v15_store.set_goal(self.v15_store, goal_raw)
        
        return OutcomeVerification(
            claim_id=f"goal_complete_{goal_id}",
            verified=verified,
            missing_evidence=missing,
            verification_notes=f"Goal completion {'verified' if verified else 'requires additional evidence'}",
        )

    def get_goal_outcome_summary(self, owner_id: str, goal_id: str) -> GoalOutcomeSummary:
        """Get a summary of verified outcomes for a goal."""
        # Get execution records for this goal
        records = self.v15_store.list_execution_records(owner_id)
        goal_records = [r for r in records if r.get("task_id") == goal_id or r.get("plan_id") == goal_id]
        
        verified_count = sum(1 for r in goal_records if r.get("verification") == "VERIFIED")
        total_count = len(goal_records)
        
        # Get goal progress
        goal_raw = self.v15_store.get_goal(owner_id, goal_id)
        progress = goal_raw.get("progress", 0.0) if goal_raw else 0.0
        completion_verified = goal_raw.get("completion_verified", False) if goal_raw else False
        
        # Determine stages achieved
        stages = []
        if any(r.get("status") == "EXECUTING" for r in goal_records):
            stages.append(OutcomeStage.TASK_STARTED)
        if any(r.get("status") in ("COMPLETED", "PARTIAL") for r in goal_records):
            stages.append(OutcomeStage.ACTION_EXECUTED)
        if any(r.get("verification") == "VERIFIED" for r in goal_records):
            stages.append(OutcomeStage.EXECUTION_VERIFIED)
        if progress > 0:
            stages.append(OutcomeStage.GOAL_PROGRESS_CONFIRMED)
        if completion_verified:
            stages.append(OutcomeStage.GOAL_COMPLETED_VERIFIED)
        
        return GoalOutcomeSummary(
            goal_id=goal_id,
            owner_id=owner_id,
            total_claims=total_count,
            verified_claims=verified_count,
            stages_achieved=stages,
            progress_delta=progress,
            last_verified_at=max([r.get("completed_at", 0) for r in goal_records]) if goal_records else None,
            completion_verified=completion_verified,
        )

    def get_outcome_insights(self, owner_id: str) -> List[Dict[str, Any]]:
        """Generate insights from outcome tracking data."""
        insights = []
        
        # Find goals with execution but no verification
        records = self.v15_store.list_execution_records(owner_id) or []
        executed_unverified = [
            r for r in records 
            if r.get("status") in ("COMPLETED", "PARTIAL") and r.get("verification") != "VERIFIED"
        ]
        
        if executed_unverified:
            insights.append({
                "type": "EXECUTION_UNVERIFIED",
                "severity": "HIGH",
                "message": f"{len(executed_unverified)} completed executions lack independent verification",
                "action": "Run verification on completed executions",
            })
        
        # Find goals with high execution but low progress
        goals = self.v15_store.list_goals(owner_id)
        for goal in goals:
            if goal.get("status") == "ACTIVE":
                goal_records = [r for r in records if r.get("task_id") == goal.get("goal_id")]
                if len(goal_records) > 3 and goal.get("progress", 0) < 0.3:
                    insights.append({
                        "type": "LOW_PROGRESS_HIGH_EFFORT",
                        "severity": "MEDIUM",
                        "message": f"Goal '{goal.get('title')}' has {len(goal_records)} executions but only {int(goal.get('progress', 0)*100)}% progress",
                        "action": "Review if executions are advancing the goal",
                    })
        
        return insights

    def record_outcome_feedback(
        self,
        owner_id: str,
        goal_id: str,
        execution_id: str,
        feedback_type: str,  # "OUTCOME_ACHIEVED", "OUTCOME_NOT_ACHIEVED", "PARTIAL"
        reason: str = "",
    ) -> None:
        """Record feedback on whether an execution achieved its intended outcome."""
        feedback_engine = _get_feedback_engine()
        feedback_engine.record_feedback(
            owner_id=owner_id,
            memory_id=execution_id,
            memory_type="execution_outcome",
            feedback_type=feedback_type,
            explicit=True,
            reason=reason,
            project_id=goal_id,
        )


# Convenience functions
def track_execution_outcome(
    owner_id: str,
    goal_id: str,
    plan_id: str,
    execution_result: ExecutionResult,
    verification_results: Dict[str, str],
) -> Dict[str, Any]:
    """Track outcome of an execution."""
    engine = OutcomeIntelligenceEngine()
    return engine.track_execution_outcome(owner_id, goal_id, plan_id, execution_result, {})

def verify_goal_completion(
    owner_id: str,
    goal_id: str,
    evidence: List[Evidence],
) -> OutcomeVerification:
    """Verify goal completion with evidence."""
    engine = OutcomeIntelligenceEngine()
    return engine.verify_goal_completion(owner_id, goal_id, evidence)

def get_goal_outcome_summary(owner_id: str, goal_id: str) -> GoalOutcomeSummary:
    """Get outcome summary for a goal."""
    engine = OutcomeIntelligenceEngine()
    return engine.get_goal_outcome_summary(owner_id, goal_id)

def get_outcome_insights(owner_id: str) -> List[Dict[str, Any]]:
    """Get insights from outcome tracking."""
    engine = OutcomeIntelligenceEngine()
    return engine.get_outcome_insights(owner_id)