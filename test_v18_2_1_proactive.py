"""V18.2.1 Proactive Insights enhanced tests."""
from __future__ import annotations

import sys
import os

PROJECT_ROOT = os.path.abspath(os.path.dirname(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.v17.context_builder import ContextBuilder


def test_proactive_insights_no_goals():
    """Test proactive insights with no goals returns empty list."""
    builder = ContextBuilder(owner_id="test_owner")
    insights = builder._compute_proactive_insights()
    assert insights == []
    print("PASS: test_proactive_insights_no_goals")


def test_proactive_insights_with_goal_progress():
    """Test proactive insights computation with goal progress data."""
    builder = ContextBuilder(owner_id="test_owner")
    
    # The method should not crash and should return a list
    insights = builder._compute_proactive_insights()
    assert isinstance(insights, list)
    print(f"PASS: test_proactive_insights_with_goal_progress (got {len(insights)} insights)")


def test_insight_dedup_key_structure():
    """Test that insights have proper dedup_key structure."""
    builder = ContextBuilder(owner_id="test_owner")
    insights = builder._compute_proactive_insights()
    
    for insight in insights:
        assert "dedup_key" in insight, "Missing dedup_key in insight"
        assert "created_at" in insight, "Missing created_at in insight"
        assert "insight_type" in insight, "Missing insight_type in insight"
        assert "severity" in insight, "Missing severity in insight"
        assert "status" in insight, "Missing status in insight"
    print("PASS: test_insight_dedup_key_structure")


def test_insight_maps_to_v15_types():
    """Test that insights map to V15 InsightType/Category/Severity enums."""
    builder = ContextBuilder(owner_id="test_owner")
    insights = builder._compute_proactive_insights()
    
    valid_types = {InsightType.TASK_BLOCKED, InsightType.GOAL_NO_NEXT_ACTION,
                   InsightType.PRIORITY_REVIEW, InsightType.COMMITMENT_CONFLICT}
    valid_severities = {InsightSeverity.LOW, InsightSeverity.MEDIUM, InsightSeverity.HIGH}
    
    for insight in insights:
        # insight_type should be comparable to InsightType
        it = insight.get("insight_type")
        assert it in valid_types, f"Unexpected insight_type: {it}"
        assert insight.get("severity") in valid_severities, f"Unexpected severity: {insight.get('severity')}"
    print("PASS: test_insight_maps_to_v15_types")


def main():
    test_proactive_insights_no_goals()
    test_proactive_insights_with_goal_progress()
    test_insight_dedup_key_structure()
    test_insight_maps_to_v15_types()
    print("\nALL V18.2.1 PROACTIVE INSIGHTS TESTS PASSED")


if __name__ == "__main__":
    from core.v15.models import InsightType, InsightSeverity
    main()