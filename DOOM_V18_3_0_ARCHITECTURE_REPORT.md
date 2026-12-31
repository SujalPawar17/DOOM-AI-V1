# DOOM V18.3.0 Architecture Report

## Executive Summary

V18.3.0 extends the DOOM Personal Intelligence Core with goal-oriented execution and outcome intelligence capabilities. Building on the V18.2.2 foundation (V15-V17 personal intelligence, V18.2.0/2.1 goal/priority intelligence, V18.2.2 feedback-driven personalization), V18.3.0 adds:

1. **Goal Decomposition** - Structured breakdown of high-level goals into milestones and actionable tasks
2. **Goal-Aware Priority Engine** - Priority calculations incorporating goal context, decomposition progress, blockers, and milestone deadlines
3. **Execution Coordination** - Integration with canonical ActionEngine for plan creation, approval, execution, and verification
4. **Outcome Intelligence** - Evidence-based outcome tracking distinguishing intent from verified results
5. **Conversational Integration** - Natural language handlers for goal management
6. **Proactive Goal Intelligence** - Milestone risk detection, decomposition gaps, outcome risk analysis

## Architecture Overview

### Core Components

```
core/v15/
├── models.py                    # Extended with GoalDecomposition, GoalMilestone, Outcome tracking
├── store.py                     # GoalDecomposition, GoalMilestone persistence
├── goal_decomposition.py        # GoalDecompositionEngine - milestone generation
├── goal_execution.py            # GoalExecutionCoordinator - lifecycle orchestration
├── outcome_intelligence.py      # OutcomeIntelligenceEngine - evidence-based verification
├── priority.py                  # Enhanced with goal-aware priority factors
├── goal_progress.py             # Progress tracking with milestones
├── intelligence.py              # Goal blockers, dependency tracking
├── proactive.py                 # V18.3.0 goal-specific insight detection
├── conversation.py              # V18.3.0 goal-oriented conversation handlers
├── execution_engine.py          # ExecutionEngine with V18.3.0 integration
└── models.py                    # Extended V15 models
```

### Data Flow

```
User Request
    ↓
personal_intelligence_triage (V18.3.0 triggers)
    ↓
GoalDecompositionEngine → GoalDecomposition + Milestones
    ↓
PriorityEngine (goal-aware) → Prioritized tasks
    ↓
GoalExecutionCoordinator → ExecutionPlan
    ↓
Validation → Approval → ActionEngine Execution
    ↓
VerificationEngine → OutcomeIntelligenceEngine
    ↓
Learning Engines (Preference, Pattern, Execution Lessons)
    ↓
Response + Proactive Insights
```

## New Data Models

### GoalDecomposition
```python
@dataclass
class GoalDecomposition:
    decomposition_id: str
    goal_id: str
    owner_id: str
    title: str
    summary: str
    milestones: List[GoalMilestone]
    suggested_tasks: List[Dict]
    dependencies: List[Dict[str, str]]
    status: str  # DRAFT, APPROVED, IN_PROGRESS, COMPLETED
    confidence: float
    created_by: str
    created_at: float
    updated_at: float
```

### GoalMilestone
```python
@dataclass
class GoalMilestone:
    milestone_id: str
    goal_id: str
    title: str
    description: str
    status: MilestoneStatus  # PENDING, IN_PROGRESS, COMPLETED, BLOCKED, SKIPPED
    order: int
    target_date: Optional[str]
    completed_at: Optional[float]
    completion_evidence: str
    task_ids: List[str]
    depends_on_milestone_ids: List[str]
    evidence_items: List[str]
    confidence: float
```

### Outcome Tracking
```python
class OutcomeStage(Enum):
    PLAN_CREATED, TASK_STARTED, ACTION_REQUESTED,
    ACTION_EXECUTED, EXECUTION_VERIFIED,
    GOAL_PROGRESS_CONFIRMED, GOAL_COMPLETED_VERIFIED

@dataclass
class Evidence:
    evidence_id: str
    evidence_type: EvidenceType  # TOOL_OUTPUT, FILE_EXISTS, TEST_PASS, etc.
    description: str
    raw_data: Dict
    collected_at: float
    collected_by: str
    confidence: float
```

## Integration Points

### V15 Goal/Task/Project Models
- Extended with `sub_goal_ids`, `depends_on_goal_ids`, `next_action`, `progress_evidence_items`, `blockers`, `health_score`, `completion_verified`
- Tasks linked to goals via `goal_id`, milestones via `milestone_id`

### V15 Priority Engine
- New weights: `GOAL_DECOMPOSITION_WEIGHT=5`, `BLOCKER_WEIGHT=5`, `MILESTONE_DEADLINE_WEIGHT=3`, `NEXT_ACTION_WEIGHT=3`
- Goal decomposition progress, blockers, milestone deadlines, next actionable step urgency

### V15 Execution Engine
- `track_execution_outcome()` → `OutcomeIntelligenceEngine.track_execution_outcome()`
- `verify_goal_completion()` → Evidence-based verification

### V16 Adaptive Learning
- `ExecutionLessonEngine` extracts lessons from verified outcomes
- `FeedbackEngine` records outcome feedback
- `PreferenceLearningEngine` learns from goal interactions

### V15 Proactive Engine
- New detection categories: `_detect_goal_milestone_risk`, `_detect_goal_decomposition_gaps`, `_detect_goal_outcome_risk`

### Dashboard API
New endpoints: `/goal_decompositions`, `/goal_decompose`, `/goals/{id}/decomposition`, `/goals/{id}/milestones`, `/milestones/update`, `/goals/{id}/progress`, `/goals/verify`, `/goals/{id}/outcome`, `/outcome_insights`, `/outcome_summary`, `/milestones/update`

## Security & Reliability

- **HARD $0**: All V18.3.0 components use LOCAL_FREE resources only
- **Owner Isolation**: All stores scoped by `owner_id`
- **Authorization**: Execution plans require V14 approval; V14.3.3 single-use grants
- **Verification**: Independent evidence required for goal completion (no auto-verify from tool success)
- **No Parallel Engines**: Reuses V15/V16/V17 infrastructure
- **Audit Trail**: All decisions recorded in V14 security audit

## Backward Compatibility

- All new fields have default values
- Existing V15/V16/V17/V18.2.x code continues to work unchanged
- No database migrations required
- No new dependencies

## Deployment Requirements

- Python 3.11+
- Existing V15/V16/V17 dependencies
- Optional: PostgreSQL for production (JSON fallback works offline)
- No new infrastructure required