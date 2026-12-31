"""
V18.3.0 Goal Decomposition Tests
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

# Now import and test
from core.v15.models import PersonalGoal, GoalType, ItemStatus, ItemPriority, GoalDecomposition, GoalMilestone, MilestoneStatus
from core.v15.store import personal_store
from core.v15.goal_decomposition import GoalDecompositionEngine, decompose_goal

def test_goal_decomposition_basic():
    """Test basic goal decomposition."""
    owner_id = f"test_owner_{uuid.uuid4().hex[:8]}"
    
    # Create a test goal
    goal_id = personal_store.set_goal(owner_id, {
        "title": "Complete project documentation",
        "description": "Write comprehensive documentation for the project",
        "goal_type": "PROFESSIONAL",
        "priority": "HIGH",
        "target_date": "2026-12-31",
    })
    
    # Decompose the goal
    engine = GoalDecompositionEngine()
    result = engine.decompose_goal(owner_id, goal_id)
    
    assert result.decomposition is not None
    assert result.decomposition.goal_id == goal_id
    assert len(result.milestones) > 0
    assert result.confidence > 0
    assert result.reasoning
    
    print(f"  Milestones: {len(result.milestones)}")
    print(f"  Confidence: {result.confidence:.2f}")
    print(f"  Reasoning preview: {result.reasoning[:100]}...")
    
    # Save and retrieve
    decomp_id = engine.save_decomposition(owner_id, result)
    assert decomp_id
    
    saved = engine.get_saved_decomposition(owner_id, goal_id)
    assert saved is not None
    assert saved.decomposition.goal_id == goal_id
    
    print("  PASS: Basic decomposition")

def test_goal_decomposition_milestone_status():
    """Test milestone status updates."""
    owner_id = f"test_owner_{uuid.uuid4().hex[:8]}"
    
    goal_id = personal_store.set_goal(owner_id, {
        "title": "Test milestone status",
        "goal_type": "SHORT_TERM",
    })
    
    engine = GoalDecompositionEngine()
    result = engine.decompose_goal(owner_id, goal_id)
    engine.save_decomposition(owner_id, result)
    
    # Get milestones
    milestones = personal_store.list_milestones_for_goal(owner_id, goal_id)
    assert len(milestones) > 0
    
    # Update first milestone to completed
    first_ms = milestones[0]
    ms_id = first_ms.get("milestone_id")
    assert ms_id
    
    ok = engine.update_milestone_status(
        owner_id, ms_id,
        MilestoneStatus.COMPLETED.value,
        completion_evidence="Completed first milestone",
        evidence_items=["document_v1.pdf"]
    )
    assert ok
    
    # Verify progress
    progress = engine.get_milestone_progress(owner_id, goal_id)
    assert progress["completed"] == 1
    assert progress["total"] >= 1
    
    print("  PASS: Milestone status updates")

def test_goal_decomposition_templates():
    """Test different goal type templates."""
    owner_id = f"test_owner_{uuid.uuid4().hex[:8]}"
    engine = GoalDecompositionEngine()
    
    goal_types = ["PROFESSIONAL", "LEARNING", "PERSONAL", "FINANCIAL", "SHORT_TERM", "LONG_TERM"]
    
    for gt in goal_types:
        goal_id = personal_store.set_goal(owner_id, {
            "title": f"Test {gt} goal",
            "goal_type": gt,
            "priority": "MEDIUM",
        })
        
        result = engine.decompose_goal(owner_id, goal_id)
        assert len(result.milestones) > 0
        assert result.confidence > 0
        
        # Clean up for next iteration
        personal_store.delete_goal(owner_id, goal_id)
    
    print("  PASS: All goal type templates")

def test_goal_decomposition_existing_tasks():
    """Test decomposition leverages existing tasks."""
    owner_id = f"test_owner_{uuid.uuid4().hex[:8]}"
    
    goal_id = personal_store.set_goal(owner_id, {
        "title": "Goal with existing tasks",
        "goal_type": "PROFESSIONAL",
        "priority": "HIGH",
    })
    
    # Add existing tasks linked to goal
    personal_store.set_task(owner_id, {
        "description": "Existing task 1",
        "goal_id": goal_id,
        "priority": "HIGH",
        "status": "ACTIVE",
    })
    personal_store.set_task(owner_id, {
        "description": "Existing task 2",
        "goal_id": goal_id,
        "priority": "MEDIUM",
        "status": "ACTIVE",
    })
    
    engine = GoalDecompositionEngine()
    result = engine.decompose_goal(owner_id, goal_id)
    
    # Should include existing tasks in suggested_tasks (once per milestone)
    existing_tasks = [t for t in result.suggested_tasks if t.get("source") == "existing"]
    # Existing tasks appear once per milestone (5 milestones × 2 tasks = 10)
    assert len(existing_tasks) == 10
    
    # Verify unique existing task descriptions
    unique_descriptions = set(t.get("title") for t in existing_tasks)
    assert len(unique_descriptions) == 2
    
    print("  PASS: Existing tasks leveraged")

def test_convenience_function():
    """Test the convenience decompose_goal function."""
    owner_id = f"test_owner_{uuid.uuid4().hex[:8]}"
    
    goal_id = personal_store.set_goal(owner_id, {
        "title": "Test convenience function",
        "goal_type": "LEARNING",
    })
    
    result = decompose_goal(owner_id, goal_id)
    
    assert result.decomposition is not None
    assert result.decomposition.goal_id == goal_id
    assert len(result.milestones) > 0
    
    print("  PASS: Convenience function")

if __name__ == "__main__":
    print("Running V18.3.0 Goal Decomposition Tests...\n")
    
    try:
        test_goal_decomposition_basic()
        test_goal_decomposition_milestone_status()
        test_goal_decomposition_templates()
        test_goal_decomposition_existing_tasks()
        test_convenience_function()
        
        print("\n[PASS] ALL V18.3.0 GOAL DECOMPOSITION TESTS PASSED")
    except Exception as e:
        print(f"\n[FAIL] TEST FAILED: {e}")
        import traceback
        traceback.print_exc()
        exit(1)
    finally:
        # Cleanup
        shutil.rmtree(home_tmp, ignore_errors=True)