# DOOM V18.2.2 Test Results

## Environment
- Windows PowerShell, `.venv\Scripts\python.exe` (Python 3.11.8)
- Isolated temp V15/V16 stores used by V18.2.2 tests; no production store writes.

## Commands and Results

### V18.2.2 focused suite
Command:
```
.venv\Scripts\python.exe test_v18_2_2_personalization.py
```
Result: PASS (11/11 tests)
- test_feedback_effectiveness_and_sanitization
- test_feedback_types_and_ignored_signal
- test_repeated_threshold_confidence_and_adaptive_bound
- test_explicit_preference_prompt_block_and_controls
- test_conflict_penalty_protects_explicit_owner_preferences
- test_contextual_decay_and_explicit_protection
- test_owner_isolation_and_restart_persistence
- test_correction_supersedes_and_transparency
- test_recommendation_failure_lessons_unverified
- test_correction_linked_failure_lesson
- test_respond_integration_source_wiring

### Existing V18.2 focused suites (regression)
Commands:
```
.venv\Scripts\python.exe test_v18_2_context_builder.py
.venv\Scripts\python.exe test_v18_2_reasoning_engine.py
.venv\Scripts\python.exe test_v18_2_1_proactive.py
.venv\Scripts\python.exe test_v18_2_1_comprehensive.py
```
Result: PASS, exit codes `0 0 0 0`
- V18.2.0 ContextBuilder: 9 PASS
- V18.2.0 ReasoningEngine: 5 PASS
- V18.2.1 Proactive: 4 PASS
- V18.2.1 Comprehensive: 6 PASS

### V18 regression
Command:
```
.venv\Scripts\python.exe test_v18_regression.py
```
Result: PASS ("All regression tests PASSED").

### V18.1 evidence audit (existing, unrelated failures)
Command:
```
.venv\Scripts\python.exe test_v181_evidence_audit.py
```
Observed result: 10/15 checks PASS. Failures were in unrelated existing areas (`VoiceEngine.generate`, `TaskEngine.create_task` signature, mute consistency, string/bool concatenation, baseline tag check), not V18.2.2 logic; no V18.2.2 test failed.

## What the V18.2.2 Tests Verify
- Feedback counters/event log persistence, unique event IDs, sanitization of reason/evidence, unknown feedback rejection, evidence requirement for verified feedback, dismissed rejection.
- `IGNORED` maps to negative inferred signal; inferred feedback never becomes explicit.
- Confidence/status progression (`0.4 -> 0.55 -> 0.7 REPEATED -> 0.85 CONFIRMED`), adaptive bound `+/-0.15`, no adaptive adjustment after one observation.
- Explicit preference creation, prompt-block content and length bounds, FAST empty behavior, disable and reset soft-archive semantics.
- Conflict penalties apply to inferred preferences and leave explicit preference confidence/status unchanged.
- Contextual TTL decay marks expired inferred preference `STALE` while explicit owner preference remains `EXPLICIT` and active.
- Owner isolation and restart persistence across fresh V15/V16 store instances.
- Owner correction supersedes old preference, creates explicit corrected preference, and transparency output exposes counts yet redacts secrets.
- Recommendation-failure threshold, idempotent merge without evidence inflation, unverified flags/zero execution counts, proactive labeling/review action, execution-outcome merge, and correction-linked failure lessons.
- Conversation prompt integration wiring and local `ReasoningMode` fallback presence.
