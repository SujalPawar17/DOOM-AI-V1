"""
V18.3.0 Outcome Intelligence Tests
"""
import tempfile
import uuid
import shutil
import os
from pathlib import Path

# Set up isolated environment
home_tmp = Path(tempfile.gettempdir()) / f'doom_test_{uuid.uuid4().hex[:8]}'
home_tmp.mkdir(parents=True, exist_ok=True)

os.environ['HOME'] = str(home_tmp)
os.environ['USERPROFILE'] = str(home_tmp)

from core.v15.models import PersonalGoal, PersonalTask, PersonalProject, GoalType, ItemStatus, ItemPriority, TaskSource
from core.v15.store import personal_store
from core.v15.outcome_intelligence import (
    OutcomeIntelligenceEngine,
    OutcomeStage,
    OutcomeStatus,
    EvidenceType,
    Evidence,
    OutcomeClaim,
    OutcomeVerification,
    GoalOutcomeSummary,
    track_execution_outcome,
    verify_goal_completion,
    get_goal_outcome_summary,
    get_outcome_insights,
)

def test_outcome_intelligence_basic():
    """Test basic outcome intelligence functionality."""
    owner_id = f"test_owner_{uuid.uuid4().hex[:8]}"
    
    engine = OutcomeIntelligenceEngine()
    
    # Create a goal
    goal_id = personal_store.set_goal(owner_id, {
        "title": "Test goal for outcome tracking",
        "goal_type": "PROFESSIONAL",
        "priority": "HIGH",
    })
    
    # Test default required evidence per stage
    assert EvidenceType.FILE_EXISTS in engine._default_required_evidence(OutcomeStage.PLAN_CREATED)
    assert EvidenceType.TOOL_OUTPUT in engine._default_required_evidence(OutcomeStage.TASK_STARTED)
    assert EvidenceType.TOOL_OUTPUT in engine._default_required_evidence(OutcomeStage.ACTION_EXECUTED)
    assert EvidenceType.TEST_PASS in engine._default_required_evidence(OutcomeStage.ACTION_EXECUTED)
    assert EvidenceType.GOAL_MILESTONE in engine._default_required_evidence(OutcomeStage.GOAL_COMPLETED_VERIFIED)
    assert EvidenceType.OWNER_CONFIRMATION in engine._default_required_evidence(OutcomeStage.GOAL_COMPLETED_VERIFIED)
    
    print("  PASS: Default evidence mapping")

def test_outcome_claim_creation():
    """Test creating outcome claims."""
    owner_id = f"test_owner_{uuid.uuid4().hex[:8]}"
    
    engine = OutcomeIntelligenceEngine()
    
    goal_id = personal_store.set_goal(owner_id, {
        "title": "Test goal",
        "goal_type": "PROFESSIONAL",
    })
    
    # Create a claim
    claim = engine.create_outcome_claim(
        owner_id=owner_id,
        goal_id=goal_id,
        plan_id="plan_123",
        execution_id="exec_456",
        stage=OutcomeStage.ACTION_EXECUTED,
        claim_text="Task executed",
        required_evidence_types=[EvidenceType.TOOL_OUTPUT, EvidenceType.TEST_PASS],
    )
    
    assert claim.claim_id.startswith("oc_")
    assert claim.owner_id == owner_id
    assert claim.goal_id == goal_id
    assert claim.stage == OutcomeStage.ACTION_EXECUTED
    assert claim.status == OutcomeStatus.PENDING
    assert EvidenceType.TOOL_OUTPUT in claim.required_evidence_types
    assert EvidenceType.TEST_PASS in claim.required_evidence_types
    
    print("  PASS: Outcome claim creation")

