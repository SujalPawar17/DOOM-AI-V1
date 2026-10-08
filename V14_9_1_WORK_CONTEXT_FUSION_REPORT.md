# DOOM V14.9.1 — Work Context wired into the Reasoning Context: Implementation Report

**Date:** 2026-10-09 · **Branch:** DOOM-V14-2 · **Base:** `401b04a` (`V14.9-FREEZE`)

## 1. Problem

V14.9 built the Work Context foundation but deliberately left it unconnected to reasoning: a
question like "how's my work going?" (anything *not* matching the exact deterministic triage
phrasings) still went to the local model with zero awareness of what the owner is actually doing.

## 2. Audit finding that shaped the design

Tracing the real data flow (not assumed) revealed that **DOOM has two separate context-injection
mechanisms, not one**:

- **V10 Context Fusion** (`core/v10/context_fusion.py` `fuse_context`) feeds Goal Understanding /
  Reasoning / Decision / Planning. Its `context` parameter has an existing, tested, documented
  contract (`DOOM_MASTER_AUTONOMOUS_DEVELOPMENT_SPEC.md` §6.6: "Caller context is lowest precedence,
  scalar-only, privacy-filtered, bounded"), confirmed in code (`context_fusion.py` lines ~232-270:
  per-key protected-prefix filtering, secret-pattern masking, `MAX_CALLER_CONTEXT_KEYS`, scalar-type
  check) and in existing tests (`test_caller_context_cannot_override_protected_keys`,
  `..._values_masked_and_bounded`).
- **The RESPOND path** (`orchestration/conversation/respond.py execute_respond`) is what actually
  builds the text the local model reads for a conversational (non-plan) answer. For V12 — the
  orchestrator DoomOS actually uses — `ResponseIntelligence._informational()` calls
  `generate_answer()`, a `@staticmethod` that builds a **fresh** `GoalPlan`/`PlanStep` from scratch
  and calls `execute_respond()` directly. It does not read `FusedContext` at all.

**Consequence:** feeding Work Context only into V10 Context Fusion would satisfy "enters the fused
context" literally but would be functionally inert for the actual visible behaviour the task's
examples describe (a model answer that reflects current work), because that text comes from a
completely separate code path. Conversely, only touching the RESPOND path would skip the planning
pipeline, which does legitimately benefit from knowing current work for stages that reach execution
(e.g. "save a note about what I'm working on"). **Both integration points are implemented**, each
small and additive, both calling one shared renderer so the logic is written once.

No conflict was found between Work Context's own internal precedence and Context Fusion's
caller-context precedence: Work Context resolves its OWN evidence conflicts (USER > IDE/GIT > ...)
internally, before rendering; by the time a single resolved string reaches `fuse_context`, it is
one opaque caller-supplied fact, subject to V10's *separate* "caller context is lowest precedence
relative to DOOM's own sources" rule. The two precedence systems operate at different layers and do
not interact.

## 3. What was verified before implementing

Ran the baseline suites this change could plausibly affect, before writing a line: `test_v10_1_
context_fusion.py` (15), `test_v11_8_end_to_end_integration.py` (24), `test_v12_1_response_
intelligence.py` (23), `test_v14_9_work_context.py` (34) — 96/96 green, confirming the starting
point was clean.

## 4. Integration implemented

```
core/v14/work_context.py        + compact_line() -> one scalar string (Context Fusion's caller-
                                   context slot) and render_prompt_block() -> labeled, evidence-
                                   tagged, truthfulness-noticed block (the RESPOND prompt). Both
                                   read the SAME snapshot through one shared _label_pairs()/
                                   _evidence_sources() helper. "" from either when nothing is known.
core/v12/doom_os.py             DoomOS._caller_context(source): {"input_source": source} + a
                                 "work_context" key (scalar string) ONLY when something is known.
                                 Replaces the inline dict literal at the single handle_text() call
                                 site. Goes through V10's existing, UNMODIFIED caller-context
                                 handling verbatim.
orchestration/conversation/     execute_respond(): one new, independent block appended to the
  respond.py                    existing `extras` list (same list the conversation-thread block
                                 already uses) -- purely additive, does not touch the situation/
                                 safe_context relevance gates at all.
```

Confirmed empirically (not just unit-tested) against the real V12 pipeline:
- `DoomOS._caller_context("text")` with a set task returns `{"input_source": "text", "work_context":
  "activity=DEVELOPMENT; current task=the dashboard; evidence=USER"}`; with nothing known, exactly
  `{"input_source": "text"}` (byte-identical to pre-change behaviour).
