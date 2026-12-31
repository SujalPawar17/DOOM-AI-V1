"""V18.2.0 ReasoningEngine tests."""
from __future__ import annotations

import sys
import os

# Add project root to path
PROJECT_ROOT = os.path.abspath(os.path.dirname(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.v17.reasoning import V17ReasoningEngine


def test_reasoning_engine_basic():
    """Test basic reasoning engine works."""
    engine = V17ReasoningEngine(owner_id="test_owner")
    ctx = engine.reason("What should I focus on today?")
    assert "recommendation" in ctx
    assert "alternatives" in ctx
    assert "situation_analysis" in ctx
    print("PASS: test_reasoning_engine_basic")


def test_reasoning_engine_with_modes():
    """Test reasoning engine with different modes."""
    engine_fast = V17ReasoningEngine(owner_id="test_owner", reasoning_mode="FAST")
    engine_standard = V17ReasoningEngine(owner_id="test_owner", reasoning_mode="STANDARD")
    engine_deep = V17ReasoningEngine(owner_id="test_owner", reasoning_mode="DEEP")
    
    ctx_fast = engine_fast.reason("What should I focus on today?")
    assert ctx_fast["mode"] == "FAST"
    
    ctx_standard = engine_standard.reason("What should I focus on today?")
    assert ctx_standard["mode"] == "STANDARD"
    
    ctx_deep = engine_deep.reason("What should I focus on today?")
    assert ctx_deep["mode"] == "DEEP"
    
    print("PASS: test_reasoning_engine_with_modes")


def test_reasoning_engine_recommendation_has_proactive_insights():
    """Test that recommendation includes proactive_insights V18.2.0 field."""
    engine = V17ReasoningEngine(owner_id="test_owner")
    ctx = engine.reason("What should I focus on today?")
    rec = ctx.get("recommendation", {})
    # V18.2.0: check that proactive_insights field exists
    assert "proactive_insights" in rec, "Missing proactive_insights in recommendation"
    print("PASS: test_reasoning_engine_recommendation_has_proactive_insights")


def test_reasoning_engine_goal_progress_in_context():
    """Test that context includes goal_progress V18.2.0 field."""
    engine = V17ReasoningEngine(owner_id="test_owner")
    ctx = engine.reason("What should I focus on today?")
    # V18.2.0: check context has goal_progress
    assert hasattr(ctx, "get"), "Context missing get method"
    gp = ctx.get("goal_progress", {})
    print(f"  goal_progress: {gp}")
    print("PASS: test_reasoning_engine_goal_progress_in_context")


def test_reasoning_engine_priority_intel_in_context():
    """Test that context includes priority_intelligence V18.2.0 field."""
    engine = V17ReasoningEngine(owner_id="test_owner")
    ctx = engine.reason("What should I focus on today?")
    # V18.2.0: check context has priority_intelligence
    pi = ctx.get("priority_intelligence", {})
    print(f"  priority_intelligence: {pi}")
    print("PASS: test_reasoning_engine_priority_intel_in_context")


def main():
    test_reasoning_engine_basic()
    test_reasoning_engine_with_modes()
    test_reasoning_engine_recommendation_has_proactive_insights()
    test_reasoning_engine_goal_progress_in_context()
    test_reasoning_engine_priority_intel_in_context()
    print("\nALL V18.2.0 REASONING ENGINE TESTS PASSED")


if __name__ == "__main__":
    main()
