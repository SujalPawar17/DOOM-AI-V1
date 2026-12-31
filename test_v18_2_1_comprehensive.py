"""V18.2.1 comprehensive tests for Proactive Intelligence Engine."""
from __future__ import annotations

import sys
import os

PROJECT_ROOT = os.path.abspath(os.path.dirname(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.v17.context_builder import ContextBuilder
from core.v15.models import InsightType, InsightSeverity, InsightStatus, InsightCategory
from core.v17.models import ReasoningContext


def test_proactive_insights_no_goals():
    """Test proactive insights with no goals returns empty list."""
    builder = ContextBuilder(owner_id="test_owner")
    insights = builder._compute_proactive_insights()
    assert insights == []
    print("PASS: test_proactive_insights_no_goals")


def test_proactive_insights_dedup_key_structure():
    """Test that insights have proper dedup_key, created_at, and V15 type fields."""
    builder = ContextBuilder(owner_id="test_owner")
    insights = builder._compute_proactive_insights()
    
    for insight in insights:
        assert "dedup_key" in insight, "Missing dedup_key"
        assert "created_at" in insight, "Missing created_at"
        assert "insight_type" in insight, "Missing insight_type"
        assert "category" in insight, "Missing category"
        assert "severity" in insight, "Missing severity"
        assert "status" in insight, "Missing status"
        assert "evidence" in insight, "Missing evidence"
        assert "recommended_action" in insight, "Missing recommended_action"
        assert insight["insight_type"] in {InsightType.TASK_BLOCKED, InsightType.GOAL_NO_NEXT_ACTION,
                                            InsightType.PRIORITY_REVIEW, InsightType.COMMITMENT_CONFLICT}
        assert insight["severity"] in {InsightSeverity.LOW, InsightSeverity.MEDIUM, InsightSeverity.HIGH}
        assert insight["status"] == InsightStatus.DETECTED
        assert insight["category"] in {InsightCategory.DEADLINE_AWARENESS, InsightCategory.PROJECT_HEALTH,
                                        InsightCategory.GOAL_HEALTH, InsightCategory.PRIORITY_INTELLIGENCE,
                                        InsightCategory.COMMITMENT_INTELLIGENCE, InsightCategory.EXECUTION_INTELLIGENCE}
    print("PASS: test_proactive_insights_dedup_key_structure")


def test_insight_lifecycle_methods():
    """Test ContextBuilder insight lifecycle methods work correctly."""
    builder = ContextBuilder(owner_id="test_owner")
    
    # Test that lifecycle methods don't crash on non-existent insights
    dismissed = builder.dismiss_insight("nonexistent_id")
    assert dismissed == False, "dismiss_insight should return False for non-existent"
    
    acknowledged = builder.acknowledge_insight("nonexistent_id")
    assert acknowledged == False, "acknowledge_insight should return False for non-existent"
    
    resolved = builder.resolve_insight("nonexistent_id")
    assert resolved == False, "resolve_insight should return False for non-existent"
    
    print("PASS: test_insight_lifecycle_methods")


def test_insight_types_map_to_v15_enums():
    """Test that generated insights map to valid V15 InsightType/Category/Severity."""
    builder = ContextBuilder(owner_id="test_owner")
    insights = builder._compute_proactive_insights()
    
    valid_types = {InsightType.TASK_BLOCKED, InsightType.GOAL_NO_NEXT_ACTION,
                   InsightType.PRIORITY_REVIEW, InsightType.COMMITMENT_CONFLICT}
    valid_severities = {InsightSeverity.LOW, InsightSeverity.MEDIUM, InsightSeverity.HIGH}
    valid_categories = {InsightCategory.DEADLINE_AWARENESS, InsightCategory.PROJECT_HEALTH,
                        InsightCategory.GOAL_HEALTH, InsightCategory.PRIORITY_INTELLIGENCE,
                        InsightCategory.COMMITMENT_INTELLIGENCE, InsightCategory.EXECUTION_INTELLIGENCE}
    
    for insight in insights:
        it = insight.get("insight_type")
        assert it in valid_types, f"Unexpected insight_type: {it}, valid: {valid_types}"
        assert insight.get("severity") in valid_severities, f"Unexpected severity: {insight.get('severity')}"
        assert insight.get("category") in valid_categories, f"Unexpected category: {insight.get('category')}, valid: {valid_categories}"
        assert insight.get("status") == InsightStatus.DETECTED, f"Unexpected status: {insight.get('status')}"
    print("PASS: test_insight_types_map_to_v15_enums")


def test_reasoning_engine_incorporates_insights():
    """Test that V17ReasoningEngine receives insights in context."""
    from core.v17.reasoning import V17ReasoningEngine
    
    engine = V17ReasoningEngine(owner_id="test_owner")
    ctx = engine.reason("What should I focus on today?")
    
    assert "recommendation" in ctx
    rec = ctx.get("recommendation", {})
    # V18.2.1: recommendation should include proactive_insights field
    assert "proactive_insights" in rec, "Missing proactive_insights in recommendation"
    print("PASS: test_reasoning_engine_incorporates_insights")


def test_context_has_insight_fields():
    """Test that ContextBuilder.build_context includes V18.2.1 insight fields."""
    builder = ContextBuilder(owner_id="test_owner")
    ctx = builder.build_context(mode="STANDARD")
    
    assert hasattr(ctx, "proactive_insights"), "Context missing proactive_insights"
    print("PASS: test_context_has_insight_fields")


def main():
    test_proactive_insights_no_goals()
    test_proactive_insights_dedup_key_structure()
    test_insight_lifecycle_methods()
    test_insight_types_map_to_v15_enums()
    test_reasoning_engine_incorporates_insights()
    test_context_has_insight_fields()
    print("\nALL V18.2.1 COMPREHENSIVE TESTS PASSED")


if __name__ == "__main__":
    main()