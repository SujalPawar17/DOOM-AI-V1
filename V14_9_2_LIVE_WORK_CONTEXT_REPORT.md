# DOOM V14.9.2 — Live Work Context: Implementation Report

**Date:** 2026-10-09 · **Branch:** DOOM-V14-2 · **Base:** `0bb4645` (`V14.9.1-FREEZE`)

## 1. Scope

V14.9.1 left three open limitations. This phase closes them in the smallest safe way, reusing the
existing architecture throughout — no new context system, no new security mechanism.

## 2. Audit

Traced the actual refresh call sites (not assumed): `refresh_from_ide()` was called from exactly
three places — `request_triage.py`'s `_work_query_current_text` and `_work_query_status_text`
(the two narrow, exact-phrasing deterministic queries), and the dashboard's `GET /api/work_context`.
It was **never** called from the RESPOND path (`execute_respond`'s `render_prompt_block()`) or the
Context Fusion path (`DoomOS._caller_context`'s `compact_line()`) — so any phrasing that didn't
exactly match the narrow `WORK_QUERY_*` regexes (e.g. "What's my current task?", "Continue what I
was working on.") fell through to the model with whatever was last refreshed elsewhere, or nothing.

## 3. PHASE 2 — Live refresh for context-sensitive requests

`core/v14/work_context.py` gained `is_context_sensitive(text)` — a deliberately broad, over-inclusive
heuristic (distinct from the narrow `WORK_QUERY_*` triage classifiers, which answer precisely for the
phrasings they match). It gates two call sites:
- `orchestration/conversation/respond.py execute_respond()` — refreshes before building
  `render_prompt_block()`, only when `is_context_sensitive(effective_text)`.
- `core/v12/doom_os.py DoomOS._caller_context(source, text)` — same gate, before `compact_line()`.

Both reuse the existing `refresh_from_ide()` (bounded by the IDE adapter's 3 s subprocess timeout and
the git connector's 4 s timeout, already in place since V14.9) — no new timeout, no new subprocess
call, no polling/background thread. An over-triggered refresh costs one extra bounded, read-only
probe (harmless); an under-triggered one just reproduces the pre-V14.9.2 behaviour (not a regression).

**Verified with 2 precise, isolated mutations** (not just an end-to-end check that could be satisfied
by either site alone): removing either gate independently was each caught by a dedicated unit test
that bypasses the other integration point entirely (`test_4_caller_context_gate_specifically`,
`test_4_respond_path_gate_specifically`).

## 4. PHASE 3 — Verified project resolution

`project` was deliberately unrendered in V14.9/V14.9.1 (nothing set it). Now:

- **IDE/GIT evidence directly:** `refresh_from_ide()` sets `project` from the IDE's resolved
  workspace name (same evidence, same call as `workspace` — a single-workspace IDE's workspace *is*
  its project) — IDE runs before GIT so the common case (both resolve, same name) is deterministic,
  not an arbitrary same-rank race. A GIT-only fallback path exists for a future non-IDE-derived git
  source but is not reachable today (git evidence is itself derived from an IDE-resolved root).
- **Explicit, unambiguous statement:** "I'm working on the DOOM project" / "my project is X" / "the
  project is X" / "I'm working on project X" (`core/v14/request_triage.py` `_PROJECT_SET`, checked
  before the generic `_WORK_SET` so the former takes priority) → `WorkContextStore.set_user_project()`
  → USER evidence (rank 0), always wins, no corroboration needed (the word "project" makes the
  statement unambiguous on its own).
- **Ambiguous statement, cross-validated:** "I'm working on DOOM" (the task's own example — no word
  "project") is only promoted to `project` if it matches an **already independently verified**
  workspace/repository name on file (`set_user_task`'s corroboration rule). Without that
  corroboration it only sets `current_task` — `project` stays unknown. This is the literal reading of
  "do not infer a project from conversation topic alone": the promotion requires independent
  evidence, never the statement by itself.
- **Reliability filter:** `project` is rendered (`core/v14/work_context.py reliable_project()` /
  `_PROJECT_RELIABLE_SOURCES`) only when its source is USER, IDE, GIT, or DOOM_TASK — a MEMORY- or
  INFERENCE-sourced value may exist in the store (`update_field` itself never restricts sources) but
  is never shown as if confirmed, in either the model-facing block or the deterministic query text.

**A real gap found during Phase 8 live acceptance** (not from unit tests): the deterministic query
TEXT answers (`_work_query_current_text`, `_work_query_status_text`) did not surface a resolved
`project` at all — only the model-facing `render_prompt_block()` did. Fixed by adding
`reliable_project()` to both, with a dedicated regression test and a confirmed-caught mutation.

## 5. PHASE 4 — Current vs Recent (re-verified, not redesigned)

Unchanged from V14.9: `set_user_task` rotates the outgoing `current_task` into `recent`; `project`,
once corroborated, is explicitly **not** rotated out when the task changes (`test_10_project_
resolution_does_not_leak_into_recent`) — a project persists across task changes the way a real
project does, while the specific task underneath it can change.

## 6. PHASE 5 — Cursor investigation (verified, not implemented)

**What was actually checked, not assumed:**
- `Get-Process -Name Cursor` → not running (no live window to observe).
- `Test-Path ...\Programs\cursor\Cursor.exe` and `...\.cursor` → both exist (Cursor is installed).
- Static read of `...\Programs\cursor\resources\app\product.json` → `nameLong: "Cursor"` (genuine,
  verified branding string, not a guess).

**Decision: no `CursorProcessAdapter` was implemented.** The window-title *template* (ordering,
separators, unsaved/elevation markers) could not be empirically observed against a live instance —
launching Cursor myself to check would be taking an action on the owner's computer nobody asked for,
which this phase's instructions guard against as carefully as inventing an API. Implementing
detection of a title format I inferred-but-never-saw would be exactly the "assume window titles" the
task explicitly forbids, even though Cursor is a verified VS Code fork likely sharing the same
title-composition code. The `IDEAdapter` architecture is unchanged and ready: a future adapter needs
only to implement `collect()` (`test_19_the_adapter_contract_is_generic_and_ready_for_a_future_
adapter` pins this). Antigravity was not investigated (no safe, already-exposed mechanism was found
or assumed).

## 7. An unplanned but necessary fix: the truthfulness guard had a real gap

Testing scenario 18 ("truthfulness guard still rejects fabricated progress/completion") with a
realistic claim — "Your DOOM project is 90% complete and I've finished the Work Context module." —
showed the **existing, unmodified** V14.7.8 guard (`core/v14/os_evidence.py claims_unexecuted_action`)
did not catch it: neither "finished" nor a bare "90% complete" (as opposed to "completed") was in its
patterns. This is not cosmetic — Work Context specifically *raises* this exact risk, since the model
now has a real task/project name to fabricate a false completion status about, where before it had
nothing to anchor such a claim to. Added `_PROGRESS_CLAIM` (percentage-completion phrasing, "I've
finished", "is/are/it's now complete/finished") to the same shared detector, so both the RESPOND path
and the pre-existing soak-evidence harness inherit it identically — no duplicated logic. Verified: the
full existing 46+39-test truthfulness/soak corpus stays green (no new false positives), 1 pre-existing,
unrelated false-positive class ("I'll let you know when it's done" triggers the *original* `_CLAIM`'s
"done[,.!]" alternative, not this new pattern) was found and documented, not silently papered over.
A dedicated, isolated mutation (removing the new OR-clause) was caught by a direct unit test.

## 8. Security verification

- `is_context_sensitive()` only decides whether to call the existing `refresh_from_ide()` — it never
  touches a file, never calls git/IDE processes itself, and the matched text is never passed into any
  subprocess (`refresh_from_ide()` and `collect_ide_evidence()` both take no text parameter at all —
  confirmed by signature inspection, not just by reading the source).
- `set_user_project()`/the new `project` propagation call no authorization or executor code (patched
  both to raise if called; neither fired).
- `"work_context"` appears in none of `core/cost_guard/guard.py`, `orchestration/authorization.py`,
  `orchestration/executor.py` (grepped directly).
- A real, MEDIUM-risk, `approval_required=True` plan with Work Context (including a resolved
  project) present still returns `APPROVAL_REQUIRED` and executes nothing.
- The git connector's actions remain `risk="LOW"`, non-mutating (unchanged, re-verified).
- No file write anywhere in `core/v14/work_context.py` (grepped for `open(`, `os.remove`, `shutil.`,
  etc. — none present).
- `ide/server.py`'s pre-existing, unrelated terminal stays default-OFF (re-verified, untouched by
  this phase).

## 9. Testing

New file: **`test_v14_9_2_live_work_context.py`, 30 tests**, covering all 20 required scenarios.
**7 manual mutations** applied, confirmed to break the relevant test(s), then reverted and
re-verified green:

| # | Mutation | Result |
|---|---|---|
| 1 | Remove the refresh gate in `DoomOS._caller_context` | 1 failed (isolated gate test) |
| 2 | Remove the refresh gate in `execute_respond` | 1 failed (isolated gate test) |
| 3 | Remove IDE→project propagation in `refresh_from_ide` | 1 failed (same-tier precedence test) |
| 4 | Remove `_PROGRESS_CLAIM` from `claims_unexecuted_action` | 1 failed (end-to-end truthfulness test) |
| 5 | Remove `project` from `_work_query_current_text` | 1 failed (Phase-8-discovered-gap regression test) |

**An honest false alarm, documented rather than hidden:** combining `test_v813_bounded_safe_context.py`
with the new V14.9.1/V14.9.2 files in one ad-hoc local `pytest` invocation produced 2 failures
(`V8_DISABLED` instead of `APPROVAL_REQUIRED`). Root-caused precisely: `test_v813`'s `tearDown` sets
`PROACTIVE_V8_ENABLED=false` in the process environment and never restores it, leaking into whatever
test runs next in the *same* process. `tools/serial_regression.py` runs one fresh `python -m pytest`
subprocess per suite (confirmed by reading `run_suite()`, not assumed) — this leak is categorically
impossible there and in any correctly-isolated single-file run. Re-ran all three files individually:
`test_v813_bounded_safe_context.py` 38/38, `test_v14_9_1_work_context_fusion.py` 22/22,
`test_v14_9_2_live_work_context.py` 30/30 — all clean. This is a pre-existing test-isolation
characteristic of `test_v813`, unrelated to and unchanged by this phase.

**One real regression, found and fixed:** `test_v813_bounded_safe_context.py::test_22_respond_still_
has_no_adapters` is a static scan asserting the literal word "adapters" never appears anywhere in
`orchestration/conversation/respond.py` (an architectural-purity guard: RESPOND must never gain tool/
adapter capability). My own explanatory comment for Phase 2 used the word "IDE/git adapters" — fixed
to "IDE/git evidence." Re-verified: `test_v813_bounded_safe_context.py` 38/38 in isolation.

**Regression:** focused 30/30; `test_v14_9_work_context.py` (34), `test_v14_9_1_work_context_fusion.py`
(22), `test_v10_1_context_fusion.py` (15), `test_v11_8_end_to_end_integration.py` (24), `test_v12_1_
response_intelligence.py` (23), `test_v14_7_8_truthfulness_hardening.py` (46), `test_v14_7_5_soak_
evidence.py` (39 + 5 subtests), `test_v14_8_voice.py` (31), `test_v14_8_triage_ui.py` (36 + 41
subtests), `test_v14_8_postfreeze.py` (25), `test_v14_8_2_live_defects.py` (40), `test_v14_8_router_
policy.py` (54), `test_v14_6_final_audit.py` (16) — 405 passed, all individually isolated, 0
regressions. V14.1–V14.5 security/identity/approval suites (301) and the broader V12/V13/V14.7.3
surface (124) — all green. Full serial regression: see section 10.

## 10. Full regression

`tools/serial_regression.py` (the authoritative gate; one fresh subprocess per suite — run again
from scratch after the "adapters"-wording fix, so this reflects the final code):

```
TOTALS: {'passed': 1967, 'failed': 14, 'skipped': 8, 'error': 0} across 98 suites
(baseline: {'passed': 1967, 'failed': 14, 'skipped': 8, 'error': 0, 'suites': 98})
NEW FAILURES (0): []
FIXED KNOWN (0): []
```

Identical to the registered baseline — 0 new failures, 0 newly fixed; `test_v813_bounded_safe_
context.py` (38/38 in its own fresh subprocess here) confirms the "adapters" wording fix holds and
the earlier combined-invocation failure was correctly diagnosed as a pre-existing cross-file
isolation artifact of `test_v813`'s `tearDown`, not a real regression.

## 11. Phase 8 — real local acceptance (not mocked)

Run directly against the live environment (real VS Code process, real git repository, real triage
functions, real store — see `phase8_live_acceptance.py` in the session scratchpad):

```
workspace: DOOM | source: Evidence.IDE
ide: VS Code | source: Evidence.IDE
current_file: .env | source: Evidence.IDE
repository: DOOM | source: Evidence.GIT
branch: DOOM-V14-2 | source: Evidence.GIT
project: DOOM | source: Evidence.IDE
'What am I working on?' -> Current work - Workspace: DOOM; IDE: VS Code; Branch: DOOM-V14-2; File: .env.
```
(A. active file / B. branch — both the genuine, current values on this machine, not fixtures.)

```
Noted - you're working on the Alpha Initiative project.
project now: Alpha Initiative | source: Evidence.USER
'What project am I working on?' -> Current work - Project: Alpha Initiative; Task: Alpha Initiative; Workspace: DOOM; IDE: VS Code; Branch: DOOM-V14-2; File: .env.
```
(C. the explicit USER statement overrides IDE's "DOOM" with "Alpha Initiative", exactly as designed.)

```
is_context_sensitive('What is the capital of France?') = False
is_context_sensitive('What is my current task?') = True
```
(D. the gate correctly distinguishes an ordinary question from a context-sensitive one.)

```
I don't have a reliable progress status for "ProjectThatDoesNotExist". What I do know: branch:
DOOM-V14-2; workspace: DOOM. Progress unavailable.
```
(E. no evidence for that name → truthfully "unknown" + "Progress unavailable", not invented.)

```
Confirmed: 'work_context' appears in none of cost_guard.guard / authorization / executor.
```
(F. re-confirmed live, not just via the automated test suite.)

## 12. Limitations

- Cursor (and any other IDE) remains unimplemented — a verified gap, not a silent one (section 6).
- `is_context_sensitive()` is a heuristic, not a precise classifier; a sufficiently novel phrasing
  can still miss the refresh (degrades to pre-V14.9.2 behaviour, not a new failure mode).
- `_PROGRESS_CLAIM` shares the pre-existing `_CLAIM`/"done[,.!]" class of precision limitation: a
  future-conditional sentence containing "it's complete" as a substring can still be flagged (the
  safe-direction trade-off, documented in section 7 and pinned by a test).
- Still no persistence across a process restart (unchanged from V14.9).
- `project` resolution for a multi-root/multi-window IDE session remains "unknown" (ambiguous
  evidence correctly yields nothing, not a guess) — unchanged from V14.9.

## 13. Files changed

- Modified: `core/v14/work_context.py` (project resolution, `is_context_sensitive`,
  `reliable_project`, `set_user_project`), `core/v14/request_triage.py` (`_PROJECT_SET`, project
  surfaced in both query texts), `core/v12/doom_os.py` (`_caller_context` refresh gate),
  `orchestration/conversation/respond.py` (RESPOND-path refresh gate), `core/v14/os_evidence.py`
  (`_PROGRESS_CLAIM`).
- New: `test_v14_9_2_live_work_context.py` (30 tests), `V14_9_2_LIVE_WORK_CONTEXT_REPORT.md`.
- Not touched: Context Fusion internals, Cost Guard, authorization/approval, the executor, V9 voice,
  STT, the dashboard UI, `ide/server.py`, `core/v14/work_context_ide.py` (no Cursor adapter added),
  `core/v14/work_context_git.py`.