- Running a full cycle through `V118TestBase.run_cycle(context=DoomOS._caller_context(...))` shows
  `fused.context["work_context"]` present with `fused.provenance["work_context"].source ==
  "caller_context"` — the existing V10 mechanism accepted it with no modification.
- Running a real conversational turn through the V12 orchestrator with a `CaptureModel` (a real
  `OllamaProvider` subclass that records the exact `system_prompt` argument) shows the model's
  actual prompt contains the labeled `<work_context>` block with the truthfulness notice, exactly as
  designed, when Work Context is known — and is **absent** (not even an empty tag) when nothing is
  known.

**No refresh added to the hot path.** Neither renderer calls `refresh_from_ide()` — they render
whatever is already in the store (kept fresh by the dashboard's `GET /api/work_context` and by the
deterministic triage queries). Adding a PowerShell + git subprocess round-trip to every single
conversational turn was judged a worse trade-off than occasionally-stale data; documented, not
hidden.

## 5. Precedence and evidence

Preserved exactly as V14.9 defined it (`USER > {IDE,GIT} > DOOM_TASK > {MEMORY,SYSTEM} > INFERENCE`)
— nothing in this phase changes `WorkContextStore.update_field`. The renderers only ever show the
field that already won that resolution; a losing (overridden) source never appears, and its label
never leaks into the `Evidence:` line (`test_7_same_field_conflict_resolves_by_precedence_and_only_
the_winner_is_rendered`). Different fields naming apparently different things (an explicit task vs.
an IDE-reported workspace) are not reconciled into one claim — both are shown, each under its own
evidence label, truthfully (`test_7_different_fields_both_shown_truthfully_not_merged_or_hidden`).
`project` is still rendered by nothing (no source populates it yet, matching V14.9's documented
limitation); a test pins this so it fails loudly if a future change tries to silently start
fabricating it.

## 6. Truthfulness

Two independent layers, both verified:
1. **Prompt-level reinforcement** (new, soft): `WORK_CONTEXT_TRUTHFULNESS_NOTICE` explicitly tells the
   model not to convert the block into a claim of completed/modified/created work or a completion
   percentage — reinforcing, not replacing, the existing `SITUATION_DATA_NOTICE`/`CONTEXT_DATA_
   NOTICE` ("never claim you performed an action... do not invent missing facts").
2. **Deterministic post-hoc guard** (existing, unmodified, authoritative): `core/v12/response_
   intelligence.py`'s `claims_unexecuted_action`-backed `validate()` (V14.7.8) runs on whatever text
   the model actually produces, regardless of what was in the prompt. Proven directly: a
   `CaptureModel` was made to ignore the notice and answer "Based on your git changes, I've completed
   the authentication module and it's 80% done" — the guard still replaced it with the exact
   established `_NO_ACTION_TAKEN` text (`test_14_a_model_that_ignores_the_notice_is_still_caught`).

## 7. Security verification

- `test_11_12_setting_and_rendering_work_context_calls_no_authorization_or_executor_code`: patched
  `orchestration.authorization.stash_pending_plan` and `orchestration.executor.execute_plan` to raise
  if called; setting/rendering Work Context never triggers either.
- `test_11_source_grep_...`: `"work_context"` does not appear anywhere in `core/cost_guard/guard.py`,
  `orchestration/authorization.py`, or `orchestration/executor.py`.
- `test_12_a_conversational_turn_with_work_context_executes_nothing`: a real conversational cycle
  with Work Context present still shows `self.spy.calls == []` and `executed == False`.
- `test_13_work_context_present_does_not_grant_or_skip_approval_for_a_real_plan`: a real MEDIUM-risk,
  approval-required plan, run with Work Context present in the caller context, still returns
  `APPROVAL_REQUIRED` and still executes nothing — Work Context cannot substitute for, skip, or
  pre-approve anything.
- No new network egress, no new secrets, no new paid service. HARD $0 unaffected.

## 8. Testing

New file: **`test_v14_9_1_work_context_fusion.py`, 22 tests**, covering all 15 required scenarios
(no Work Context / unchanged shape; Work Context reaching the real model prompt and real
`FusedContext`; the 3 deterministic query phrasings proven to still never touch the model;
explicit task + IDE together; same-field precedence conflict renders only the winner;
different-field "conflict" shown truthfully, not merged; unknown IDE fields simply absent, never a
placeholder; "project" never fabricated even if something tries to set it; RESEARCH activity
correctly labeled, not defaulted to DEVELOPMENT; no authorization/execution/approval coupling in
three independent ways; the truthfulness guard still authoritative against a model that ignores the
new notice; and three separate confirmations that nothing changes when Work Context is empty).

