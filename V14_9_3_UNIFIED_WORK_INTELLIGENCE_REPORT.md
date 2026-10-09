# DOOM V14.9.3 — Unified Current Work & Activity Intelligence: Implementation Report

**Date:** 2026-10-09 · **Branch:** DOOM-V14-2 · **Base:** `1de0b53` (`V14.9.2-FREEZE`)

## 1. Scope

This phase was an audit-first task: implement only if the audit found a genuine, demonstrable gap.
It did. V10/V11/V12/V14 frozen contracts, Cost Guard, authorization, the executor, V9 voice, STT and
the dashboard UI were not touched. No new context system, no precedence change, no V15.

## 2. Audit

Traced every place a Work Context field is read, written and rendered (`core/v14/work_context.py`,
`work_context_ide.py`, `work_context_git.py`, `request_triage.py`, `core/v12/doom_os.py`,
`orchestration/conversation/respond.py`, `dashboard/server.py GET /api/work_context`). Findings:

- **Dashboard and reasoning already share one canonical store and one refresh function**
  (`get_work_context_store()` / `refresh_from_ide()`); there is no duplicate project/task store.
  The dashboard route returns the raw, unfiltered `WorkContext.as_dict()` (including an
  unreliable-sourced `project`'s `source` label, e.g. `INFERENCE`), while the model-facing
  `render_prompt_block()`/`compact_line()` and the deterministic query text filter `project` through
  `reliable_project()`. This is a real asymmetry, but not a live defect: `dashboard/static/js/app.js`
  has no consumer of `/api/work_context` at all (grepped — no match), so nothing currently displays
  the unfiltered value to a person. Left unchanged: a raw diagnostic API reasonably exposes full
  provenance (including "this is unverified"), whereas a model prompt must never be handed an
  unverified guess as if it were settled fact — these are different audiences with different needs,
  not an inconsistency to collapse. Documented here rather than silently resolved either way.
- **USER authority over IDE/GIT is intact in both directions.** A new explicit USER statement
  correctly overrides an old one (`set_user_project` replaces unconditionally; same-rank USER-over-
  USER updates are allowed by `update_field`'s rank check). An old USER statement correctly remains
  authoritative over newer IDE/GIT evidence (by design — this is the literal point of the precedence
  model, re-verified, not changed).
- **The real gap:** `refresh_from_ide()` applied new evidence when the adapter found something, but
  did **nothing** when it didn't. `VSCodeProcessAdapter.collect()` returns `{}` both when VS Code
  isn't running and when multiple windows make attribution ambiguous (`work_context_ide.py:73-74`).
  In both cases, whatever `ide`/`workspace`/`current_file`/`project` the store last held stayed there
  — presented as still-live "Current Work" in both the model prompt and the deterministic query text,
  even though the IDE that produced it may have been closed for hours. The same problem existed one
  level down: if the IDE resolved to a *different* workspace that isn't a configured root
  (`DOOM_WORKSPACE_ROOT`/`DOOM_GIT_REPO`/`DOOM_IDE_WORKSPACE_ROOTS`), `resolved_workspace_root` came
  back empty and the git-evidence block was skipped entirely — leaving a stale `repository`/`branch`
  from the *previous*, now-abandoned workspace. This is exactly "stale Current Work presented as live
  activity," and it is what this phase fixes.

## 3. Design

Treat "the IDE adapter found nothing this cycle" and "the workspace changed to something we can't
resolve git evidence for" as fresh IDE/GIT-tier evidence in their own right — evidence of absence or
change — and apply it with the *same* precedence rule the module already has: `clear_field()` (added
in V14.9, never previously called) uses the identical rank check as `update_field()`, so it can retire
a same-tier IDE/GIT-sourced field but can never touch a USER-sourced one. No new mechanism, no new
precedence tier, no change to the `USER > IDE > GIT > DOOM_TASK > MEMORY > INFERENCE` ranking.

One deliberate asymmetry: a transient git-probe failure on an **unchanged** workspace does *not*
clear `repository`/`branch` — only a confirmed workspace change/loss does. Otherwise a single slow or
failed git call would flicker a correct answer to "unknown," which is a worse outcome than briefly
showing slightly-stale-but-still-probably-true git state for the *same* workspace.

## 4. Implementation

`core/v14/work_context.py:refresh_from_ide()` (the only function changed for behavior):
- Captures `prev_workspace` before probing, and computes `workspace_changed_or_lost` by comparing it
  to this cycle's (possibly absent) `evidence.get("workspace")`.
- If the IDE adapter returned nothing at all: clears `ide`, `workspace`, `current_file`, `project`
  (all `Evidence.IDE`), and — only if the workspace actually changed/was lost, not on an already-empty
  store — also clears `repository`/`branch` (`Evidence.GIT`), then returns.
- If the IDE resolved a workspace but it doesn't map to a configured root (`resolved_root` falsy) *and*
  the workspace changed from before, clears the now-stale `repository`/`branch` instead of leaving
  them from the old workspace. If the workspace is unchanged and only this cycle's git probe failed,
  nothing is cleared (see the asymmetry above).

`core/v12/doom_os.py`: no behavior change; corrected a leftover docstring word ("IDE/git adapters" →
"IDE/git evidence") matching the same wording fix V14.9.2 already made in `respond.py`'s comment, for
consistency — `doom_os.py` is not scanned by the architectural-purity test that wording mattered for,
so this was cosmetic, bundled with the real fix rather than justifying a release on its own.

## 5. Current Work vs Recent Activity vs Project vs Task vs Progress

Re-verified, not redesigned: **Current Work** is the live snapshot (now correctly clearable);
**Recent Activity** is the append-only, bounded rotation of retired `current_task` values (unaffected
by this phase — IDE/GIT clearing never touches `recent`); **Project** is resolved only from
USER/IDE/GIT/DOOM_TASK (`reliable_project()`, unchanged) and now correctly becomes unknown again when
its IDE/GIT basis disappears, rather than surviving on stale evidence; **Task** keeps its own
USER-only evidence trail; **Progress** remains never fabricated (V14.7.8/V14.9.2's `_PROGRESS_CLAIM`
guard, re-verified green, untouched).

## 6. Cursor / IDE adapter architecture

Re-checked, not re-litigated: `Get-Process -Name Cursor` still returns nothing (not running on this
machine right now). No new information changed the V14.9.2 conclusion. No `CursorProcessAdapter` was
added. `IDEAdapter.collect()` remains the only contract a future adapter needs to implement
(pinned again by `test_10_the_adapter_contract_is_still_generic`).

## 7. Testing

New file: **`test_v14_9_3_unified_work_intelligence.py`, 10 tests**:
closed/ambiguous IDE clears stale ide/workspace/file/project (2); closed IDE also clears stale
repository/branch (1); workspace switch to an unconfigured root retires old repository/branch (1); a
transient git failure on an unchanged workspace does *not* clear repository/branch (1); USER-sourced
project/task survive an IDE closing, while IDE-only fields are correctly cleared (2); dashboard and
the reasoning path agree on the corrected (cleared) state via a real `TestClient` call (1); the Cursor
adapter remains unimplemented and the adapter contract remains generic (2).

**3 manual mutations**, each applied to the live file, confirmed to break exactly its target test,
then reverted and verified byte-identical (`diff` against the pre-mutation backup):

| # | Mutation | Result |
|---|---|---|
| 1 | Remove the entire "evidence is empty" clearing branch | 5 failed (every test touching stale-clear) |
| 2 | Remove the "workspace changed, unresolvable root" git-clearing branch | 1 failed (exactly test_4) |
| 3 | Make a transient git failure clear repository/branch unconditionally (simulating over-clearing) | 1 failed (exactly test_5, the anti-flicker guard) |

**Regression — named V14 suites** (`.venv/Scripts/python.exe`, each run individually):
`test_v14_1_security.py` (44+47 subtests), `test_v14_2_identity.py` (38+10 subtests),
`test_v14_3_1_approvals.py` (43+59 subtests), `test_v14_3_2_dashboard_approval.py` (39+24 subtests),
`test_v14_3_3_approval_execution.py` (55+38 subtests), `test_v14_4_supervised_cognitive_os.py`
(49+9 subtests), `test_v14_5_lifecycle.py` (17), `test_v14_6_final_audit.py` (16),
`test_v14_7_8_truthfulness_hardening.py` (46) — all green, 0 failures.

Touched-area suites also re-run together in one process (`test_v14_9_work_context.py` +
`test_v14_9_1_work_context_fusion.py` + `test_v14_9_2_live_work_context.py` +
`test_v813_bounded_safe_context.py`): **124 passed, 0 failed** (test_v813 ran last in that invocation,
so its known tearDown env-leak — documented in V14_9_2's report — had nothing after it to affect).

**Full regression** (`tools/serial_regression.py`, one fresh subprocess per suite — the authoritative
gate):
```
TOTALS: {'passed': 1967, 'failed': 14, 'skipped': 8, 'error': 0} across 98 suites
(baseline: {'passed': 1967, 'failed': 14, 'skipped': 8, 'error': 0, 'suites': 98})
NEW FAILURES (0): []
FIXED KNOWN (0): []
```
Identical to the registered baseline.

## 8. Security verification

- `clear_field()`/`update_field()` calls added in this phase go through the exact same precedence
  check as every existing call — no new code path, no bypass.
- `refresh_from_ide()` still takes no text/query parameter (unchanged signature); the new clearing
  logic runs on the SAME adapter outputs already covered by V14.9's subprocess/timeout/fixed-argv
  review — no new subprocess, no new file access, no new network call.
- `"work_context"` still appears in none of `core/cost_guard/guard.py`, `orchestration/authorization.py`,
  `orchestration/executor.py` (re-grepped).
- Live acceptance step F: `orchestration.authorization.stash_pending_plan` and
  `orchestration.executor.execute_plan` both patched to raise if called; neither fired across
  `refresh_from_ide`/`compact_line`/`render_prompt_block`.
- No file write, no shell execution, no new IDE control added anywhere in this diff (`core/v14/
  work_context.py`'s own file-write/shell-execution grep, re-run, still empty).
- USER-sourced facts are provably immune to this phase's new clearing (test_6/test_7; live step C).

## 9. Phase 8 — real local acceptance (not mocked, except where explicitly labeled)

Run directly against the live environment and the live FastAPI dashboard app
(`phase8_v1493_live_acceptance.py`, session scratchpad):

```
=== A. REAL, unmocked refresh against this actual machine ===
workspace: 'DOOM' | source: Evidence.IDE
ide: 'VS Code' | source: Evidence.IDE
current_file: '.env' | source: Evidence.IDE
project: 'DOOM' | source: Evidence.IDE
```
(Genuine, current values on this machine — repository/branch resolved to None here because this
standalone script's process has no `DOOM_WORKSPACE_ROOT`/`DOOM_GIT_REPO` configured in its own
environment; this is the existing, documented, unchanged git-resolution behavior, not a new issue.)

```
=== B. SIMULATED (mocked, not a real action on this machine): the real VS Code window closes ===
workspace: None | ide: None | current_file: None | project: None
compact_line() -> ''
render_prompt_block() -> ''
```
Labeled explicitly as simulated because actually closing the owner's real VS Code window is an action
on their machine nobody asked for — the one input (`collect_ide_evidence` returning `{}`) is mocked;
everything downstream of it (the store, the clearing logic, the renderers) is the real, unmocked code.

```
=== C. An explicit USER statement is NEVER cleared by the same IDE-closure event ===
project: 'Alpha Initiative' | source: Evidence.USER
workspace: None
```

```
=== D. A real deterministic triage query reflects the corrected (cleared) state ===
With the IDE 'open': Current work - Project: DOOM; Workspace: DOOM; IDE: VS Code; File: .env.
Same query, IDE now closed (simulated): I don't have any current-work context right now.
```

```
=== E. Dashboard route agrees with the reasoning path (live FastAPI app, no mocked transport) ===
dashboard workspace: {'value': None, 'source': 'IDE', 'confidence': 0.0, ...}
```

```
=== F. No authorization/executor code is reachable from any of this ===
Confirmed.
```

## 10. Limitations

- The dashboard API's raw `as_dict()` vs. the model prompt's filtered `reliable_project()` asymmetry
  (section 2) is documented, not changed — no live UI consumes it today, so there is nothing to make
  consistent in practice; revisit if a future phase adds a frontend consumer of `/api/work_context`.
- `is_context_sensitive()` remains a heuristic (unchanged from V14.9.2); a sufficiently novel phrasing
  can still miss a live refresh and fall back to whatever the store already holds — now at least that
  fallback value is never stale-but-presented-as-live once a refresh *does* run.
- Still no persistence across a process restart (unchanged, by design).
- Cursor remains unimplemented — a verified, re-confirmed gap, not a silent one.
- A workspace that briefly becomes "ambiguous" (two windows open momentarily) is treated identically
  to "closed" (both return `{}` from the adapter) — this phase clears stale fields in both cases,
  which is the truthful choice per this task's own instruction ("if no reliable evidence exists,
  return unknown") even though a transient multi-window flicker could cause a brief, correct "unknown"
  where the single real window is still actually there. Re-querying (another context-sensitive
  request, or another dashboard refresh) re-resolves it as soon as it is unambiguous again.

## 11. Files changed

- Modified: `core/v14/work_context.py` (`refresh_from_ide()` staleness-clearing), `core/v12/doom_os.py`
  (docstring wording only, no behavior change).
- New: `test_v14_9_3_unified_work_intelligence.py` (10 tests), `V14_9_3_UNIFIED_WORK_INTELLIGENCE_REPORT.md`.
- Not touched: `core/v14/request_triage.py`, `orchestration/conversation/respond.py`,
  `core/v14/work_context_ide.py`, `core/v14/work_context_git.py`, `dashboard/server.py`, Cost Guard,
  authorization, the executor, V9 voice, STT, V10/V11/V12 architecture.
