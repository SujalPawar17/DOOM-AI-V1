# DOOM V18.2.2 Architecture Report - Feedback-Driven Personalization & Intelligence Learning

## Scope
V18.2.2 extends the V18.2.0/V18.2.1 unified personal context intelligence stack with feedback-driven personalization, bounded adaptive priority adjustments, recommendation effectiveness and failure learning, owner corrections, transparent controls, and a bounded advisory prompt block.

## Existing Foundations Reused
- V15 `PersonalStore`: owner-scoped insights, goals, tasks, projects, execution records, and persisted insight effectiveness/event log.
- V15 `ProactiveInsight` / `InsightType` / `InsightStatus`: canonical insight records.
- V16 `V16PersonalStore`: persisted `learned_preferences`, `execution_lessons`, `user_corrections`, and `memory_feedback`.
- V16.1 `PreferenceLearningEngine`, `FeedbackEngine`, `ExecutionLessonEngine`, `DecayValidationEngine`: existing learning, feedback, lesson extraction, and validation.
- V17 `ContextBuilder`: canonical context assembly and reasoning input.
- `orchestration/conversation/respond.py`: local conversation prompt assembly.
- No parallel store, database migration, paid API, or new runtime dependency was added.

## Data Flows
1. Recommendation feedback:
   `record_recommendation_feedback()` -> `_record_feedback_core()` -> V15 insight `effectiveness` counters + bounded `event_log` (with `event_id`) -> V16 `FeedbackEngine.record_feedback()` -> `_learn_preference_from_insight()` -> V16.1 learned preference.
2. Preference read/adaptive path:
   `_get_learned_recommendation_preferences()` applies owner scope, contextual TTL, sanitized display text, deterministic confidence/status metadata -> `_get_eligible_adaptive_preferences()` requires explicit owner preference or a repeated/confirmed inferred pattern -> `_collect_adaptive_adjustments()` applies signal weights, clamped to `+/-0.15` -> priority intelligence output.
3. Failure lessons:
   rejected/ignored feedback event logs (plus matching owner corrections) -> `learn_from_recommendation_failures()` -> bounded `ExecutionLesson` records with `lesson_scope=recommendation`, `verified=False`, zero execution counts.
4. Corrections/controls:
   `apply_owner_correction()` -> V16 `learn_from_correction()` (supersede old preference, create explicit corrected preference) and correction evidence metadata -> `disable_preference()` / `reset_personalization()` soft-archive active preferences while retaining history.
5. Prompt path:
   `get_personalization_prompt_block()` -> bounded read-only `<personalization_context advisory="true">` block -> appended to `respond.py` `extras`; FAST mode returns an empty string.

## Deterministic Policy
- Confidence: `clamp(0.4 + 0.15 * (observations - 1) - confidence_penalty, 0.1, 0.95)`.
- Status thresholds for inferred preferences: `REPEATED` requires observations >= 3 and confidence >= 0.6; `CONFIRMED` requires observations >= 4 and confidence >= 0.8.
- Adaptive eligibility: inferred preferences require observations >= 2, confidence >= 0.5, and status `REPEATED`/`CONFIRMED`; explicit/correction preferences are eligible from observations >= 1.
- Signal weights: accepted `+0.10`, rejected `-0.12`, modified `-0.04`, ignored `-0.05`, confirmed/verified `+0.15`, explicit `+0.10`, correction `0.00`.
- Conflict penalty: `+0.15` to `confidence_penalty` for opposite-polarity inferred preferences in the same target/insight conflict group; marks `review_required`; explicit owner preferences are never weakened.
- Contextual TTLs: SESSION 1 day, GOAL 14 days, PROJECT 30 days; CONFIRMED cutoff is 2x TTL. Explicit owner preferences are protected from automatic decay.
- All preference keys include base hint, target scope, insight type, and signal; different targets/types do not collapse into generic global preferences.

## Safety Invariants
- All lookups and writes are owner-scoped.
- Recommendation feedback is inferred evidence only: new inferred preferences always use `explicit=False` and never become explicit owner declarations.
- Recommendation acceptance is not treated as verified success. Recommendation-failure lessons are explicitly unverified (`verified=False`, `execution_count=0`, `execution_ids=[]`) and are surfaced with a review action, not an execution-application action.
- Free-text feedback, preference display, correction, and prompt output pass through a local sanitizer that redacts secret-like assignments and bounds length.
- Personalization prompt context is advisory, read-only, bounded, and explicitly states it never authorizes actions or overrides safety/approval/Cost Guard.
- V18.2.2 never modifies tasks, executes actions, changes approvals, or bypasses Cost Guard.

## Integration Points
- `core/v17/context_builder.py`: implementation of feedback, preferences, adaptive adjustment, decay, controls, failure lessons, transparency, and prompt block.
- `orchestration/conversation/respond.py`: minimal append of the prompt block to `extras` after existing personalization instruction; local `ReasoningMode` fallback prevents NameError while preserving existing routing blocks.
