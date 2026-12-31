"""V18.2.0 ContextBuilder tests."""
from __future__ import annotations

import sys
import os

# Add project root to path
PROJECT_ROOT = os.path.abspath(os.path.dirname(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.v17.context_builder import ContextBuilder
from core.v17.models import ReasoningContext, ReasoningMode
from core.v15.models import PersonalGoal, ItemStatus, ItemPriority, GoalType


def test_empty_context_build():
    """Test empty context build."""
    builder = ContextBuilder(owner_id="test_owner")
    ctx = builder.build_context(mode="STANDARD")
    assert ctx.mode == "STANDARD"
    assert ctx.goal_progress == {}
    assert ctx.priority_intelligence == {}
    assert ctx.proactive_insights == []
    print("PASS: test_empty_context_build")


def test_fast_mode():
    """Test FAST mode."""
    builder = ContextBuilder(owner_id="test_owner")
    ctx_fast = builder.build_context(mode="FAST")
    assert ctx_fast.mode == "FAST"
    print("PASS: test_fast_mode")


def test_deep_mode():
    """Test DEEP mode."""
    builder = ContextBuilder(owner_id="test_owner")
    ctx_deep = builder.build_context(mode="DEEP")
    assert ctx_deep.mode == "DEEP"
    print("PASS: test_deep_mode")


def test_empty_v15_context_fields():
    """Test _empty_v15_context has new V18.2.0 fields."""
    builder = ContextBuilder(owner_id="test_owner")
    empty = builder._empty_v15_context()
    assert "goal_progress" in empty
    assert "priority_intelligence" in empty
    assert "proactive_insights" in empty
    print("PASS: test_empty_v15_context_fields")


def test_compute_goal_progress_no_goals():
    """Test _compute_goal_progress returns empty dict with no goals."""
    builder = ContextBuilder(owner_id="test_owner")
    progress = builder._compute_goal_progress()
    assert progress == {}
    print("PASS: test_compute_goal_progress_no_goals")


def test_compute_priority_intelligence_no_goals():
    """Test _compute_priority_intelligence returns empty dict with no goals."""
    builder = ContextBuilder(owner_id="test_owner")
    priority = builder._compute_priority_intelligence()
    assert priority == {}
    print("PASS: test_compute_priority_intelligence_no_goals")


def test_compute_proactive_insights_no_goals():
    """Test _compute_proactive_insights returns empty list with no goals."""
    builder = ContextBuilder(owner_id="test_owner")
    insights = builder._compute_proactive_insights()
    assert insights == []
    print("PASS: test_compute_proactive_insights_no_goals")


def test_reasoning_context_direct_instantiation():
    """Test ReasoningContext direct instantiation with new fields."""
    rc = ReasoningContext(
        owner_id="test",
        goal_progress={"g1": {"progress_pct": 75, "status": "in_progress"}},
        priority_intelligence={"g1": {"priority": 1, "urgency": "high"}},
        proactive_insights=[{"type": "goal_blockage", "message": "test"}]
    )
    assert rc.goal_progress == {"g1": {"progress_pct": 75, "status": "in_progress"}}
    assert rc.priority_intelligence == {"g1": {"priority": 1, "urgency": "high"}}
    assert rc.proactive_insights == [{"type": "goal_blockage", "message": "test"}]
    print("PASS: test_reasoning_context_direct_instantiation")


def test_build_context_full_fields():
    """Test build_context returns ReasoningContext with all V18.2.0 fields."""
    builder = ContextBuilder(owner_id="test_owner")
    ctx = builder.build_context(mode="STANDARD")
    assert hasattr(ctx, "goal_progress")
    assert hasattr(ctx, "priority_intelligence")
    assert hasattr(ctx, "proactive_insights")
    assert ctx.goal_progress == {}
    assert ctx.priority_intelligence == {}
    assert ctx.proactive_insights == []
    print("PASS: test_build_context_full_fields")


if __name__ == "__main__":
    test_empty_context_build()
    test_fast_mode()
    test_deep_mode()
    test_empty_v15_context_fields()
    test_compute_goal_progress_no_goals()
    test_compute_priority_intelligence_no_goals()
    test_compute_proactive_insights_no_goals()
    test_reasoning_context_direct_instantiation()
    test_build_context_full_fields()
    print("\nALL V18.2.0 CONTEXT BUILDER TESTS PASSED")