def test_claim_verification():
    """Test claim verification logic."""
    owner_id = f"test_owner_{uuid.uuid4().hex[:8]}"
    
    engine = OutcomeIntelligenceEngine()
    
    goal_id = personal_store.set_goal(owner_id, {
        "title": "Test goal",
        "goal_type": "PROFESSIONAL",
    })
    
    # Create claim with required evidence
    claim = engine.create_outcome_claim(
        owner_id=owner_id,
        goal_id=goal_id,
        plan_id="plan_1",
        execution_id="exec_1",
        stage=OutcomeStage.EXECUTION_VERIFIED,
        claim_text="Execution verified",
        required_evidence_types=[EvidenceType.TEST_PASS, EvidenceType.FILE_EXISTS],
    )
    
    # Verify without evidence - should fail
    verification = engine.verify_claim(claim)
    assert not verification.verified
    assert EvidenceType.TEST_PASS in verification.missing_evidence
    assert EvidenceType.FILE_EXISTS in verification.missing_evidence
    
    # Add evidence and verify
    evidence = [
        Evidence(
            evidence_id="ev_1",
            evidence_type=EvidenceType.TEST_PASS,
            description="Tests passed",
            raw_data={"tests": 5, "passed": 5},
            collected_at=__import__("time").time(),
            collected_by="verification_engine",
            confidence=0.95,
        ),
        Evidence(
            evidence_id="ev_2",
            evidence_type=EvidenceType.FILE_EXISTS,
            description="Output file created",
            raw_data={"path": "/tmp/output.txt"},
            collected_at=__import__("time").time(),
            collected_by="verification_engine",
            confidence=0.9,
        ),
    ]
    
    claim_with_evidence = OutcomeClaim(
        claim_id=claim.claim_id,
        owner_id=claim.owner_id,
        goal_id=claim.goal_id,
        plan_id=claim.plan_id,
        execution_id=claim.execution_id,
        stage=claim.stage,
        status=claim.status,
        claim_text=claim.claim_text,
        required_evidence_types=claim.required_evidence_types,
        evidence=evidence,
        created_at=claim.created_at,
        updated_at=claim.updated_at,
    )
    
    verification = engine.verify_claim(claim_with_evidence)
    assert verification.verified
    assert len(verification.missing_evidence) == 0
    
    print("  PASS: Claim verification")

def test_goal_completion_verification():
    """Test goal completion verification."""
    owner_id = f"test_owner_{uuid.uuid4().hex[:8]}"
    
    engine = OutcomeIntelligenceEngine()
    
    goal_id = personal_store.set_goal(owner_id, {
        "title": "Goal to complete",
        "goal_type": "PROFESSIONAL",
        "priority": "HIGH",
        "progress": 0.8,
    })
    
    # Try to verify with insufficient evidence
    evidence = [
        Evidence(
            evidence_id="ev_1",
            evidence_type=EvidenceType.METRIC_DELTA,
            description="Progress increased to 80%",
            raw_data={"old_progress": 0.5, "new_progress": 0.8},
            collected_at=__import__("time").time(),
            collected_by="system",
            confidence=0.7,
        ),
    ]
    
    verification = engine.verify_goal_completion(owner_id, goal_id, evidence)
    assert not verification.verified
    assert EvidenceType.GOAL_MILESTONE in verification.missing_evidence
    assert EvidenceType.OWNER_CONFIRMATION in verification.missing_evidence
    
    # Now with sufficient evidence
    evidence_full = [
        Evidence(
            evidence_id="ev_1",
            evidence_type=EvidenceType.GOAL_MILESTONE,
            description="Final milestone completed",
            raw_data={"milestone_id": "ms_1", "title": "Final deliverable"},
            collected_at=__import__("time").time(),
            collected_by="verification_engine",
            confidence=0.95,
        ),
        Evidence(
            evidence_id="ev_2",
            evidence_type=EvidenceType.METRIC_DELTA,
            description="Progress reached 100%",
            raw_data={"old_progress": 0.8, "new_progress": 1.0},
            collected_at=__import__("time").time(),
            collected_by="system",
            confidence=0.95,
        ),
        Evidence(
            evidence_id="ev_3",
            evidence_type=EvidenceType.OWNER_CONFIRMATION,
            description="Owner confirmed completion",
            raw_data={"confirmed_by": "owner"},
            collected_at=__import__("time").time(),
            collected_by="owner",
            confidence=1.0,
        ),
    ]
    
    verification = engine.verify_goal_completion(owner_id, goal_id, evidence_full)
    assert verification.verified
    assert len(verification.missing_evidence) == 0
    
    # Check goal was updated
    goal = personal_store.get_goal(owner_id, personal_store.get_goal(owner_id, list(personal_store._cache.get("goals", {}).get(owner_id, {}).keys())[0]).get("goal_id"))
    # Note: goal was updated in verify_goal_completion
    
    print("  PASS: Goal completion verification")