**Manual mutation testing**, same project convention as V14.7.8/V14.8.3/V14.9 (no mutation-testing
dependency exists in the repo): 3 mutations applied, confirmed to break the relevant test(s), then
reverted and re-verified green.

| # | Mutation | Result |
|---|---|---|
| 1 | Remove the `work_context` key from `DoomOS._caller_context` | 1/22 failed (`test_2_...also_reaches_v10_context_fusion`) |
| 2 | Remove the new block from `execute_respond`'s `extras` | 1/22 failed (`test_2_...reaches_the_actual_model_prompt`) |
| 3 | Remove the `if not pairs: return ""` guard in `render_prompt_block` | 1/22 failed (`test_1_no_work_context_block_and_unchanged_caller_context_shape` — an **empty** `<work_context>…</work_context>` tag leaked into the prompt with nothing in it) |

## 9. Regression

Focused: 22/22 (new) + 34/34 (V14.9 foundation, re-run clean) = 56/56.

Directly-touched-file consumers and the broader V12/V13/V14 surface, all re-run clean after this
change: `test_v10_1_context_fusion.py` (15), `test_v11_8_end_to_end_integration.py` (24),
`test_v12_1_response_intelligence.py` (23), `test_v12_2_adaptive_learning.py` (25), `test_v12_4_
multimodal_context.py` (16), `test_v12_5_computer_interaction.py` (20), `test_v12_6_realtime_
runtime.py` (14), `test_v12_7_proactive_assistant.py` (15), `test_v13_1_production_os.py` (9),
`test_v13_5_unified_integration.py` (4), `test_v14_7_3_feature_parity.py` (25 + 71 subtests),
`test_v14_7_8_truthfulness_hardening.py` (46), `test_v14_8_voice.py` (31), `test_v14_8_triage_ui.py`
(36 + 41 subtests), `test_v14_8_postfreeze.py` (25), `test_v14_8_2_live_defects.py` (40),
`test_v14_8_router_policy.py` (54), `test_doom_unified_os.py` (12). Security/identity/approval suites
(`test_v14_1_security.py` ... `test_v14_6_final_audit.py`) and the full serial regression: see
section 10.

## 10. Full regression

Security/identity/approval suites (`test_v14_1_security.py` ... `test_v14_6_final_audit.py`), all
re-run directly: 44+38+43+39+55+49+17+16 = **301 passed** (+ subtests), 0 regressions.

`tools/serial_regression.py` (the authoritative gate):

```
TOTALS: {'passed': 1967, 'failed': 14, 'skipped': 8, 'error': 0} across 98 suites
(baseline: {'passed': 1967, 'failed': 14, 'skipped': 8, 'error': 0, 'suites': 98})
NEW FAILURES (0): []
FIXED KNOWN (0): []
```

Identical to the registered baseline — 0 new failures, 0 newly fixed. Combined with section 9's
focused/integration runs, every suite this change could plausibly touch was actually run, not
assumed.

## 11. Limitations (carried over or newly surfaced)

- Still no refresh on the hot conversational path (by design — see §4); Work Context shown to the
  model can be stale relative to the literal current instant if nothing has refreshed it recently.
- `project` still has no source; still never rendered, by design.
- Only VS Code is supported as an IDE source (unchanged from V14.9).
- Context Fusion's 16-key, scalar-only, protected-prefix caller-context bound was not changed or
  tested beyond the one new key this phase adds; it was exercised, not modified.

## 12. Files changed

- Modified: `core/v14/work_context.py` (+2 renderer functions, shared helpers), `core/v12/doom_os.py`
  (`_caller_context` helper, one call-site change), `orchestration/conversation/respond.py` (one new
  block in the existing `extras` list).
- New: `test_v14_9_1_work_context_fusion.py` (22 tests), `V14_9_1_WORK_CONTEXT_FUSION_REPORT.md`.
- Not touched: `core/v10/context_fusion.py`, `core/v12/multimodal.py` (`compose_caller_context`),
  `orchestration/situation/*`, `orchestration/conversation/safe_context.py`, Cost Guard, authorization,
  the executor, the truthfulness guard itself, the dashboard UI, V9 voice, STT.
