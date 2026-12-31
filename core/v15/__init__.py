"""DOOM V15.0/15.1/15.2/15.3 — Personal Intelligence Core package."""

from core.v15.daily_planning import DailyPlanner, DailyPlan
from core.v15.deadline import DeadlineEngine, DeadlineIntelligence
from core.v15.goal_progress import GoalProgressEngine, GoalProgress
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
from core.v15.intelligence import PersonalIntelligenceEngine
from core.v15.priority import PriorityEngine, PriorityCalculation
from core.v15.conversation import personal_intelligence_triage, record_personal_fact, get_personal_context_dict
from core.v15.store import personal_store
from core.v15.weekly_review import WeeklyReviewEngine, WeeklyReview
from core.v15.execution import (
    ExecutionAction, ExecutionPlan, ExecutionRecord, PlanModification,
    PlanStatus, RiskLevel, ActionCategory, VerificationStrategy,
    create_plan_id, create_action_id, create_record_id, create_modification_id,
)
from core.v15.execution_engine import (
    ControlledExecutionEngine, VerificationEngine, get_execution_engine,
    create_execution_plan, execute_plan_with_approval, verify_execution,
)
from core.v15.proactive import (
    ProactiveIntelligenceEngine, InsightStatus, InsightCategory,
    InsightSeverity, DailyBriefing, WeeklyBriefing,
    get_proactive_engine,
)
from core.v15.models import (  # noqa: F401
    PersonalProfile, PersonalGoal, PersonalProject, PersonalTask,
    PersonalDecision, PersonalDate, ProactiveInsight, PersonalContext,
    EvidenceSource, ItemStatus, ItemPriority, GoalType, TaskSource,
    DateType, DecisionStatus, InsightType, InsightCategory,
    InsightSeverity, InsightStatus,
    GoalDecomposition, GoalMilestone, MilestoneStatus,
)

__all__ = [
    # V15.0
    "PersonalIntelligenceEngine",
    "personal_intelligence_triage",
    "record_personal_fact",
    "get_personal_context_dict",
    "personal_store",
    "PersonalProfile",
    "PersonalGoal",
    "PersonalProject",
    "PersonalTask",
    "PersonalDecision",
    "PersonalDate",
    "ProactiveInsight",
    "PersonalContext",
    "EvidenceSource",
    "ItemStatus",
    "ItemPriority",
    "GoalType",
    "TaskSource",
    "DateType",
    "DecisionStatus",
    "InsightType",
    # V15.1
    "PriorityEngine",
    "PriorityCalculation",
    "DailyPlanner",
    "DailyPlan",
    "GoalProgressEngine",
    "GoalProgress",
    "DeadlineEngine",
    "DeadlineIntelligence",
    "WeeklyReviewEngine",
    "WeeklyReview",
    # V15.2
    "ExecutionAction",
    "ExecutionPlan",
    "ExecutionRecord",
    "PlanModification",
    "PlanStatus",
    "RiskLevel",
    "ActionCategory",
    "VerificationStrategy",
    "ControlledExecutionEngine",
    "VerificationEngine",
    "get_execution_engine",
    "create_execution_plan",
    "execute_plan_with_approval",
    "verify_execution",
    "create_plan_id",
    "create_action_id",
    "create_record_id",
    "create_modification_id",
    # V15.3
    "ProactiveIntelligenceEngine",
    "InsightStatus",
    "InsightCategory",
    "InsightSeverity",
    "DailyBriefing",
    "WeeklyBriefing",
    "get_proactive_engine",
    # V18.3.0
    "GoalDecomposition",
    "GoalMilestone",
    "MilestoneStatus",
    # V18.3.0 Outcome Intelligence
    "OutcomeIntelligenceEngine",
    "OutcomeStage",
    "OutcomeStatus",
    "EvidenceType",
    "Evidence",
    "OutcomeClaim",
    "OutcomeVerification",
    "GoalOutcomeSummary",
    "track_execution_outcome",
    "verify_goal_completion",
    "get_goal_outcome_summary",
    "get_outcome_insights",
]
