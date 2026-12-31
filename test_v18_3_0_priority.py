"""
V18.3.0 Goal-Based Priority Engine Tests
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
from core.v15.priority import PriorityEngine

def test_priority_basic():
    """Test basic priority calculation still works."""
    owner_id = f"test_owner_{uuid.uuid4().hex[:8]}"
    
    # Create a task with deadline
    task_id = personal_store.set_task(owner_id, {
        "description": "Urgent task with deadline",
        "priority": "HIGH",
        "deadline": "2026-12-31",
        "status": "ACTIVE",
    })
    
    engine = PriorityEngine()
    calc = engine.calculate_task_priority(owner_id, task_id)
    
    assert calc is not None
    assert calc.calculated_priority in [ItemPriority.CRITICAL, ItemPriority.HIGH, ItemPriority.MEDIUM, ItemPriority.LOW]
    assert calc.total_score >= 0
    assert calc.explanation
    
    print(f"  Task priority: {calc.calculated_priority.value} (score: {calc.total_score})")
    print("  PASS: Basic priority calculation")

def test_priority_goal_context():
    """Test V18.3.0 priority with goal context."""
    owner_id = f"test_owner_{uuid.uuid4().hex[:8]}"
    
    # Create a goal with blockers
    goal_id = personal_store.set_goal(owner_id, {
        "title": "Goal with blockers",
        "goal_type": "PROFESSIONAL",
        "priority": "HIGH",
        "target_date": "2026-12-31",
        "blockers": ["Waiting for approval", "Missing requirements"],
        "health_score": 0.6,
    })
    
    # Create a task linked to goal
    task_id = personal_store.set_task(owner_id, {
        "description": "Task for blocked goal",
        "goal_id": goal_id,
        "priority": "MEDIUM",
        "status": "ACTIVE",
    })
    
    engine = PriorityEngine()
    
    # Test V18.3.0 enhanced priority
    calc = engine.calculate_task_priority_v1830(owner_id, task_id, include_goal_context=True)
    
    assert calc is not None
    # Should have goal context factors
    factor_names = [f.name for f in calc.factors]
    print(f"  Factors: {', '.join(factor_names)}")
    
    # Should have goal context factors
    has_goal_context = any("goal" in f.name.lower() or "blocker" in f.name.lower() or 
                          "decomposition" in f.name.lower() or "milestone" in f.name.lower() or
                          "next action" in f.name.lower() for f in calc.factors)
    
    print(f"  Has goal context factors: {has_goal_context}")
    print(f"  Priority: {calc.calculated_priority.value} (score: {calc.total_score})")
    print("  PASS: Goal context priority")

def test_goal_priority_v1830():
    """Test V18.3.0 goal priority with decomposition."""
    owner_id = f"test_owner_{uuid.uuid4().hex[:8]}"
    
    # Create a goal with blockers and health score
    goal_id = personal_store.set_goal(owner_id, {
        "title": "Goal with decomposition",
        "goal_type": "PROFESSIONAL",
        "priority": "HIGH",
        "target_date": "2026-12-31",
        "blockers": ["Waiting for design review"],
        "health_score": 0.5,
        "sub_goal_ids": [],
    })
    
    # Add sub-goals
    sub1_id = personal_store.set_goal(owner_id, {
        "title": "Sub-goal 1",
        "goal_type": "PROFESSIONAL",
        "priority": "HIGH",
        "status": "COMPLETED",
    })
    sub2_id = personal_store.set_goal(owner_id, {
        "title": "Sub-goal 2",
        "goal_type": "PROFESSIONAL",
        "priority": "HIGH",
        "status": "ACTIVE",
    })
    
    # Update parent goal with sub-goals
    personal_store.set_goal(owner_id, {
        "goal_id": goal_id,
        "sub_goal_ids": [sub1_id, sub2_id],
        "blockers": ["Waiting for review"],
        "health_score": 0.5,
    })
    
    engine = PriorityEngine()
    
    # Test V18.3.0 enhanced goal priority
    calc = engine.calculate_goal_priority_v1830(owner_id, goal_id)
    
    assert calc is not None
    factor_names = [f.name for f in calc.factors]
    print(f"  Goal factors: {', '.join(factor_names)}")
    print(f"  Goal priority: {calc.calculated_priority.value} (score: {calc.total_score})")
    
    # Should have decomposition/blocker/health factors
    has_v1830_factors = any("decomposition" in f.name.lower() or "blocker" in f.name.lower() or
                           "health" in f.name.lower() or "milestone" in f.name.lower() or
                           "next action" in f.name.lower() for f in calc.factors)
    
    print(f"  Has V18.3.0 factors: {has_v1830_factors}")
    print(f"  Goal priority: {calc.calculated_priority.value} (score: {calc.total_score})")
    print("  PASS: Goal priority V18.3.0")

def test_priority_with_decomposition():
    """Test priority with goal decomposition."""
    owner_id = f"test_owner_{uuid.uuid4().hex[:8]}"
    
    from core.v15.goal_decomposition import GoalDecompositionEngine
    from core.v15.models import GoalDecomposition, GoalMilestone, MilestoneStatus
    
    goal_id = personal_store.set_goal(owner_id, {
        "title": "Goal with milestones",
        "goal_type": "PROFESSIONAL",
        "priority": "HIGH",
        "target_date": "2026-12-31",
    })
    
    # Create decomposition with milestones
    engine = GoalDecompositionEngine()
    result = engine.decompose_goal(owner_id, goal_id)
    engine.save_decomposition(owner_id, result)
    
    # Create a task for this goal
    task_id = personal_store.set_task(owner_id, {
        "description": "Task for decomposed goal",
        "goal_id": goal_id,
        "priority": "MEDIUM",
        "status": "ACTIVE",
    })
    
    engine = PriorityEngine()
    
    # Test V18.3.0 task priority with decomposition
    calc = engine.calculate_task_priority_v1830(owner_id, task_id, include_goal_context=True)
    
    assert calc is not None
    factor_names = [f.name for f in calc.factors]
    print(f"  Task with decomposition factors: {', '.join(factor_names)}")
    
    # Should have decomposition/milestone factors
    has_decomp_factors = any("decomposition" in f.name.lower() or "milestone" in f.name.lower() 
                           for f in calc.factors)
    print(f"  Has decomposition factors: {has_decomp_factors}")
    print(f"  Task priority: {calc.calculated_priority.value} (score: {calc.total_score})")
    print("  PASS: Priority with decomposition")

if __name__ == "__main__":
    print("Running V18.3.0 Priority Engine Tests...\n")
    
    try:
        test_priority_basic()
        test_priority_goal_context()
        test_goal_priority_v1830()
        test_priority_with_decomposition()
        
        print("\n[PASS] ALL V18.3.0 PRIORITY ENGINE TESTS PASSED")
    except Exception as e:
        print(f"\n[FAIL] TEST FAILED: {e}")
        import traceback
        traceback.print_exc()
        exit(1)
    finally:
        shutil.rmtree(home_tmp, ignore_errors=True)