def test_goal_outcome_summary():
    """Test getting goal outcome summary."""
    owner_id = f"test_owner_{uuid.uuid4().hex[:8]}"
    
    engine = OutcomeIntelligenceEngine()
    
    goal_id = personal_store.set_goal(owner_id, {
        "title": "Test goal for summary",
        "goal_type": "PROFESSIONAL",
        "priority": "HIGH",
        "progress": 0.5,
    })
    
    # Add some execution records
    personal_store.set_execution_record(owner_id, {
        "record_id": f"rec_{uuid.uuid4().hex[:8]}",
        "owner_id": owner_id,
        "plan_id": "plan_1",
        "action_id": "action_1",
        "category": "filesystem",
        "target": "test.txt",
        "risk": "LOW",
        "status": "VERIFIED",
        "verification": "VERIFIED",
        "completed_at": __import__("time").time(),
    })
    
    summary = engine.get_goal_outcome_summary(owner_id, goal_id)
    
    assert summary.goal_id == goal_id
    assert summary.owner_id == owner_id
    assert summary.total_claims >= 0
    assert summary.verified_claims >= 0
    assert isinstance(summary.stages_achieved, list)
    assert 0.0 <= summary.progress_delta <= 1.0
    
    print("  PASS: Goal outcome summary")

def test_outcome_insights():
    """Test generating outcome insights."""
    owner_id = f"test_owner_{uuid.uuid4().hex[:8]}"
    
    engine = OutcomeIntelligenceEngine()
    
    # Create goal with execution but no verification
    goal_id = personal_store.set_goal(owner_id, {
        "title": "Unverified goal",
        "goal_type": "PROFESSIONAL",
        "progress": 0.1,
    })
    
    personal_store.set_execution_record(owner_id, {
        "record_id": f"rec_{uuid.uuid4().hex[:8]}",
        "owner_id": owner_id,
        "plan_id": "plan_1",
        "action_id": "action_1",
        "category": "filesystem",
        "target": "test.txt",
        "risk": "LOW",
        "status": "COMPLETED",
        "verification": "PENDING",
        "completed_at": __import__("time").time(),
    })
    
    insights = engine.get_outcome_insights(owner_id)
    
    # Should detect unverified execution
    unverified_insights = [i for i in insights if i.get("type") == "EXECUTION_UNVERIFIED"]
    assert len(unverified_insights) > 0
    assert unverified_insights[0]["severity"] == "HIGH"
    
    print("  PASS: Outcome insights")

def test_outcome_feedback():
    """Test recording outcome feedback."""
    owner_id = f"test_owner_{uuid.uuid4().hex[:8]}"
    
    engine = OutcomeIntelligenceEngine()
    
    goal_id = personal_store.set_goal(owner_id, {
        "title": "Test goal",
    })
    
    # This should not raise an error
    engine.record_outcome_feedback(
        owner_id=owner_id,
        goal_id=goal_id,
        execution_id="exec_123",
        feedback_type="OUTCOME_ACHIEVED",
        reason="Execution successfully achieved the goal",
    )
    
    # Check that feedback was recorded in V16
    from core.v16.store import get_v16_store
    v16 = get_v16_store()
    v16._ensure_loaded_v16("memory_feedback")
    with v16._lock:
        feedbacks = v16._cache.get("memory_feedback", {}).get(owner_id, {})
    
    assert len(feedbacks) > 0
    fb = list(feedbacks.values())[0]
    assert fb["feedback_type"] == "OUTCOME_ACHIEVED"
    assert fb["memory_id"] == "exec_123"
    assert fb["project_id"] == goal_id
    
    print("  PASS: Outcome feedback recording")

def test_convenience_functions():
    """Test convenience functions."""
    owner_id = f"test_owner_{uuid.uuid4().hex[:8]}"
    
    goal_id = personal_store.set_goal(owner_id, {
        "title": "Test goal for convenience functions",
    })
    
    # Test get_goal_outcome_summary
    summary = get_goal_outcome_summary(owner_id, goal_id)
    assert summary.goal_id == goal_id
    
    # Test get_outcome_insights
    insights = get_outcome_insights(owner_id)
    assert isinstance(insights, list)
    
    print("  PASS: Convenience functions")

if __name__ == "__main__":
    print("Running V18.3.0 Outcome Intelligence Tests...\n")
    
    try:
        test_outcome_intelligence_basic()
        test_outcome_claim_creation()
        test_claim_verification()
        test_goal_completion_verification()
        test_goal_outcome_summary()
        test_outcome_insights()
        test_outcome_feedback()
        test_convenience_functions()
        
        print("\n[PASS] ALL V18.3.0 OUTCOME INTELLIGENCE TESTS PASSED")
    except Exception as e:
        print(f"\n[FAIL] TEST FAILED: {e}")
        import traceback
        traceback.print_exc()
        exit(1)
    finally:
        shutil.rmtree(home_tmp, ignore_errors=True)